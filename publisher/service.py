"""The actual publishing boundary. A network failure never causes an automatic duplicate."""
from datetime import datetime
import json
import time
import os
from pathlib import Path
from .assets import asset_path, file_id
from .queue import Queue
from .oauth import credential_path
from .youtube import CHANNEL, YouTubePublisher, refresh_access_token


def make_queue(root):
    path = Path(root).expanduser().resolve()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return Queue(path / 'queue.sqlite3')


def assert_matches(job, remote):
    if remote.get('channel_id') != job['channel_id']:
        raise ValueError("La respuesta no confirma el canal aprobado.")
    if remote.get('privacy') != 'private':
        raise ValueError("La privacidad no coincide con la solicitada.")
    when = job.get('publish_at')
    reported = remote.get('publish_at')
    if when:
        if not reported or datetime.fromisoformat(when) != datetime.fromisoformat(reported):
            raise ValueError("YouTube no confirmó el horario acordado.")
    elif reported:
        raise ValueError("La prueba privada no debe tener horario.")
    if remote.get('upload_status') in ('deleted', 'failed', 'rejected') or remote.get('processing_status') in ('failed', 'terminated'):
        raise ValueError("YouTube rechazó el archivo o no pudo procesarlo.")


def run_one(queue, root, tenant, provider):
    job = queue.claim(tenant)
    if job is None:
        return None
    vid = None
    try:
        p = asset_path(root, tenant, job['asset_id'])
        if file_id(p) != job['asset_id']:
            raise ValueError("El archivo cambió desde que se aprobó.")
        vid = provider.upload(p, title=job['title'], description=job['description'],
                              channel_id=job['channel_id'], publish_at=job['publish_at'], synthetic=True)
        queue.checkpoint(tenant, job["id"], remote_id=vid)
        assert_matches(job, provider.inspect(vid))
    except Exception as exc:
        vid = vid or getattr(exc, "video_id", None)
        return queue.finish(tenant, job['id'], 'needs_review', remote_id=vid,
                            detail="No se pudo confirmar la carga. Revisá el canal antes de intentar otra vez.")
    return queue.finish(tenant, job['id'], 'scheduled' if job['publish_at'] else 'uploaded_private',
                        remote_id=vid, detail="YouTube confirmó privacidad y horario; puede seguir procesando el video.")


class RefreshingYouTube:
    def __init__(self, parts, channel=None):
        if not isinstance(channel, str) or not CHANNEL.fullmatch(channel):
            raise ValueError("Falta un ID de canal autorizado válido.")
        self.parts = parts
        self.channel = channel
        self.refresh_at = 0
        self.refresh_if_needed()

    def refresh_if_needed(self):
        if time.monotonic() >= self.refresh_at:
            self.api = YouTubePublisher(refresh_access_token(*self.parts))
            self.refresh_at = time.monotonic() + 40 * 60

    def upload(self, path, **options):
        if self.channel and options["channel_id"] != self.channel:
            raise ValueError("El canal no es el autorizado para este perfil.")
        self.refresh_if_needed()
        return self.api.upload(path, **options)

    def inspect(self, remote):
        return self.api.inspect(remote)


def provider_from_env(root, tenant):
    path = credential_path(root, tenant)
    if path.is_file() and not path.is_symlink():
        config = json.loads(path.read_text(encoding='utf-8'))
        return RefreshingYouTube(
            [config[k] for k in ('client_id','client_secret','refresh_token')],
            channel=config['channel_id'])
    parts = [os.environ.get(k) for k in
             ('GOOGLE_CLIENT_ID','GOOGLE_CLIENT_SECRET','YOUTUBE_REFRESH_TOKEN')]
    if not all(parts):
        raise ValueError("Falta configurar el OAuth de YouTube. La cola no se modificó.")
    return RefreshingYouTube(parts, channel=os.environ.get('YOUTUBE_CHANNEL_ID'))
