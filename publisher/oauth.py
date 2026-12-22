"""One-time OAuth enrollment on the operator's computer. No password or token goes to chat."""
import argparse
import json
import os
from pathlib import Path
import tempfile

from .assets import default_data, TENANT
from .youtube import OAUTH_SCOPES, YouTubePublisher


def credential_path(root, tenant):
    if not TENANT.fullmatch(tenant):
        raise ValueError('Perfil inválido.')
    return Path(root) / 'private' / tenant / 'youtube.json'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('client_json', help='JSON de aplicación de escritorio de Google Cloud.')
    p.add_argument('--channel', required=True, help='ID UC... del canal que se permite usar.')
    p.add_argument('--data', default=default_data())
    p.add_argument('--tenant', default=os.environ.get('PUBLISHER_TENANT', 'demo'))
    a = p.parse_args()
    dest = credential_path(Path(a.data).expanduser().resolve(), a.tenant)
    if dest.exists():
        p.error('Ya hay una cuenta para este perfil; no la voy a reemplazar.')
    src = json.loads(Path(a.client_json).read_text(encoding='utf-8'))
    if not src.get('installed') or src['installed'].get('token_uri') != 'https://oauth2.googleapis.com/token' or src['installed'].get('auth_uri') != 'https://accounts.google.com/o/oauth2/auth':
        p.error('Se requiere un JSON de cliente de escritorio emitido por Google.')
    from google_auth_oauthlib.flow import InstalledAppFlow
    flow = InstalledAppFlow.from_client_config(src, OAUTH_SCOPES, autogenerate_code_verifier=True)
    cred = flow.run_local_server(host='127.0.0.1', port=0, prompt='consent',
                                 timeout_seconds=240, authorization_prompt_message='Aprobá el acceso en tu navegador.',
                                 success_message='Listo. Podés cerrar esta pestaña y volver a la terminal.')
    if not cred.refresh_token or YouTubePublisher(cred.token).channel_id() != a.channel:
        p.error('La autorización no corresponde al canal solicitado. No se guardó.')
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=dest.parent, delete=False) as f:
        tmp = Path(f.name)
        json.dump({'client_id': cred.client_id, 'client_secret': cred.client_secret,
                   'refresh_token': cred.refresh_token, 'channel_id': a.channel}, f)
    try:
        # Atomic, and never overwrites another credential enrollment.
        os.link(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    print('Canal conectado. No se subió ningún video.')


if __name__ == '__main__':
    main()
