"""Facebook Reels operator entrypoint; independent from Instagram and YouTube."""
import argparse
from datetime import datetime, timedelta, timezone
from fractions import Fraction
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from .assets import default_data, TENANT, asset_path, file_id
from .instagram_cli import InstagramQueue
from .queue import Queue


class FacebookQueue(InstagramQueue):
    db_name = "facebook.sqlite3"

    def create(self, tenant, *, asset_id, title, description, channel_id, publish_at=None, private=False):
        if private or not publish_at or not str(channel_id).isdigit():
            raise ValueError("Facebook requiere el ID numérico de una página y una fecha futura.")
        return Queue.create(self, tenant, asset_id=asset_id, title=title, description=description,
                            channel_id=channel_id, publish_at=publish_at, private=False)


def validate_facebook(path):
    flags = ['ffprobe', '-v', 'error', '-of', 'json', '-show_entries',
             'stream=codec_type,codec_name,width,height,avg_frame_rate:format=duration,format_name', str(path)]
    try:
        info = json.loads(subprocess.check_output(flags, stderr=subprocess.DEVNULL, timeout=25))
        vid = next(s for s in info['streams'] if s['codec_type'] == 'video')
        aud = next(s for s in info['streams'] if s['codec_type'] == 'audio')
        w,h = vid['width'],vid['height']
        ok = ('mp4' in info['format']['format_name'].split(',') and vid['codec_name']=='h264'
              and aud['codec_name']=='aac' and w >= 540 and w * 16 == h * 9
              and Fraction(vid['avg_frame_rate']) >= 23 and 4 <= float(info['format']['duration']) <= 60)
    except (ValueError, KeyError, TypeError, StopIteration, ZeroDivisionError, OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        raise ValueError("Para Facebook usá MP4 H.264/AAC, 9:16, mínimo 540×960 y 23 FPS, de 4 a 60 segundos.")


def run_one(queue, root, tenant, provider, *, now=None, pause=time.sleep, validate=validate_facebook):
    clock = now or (lambda: datetime.now(timezone.utc))
    job = queue.claim(tenant, now=clock())
    if not job:
        return None
    remote_id = None
    try:
        start = datetime.fromisoformat(job['publish_at'])
        if str(provider.page()['id']) != job['channel_id']:
            raise ValueError("El destino no es la página autorizada.")
        path = asset_path(root, tenant, job['asset_id'])
        if file_id(path) != job['asset_id']:
            raise ValueError("El video cambió desde la aprobación.")
        validate(path)
        remote_id = provider.upload_local(path, page_id=job['channel_id'])
        queue.checkpoint(tenant, job["id"], remote_id=remote_id)
        if not start <= clock() <= start + timedelta(minutes=15):
            raise ValueError("Fuera de la ventana autorizada.")
        provider.finish(remote_id, page_id=job['channel_id'], title=job['title'], description=job['description'],
                        in_window=lambda: start <= clock() <= start + timedelta(minutes=15))
        for i in range(16):
            check = provider.inspect(remote_id, page_id=job['channel_id'])
            if check['published']:
                return queue.publish_finished(tenant, job['id'], remote_id,
                    check.get('permalink') or 'Meta confirmó la publicación. Buscá el Reel por su ID.')
            if check.get('video_status') in ('error','failed') or check.get('publishing_status') in ('error','failed'):
                break
            if i < 15:
                pause(8)
    except Exception as exc:
        remote_id = remote_id or getattr(exc, 'video_id', None)
    return queue.finish(tenant, job['id'], 'needs_review', remote_id=remote_id,
                        detail="No se confirmó el Reel. Revisá la página o el ID antes de reintentar.")


def main():
    parser = argparse.ArgumentParser(prog='publisher-facebook')
    parser.add_argument('--data', default=default_data())
    parser.add_argument('--tenant', default=os.environ.get('PUBLISHER_TENANT', 'demo'))
    sub = parser.add_subparsers(dest='action', required=True)
    d = sub.add_parser('draft')
    d.add_argument('asset_id'); d.add_argument('--page', required=True)
    d.add_argument('--title', required=True); d.add_argument('--description', default='')
    d.add_argument('--at', required=True)
    sub.add_parser('list')
    d=sub.add_parser('approve');d.add_argument('ids',nargs='+')
    d=sub.add_parser('cancel');d.add_argument('id')
    sub.add_parser('verify-page', help='Confirma el ID de la página sin subir un MP4.')
    d=sub.add_parser('work');d.add_argument('--live',action='store_true');d.add_argument('--watch',action='store_true')
    a=parser.parse_args()
    if not TENANT.fullmatch(a.tenant):
        parser.error("Perfil inválido.")
    root, tenant = Path(a.data).expanduser().resolve(), a.tenant
    def out(x): print(json.dumps(x,ensure_ascii=False),flush=True)
    try:
        q=FacebookQueue(root)
        if a.action == 'draft':
            p=asset_path(root,tenant,a.asset_id)
            validate_facebook(p)
            out(q.create(tenant,asset_id=a.asset_id,title=a.title,description=a.description,
                         channel_id=a.page,publish_at=a.at))
        elif a.action == 'list':
            out(q.list(tenant))
        elif a.action == 'approve':
            out(q.approve(tenant,a.ids))
        elif a.action == 'cancel':
            out(q.cancel(tenant,a.id))
        elif a.action == 'work' and not a.live:
            out({'live': False, 'approved': [j for j in q.list(tenant) if j['state']=='approved']})
        else:
            from .facebook import FacebookPublisher
            token=os.environ.get('PUBLISHER_FB_PAGE_TOKEN')
            page_id=os.environ.get('PUBLISHER_FB_PAGE_ID')
            if not token or (a.action=='work' and not page_id):
                parser.error("Configurá la credencial de página de forma privada y el ID de destino.")
            api=FacebookPublisher(token,version=os.environ.get('PUBLISHER_FB_API_VERSION','v27.0'))
            page=api.page()
            if page_id and str(page['id'])!=page_id:
                parser.error("El token no es de la página configurada.")
            if a.action=='verify-page':
                out(page)
            else:
                while True:
                    entry=run_one(q,root,tenant,api)
                    if entry:
                        out(entry)
                    if not a.watch:
                        if not entry: out({'state':'idle'})
                        return int(bool(entry and entry['state']=='needs_review'))
                    if not entry: time.sleep(12)
        return 0
    except ValueError as ex:
        print(str(ex),file=sys.stderr)
        return 1
    except Exception:
        print("Facebook no pudo confirmar la operación. No se reintentó publicar.",file=sys.stderr)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
