"""
Ejecuta este script una vez para obtener los valores que hay que pegar
en Streamlit Cloud > Settings > Secrets.
"""
import pickle

with open('token.pickle', 'rb') as f:
    creds = pickle.load(f)

print("Copia esto en Streamlit Cloud > Settings > Secrets:\n")
print("[google_token]")
print(f'refresh_token = "{creds.refresh_token}"')
print(f'client_id = "{creds.client_id}"')
print(f'client_secret = "{creds.client_secret}"')
