import streamlit as st
import pickle
import os
import csv
import re
import io
from datetime import datetime
import base64
from email.mime.text import MIMEText
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = ['https://www.googleapis.com/auth/gmail.modify']
DESTINATARIO = 'emilio.gil@logista.net'

st.set_page_config(page_title="Automatización Emails Logista", layout="wide")
st.title("📧 Automatización de Respuestas — Logista")


@st.cache_resource
def get_gmail_service():
    from google.oauth2.credentials import Credentials as OAuthCredentials

    # Streamlit Cloud: credenciales desde st.secrets
    if "google_token" in st.secrets:
        creds = OAuthCredentials(
            token=None,
            refresh_token=st.secrets["google_token"]["refresh_token"],
            token_uri="https://oauth2.googleapis.com/token",
            client_id=st.secrets["google_token"]["client_id"],
            client_secret=st.secrets["google_token"]["client_secret"],
            scopes=SCOPES
        )
        creds.refresh(Request())
    else:
        # Local: token.pickle
        creds = None
        if os.path.exists('token.pickle'):
            with open('token.pickle', 'rb') as f:
                creds = pickle.load(f)
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file('credentials.json', SCOPES)
                creds = flow.run_local_server(port=0)
            with open('token.pickle', 'wb') as f:
                pickle.dump(creds, f)

    return build('gmail', 'v1', credentials=creds)


def cargar_csv(archivo_upload, zona):
    expediciones = {}
    if archivo_upload is None:
        return expediciones
    contenido = archivo_upload.read()
    for encoding in ['utf-8', 'latin-1', 'cp1252']:
        try:
            texto = contenido.decode(encoding)
            muestra = texto[:2048]
            delimiter = max([';', ',', '\t', '|'], key=lambda d: muestra.count(d))
            reader = csv.DictReader(io.StringIO(texto), delimiter=delimiter)
            for row in reader:
                num = row.get('N.Exp', '').strip().replace('.', '')
                if num:
                    row['_zona'] = zona
                    expediciones[num] = row
            break
        except UnicodeDecodeError:
            continue
    return expediciones


def extraer_texto_parte(parte):
    mime = parte.get('mimeType', '')
    if mime == 'text/plain':
        data = parte['body'].get('data', '')
        if data:
            return base64.urlsafe_b64decode(data).decode('utf-8', errors='ignore')
    if mime == 'text/html':
        data = parte['body'].get('data', '')
        if data:
            html = base64.urlsafe_b64decode(data).decode('utf-8', errors='ignore')
            return re.sub(r'<[^>]+>', ' ', html)
    if mime.startswith('multipart/') or mime == 'message/rfc822':
        return ' '.join(
            t for p in parte.get('parts', [])
            if (t := extraer_texto_parte(p))
        )
    return ''


def extraer_expediciones(texto):
    patrones = [
        r'exp[.\s:]+(\d+)',
        r'expedici[oó]n[:\s]+(\d+)',
        r'\b(\d{8,15})\b',
    ]
    encontrados, vistos = [], set()
    for patron in patrones:
        for match in re.finditer(patron, texto, re.IGNORECASE):
            num = match.group(1)
            if num not in vistos:
                vistos.add(num)
                encontrados.append(num)
    return encontrados


def traducir_estado(estado):
    return {
        '1 Asignado': 'En reparto',
        '2 Controlado': 'En ruta de reparto',
        'Pdte. Asig.': 'En plataforma',
        '0': 'Pendiente',
        '3': 'Entregado',
    }.get(estado, estado)


def enviar_email(service, asunto, cuerpo):
    message = MIMEText(cuerpo, 'plain', 'utf-8')
    message['to'] = DESTINATARIO
    message['subject'] = asunto
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
    service.users().messages().send(
        userId='me',
        body={'raw': raw}
    ).execute()


# --- Estado de sesión ---
if 'emails_generados' not in st.session_state:
    st.session_state.emails_generados = []
if 'enviados' not in st.session_state:
    st.session_state.enviados = set()

# --- UI ---
col1, col2 = st.columns(2)
with col1:
    csv_vlc = st.file_uploader("📁 CSV Valencia", type=['csv'])
with col2:
    csv_cas = st.file_uploader("📁 CSV Castellón", type=['csv'])

if st.button("🔍 Analizar correos", type="primary", disabled=(csv_vlc is None and csv_cas is None)):
    st.session_state.emails_generados = []
    st.session_state.enviados = set()

    expediciones = {}
    with st.spinner("Cargando CSVs..."):
        if csv_vlc:
            exp = cargar_csv(csv_vlc, 'Valencia')
            expediciones.update(exp)
            st.success(f"✓ Valencia: {len(exp)} expediciones")
        if csv_cas:
            exp = cargar_csv(csv_cas, 'Castellón')
            expediciones.update(exp)
            st.success(f"✓ Castellón: {len(exp)} expediciones")
    st.info(f"📊 Total cargadas: {len(expediciones)} expediciones")

    with st.spinner("Conectando con Gmail..."):
        service = get_gmail_service()

    with st.spinner("Buscando y analizando correos de hoy..."):
        today = datetime.now().strftime('%Y/%m/%d')
        results = service.users().messages().list(
            userId='me', q=f'in:inbox after:{today}', maxResults=100
        ).execute()
        msgs = results.get('messages', [])

        exp_encontradas = {}
        for msg in msgs:
            message = service.users().messages().get(
                userId='me', id=msg['id'], format='full'
            ).execute()
            headers = message['payload']['headers']
            subject = next((h['value'] for h in headers if h['name'] == 'Subject'), '')
            body = extraer_texto_parte(message['payload'])
            for num in extraer_expediciones(f"{subject} {body}"):
                if num in expediciones and num not in exp_encontradas:
                    exp_encontradas[num] = expediciones[num]

    st.info(f"📧 Correos analizados: {len(msgs)} | Expediciones encontradas: {len(exp_encontradas)}")

    if not exp_encontradas:
        st.warning("⚠️ No se encontraron expediciones que coincidan con el CSV")
        st.stop()

    grupos = {}
    for num, data in exp_encontradas.items():
        nomrte = data.get('NOMRTE', 'Desconocido').strip()
        grupos.setdefault(nomrte, []).append((num, data))

    fecha_hoy = datetime.now().strftime('%d/%m/%Y')

    for nomrte, exps in grupos.items():
        lineas = []
        for num, data in exps:
            consig = data.get('Consig.', '').strip()
            estado = traducir_estado(data.get('Sit.', '').strip())
            f_entrega = data.get('F.Entrega', '').strip()
            ultima_inc = data.get('LASTINCIDENCIA', '').strip()

            bloque = f"Exp. {num} ({nomrte})\n"
            bloque += f"  Destinatario: {consig}\n"
            bloque += f"  Estado: {estado}"
            if f_entrega:
                bloque += f"\n  Entregado: {f_entrega}"
            if ultima_inc:
                bloque += f"\n  Últ. incidencia: {ultima_inc}"
            lineas.append(bloque)

        cuerpo = (
            "Estimados sres. de Logista,\n\n"
            "Nos ponemos en contacto con ustedes para informarles sobre el estado "
            "de las expediciones:\n\n"
            + "\n\n".join(lineas)
            + "\n\nQuedamos a su disposición para cualquier consulta.\n\nAtentamente,"
        )
        asunto = f"Actualización estado de expediciones - {nomrte} ({fecha_hoy})"
        st.session_state.emails_generados.append({'asunto': asunto, 'cuerpo': cuerpo, 'nomrte': nomrte, 'n': len(exps)})

# --- Mostrar previsualizaciones con botón Enviar ---
if st.session_state.emails_generados:
    st.subheader(f"Emails listos para enviar ({len(st.session_state.emails_generados)})")
    service = get_gmail_service()

    pendientes = [i for i in range(len(st.session_state.emails_generados)) if i not in st.session_state.enviados]

    for i, email in enumerate(st.session_state.emails_generados):
        enviado = i in st.session_state.enviados
        with st.expander(f"{'✅' if enviado else '📝'} {email['nomrte']} — {email['n']} expedición(es)", expanded=not enviado):
            if not enviado:
                st.checkbox("Incluir en envío", value=True, key=f"check_{i}")
            st.text_area("Editar antes de enviar", email['cuerpo'], height=250, key=f"preview_{i}", disabled=enviado)
            if enviado:
                st.success("Enviado")

    st.divider()
    if pendientes and st.button("📤 Enviar seleccionados", type="primary"):
        for i in pendientes:
            if st.session_state.get(f"check_{i}", True):
                cuerpo = st.session_state.get(f"preview_{i}", st.session_state.emails_generados[i]['cuerpo'])
                enviar_email(service, st.session_state.emails_generados[i]['asunto'], cuerpo)
                st.session_state.enviados.add(i)
        st.rerun()
