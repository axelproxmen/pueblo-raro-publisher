"""Opt-in Instagram worker. Separate queue and credentials; no changes to YouTube."""
from datetime import datetime, timezone, timedelta
from pathlib import Path
import argparse
import json
import os
import sys
import time

from .assets import default_data, TENANT, asset_path, file_id
from .instagram import validate_caption
from .queue import Queue, QueueConflict, _SCHEMA, _ident, _iso, _now


class InstagramQueue(Queue):
    """SQLite transitions with a time-of-publication gate and no late replays."""

    db_name = "instagram.sqlite3"

    def __init__(self, root):
        root = Path(root)
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.db_path = str(root / self.db_name)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA.replace("'scheduled','needs_review'", "'published','needs_review'"))

    def _validate_destination(self, channel_id, private, publish_at):
        if private or not publish_at or not (channel_id.isascii() and channel_id.isdecimal()):
            raise ValueError("Este destino requiere un ID numérico y una fecha futura.")

    def create(self, tenant, *, asset_id, title, description, channel_id, publish_at=None, private=False):
        return super().create(tenant, asset_id=asset_id, title=title, description=description,
                              channel_id=channel_id, publish_at=publish_at, private=private)

    def claim(self, tenant, *, now=None, grace=900):
        _ident(tenant, "tenant")
        scope, ids = self._scope(tenant)
        current = now or datetime.now(timezone.utc)
        instant, cutoff = _iso(current), _iso(current-timedelta(seconds=grace))
        with self._write() as c:
            c.execute("""UPDATE publisher_jobs SET state='needs_review',detail=?,updated_at=?
                WHERE tenant=? AND state='approved' AND publish_at<?""" + scope,
                      ("Pasó la ventana autorizada; no se publicó.", instant, tenant, cutoff, *ids))
            row = c.execute(f"""SELECT id FROM publisher_jobs WHERE tenant=? AND state='approved'
                AND publish_at<=? {scope} ORDER BY publish_at, approved_at, id LIMIT 1""",
                            (tenant, instant, *ids)).fetchone()
            if row is None:
                return None
            c.execute("UPDATE publisher_jobs SET state='uploading',updated_at=? WHERE id=? AND tenant=?",
                      (instant, row["id"], tenant))
            return self._get(c, tenant, row["id"])

    def publish_finished(self, tenant, job_id, media_id, permalink):
        _ident(media_id, "media_id")
        with self._write() as c:
            job = self._get(c, tenant, job_id)
            if job["state"] != "uploading" or job["remote_id"] not in (None, media_id):
                raise QueueConflict("Esta publicación no está en curso.")
            c.execute("UPDATE publisher_jobs SET state='published',remote_id=?,detail=?,updated_at=? WHERE tenant=? AND id=?",
                      (media_id, permalink, _now(), tenant, job_id))
            return self._get(c, tenant, job_id)


def run_one(q, root, tenant, provider, stager, *, now=None, pause=time.sleep):
    clock = now or (lambda: datetime.now(timezone.utc))
    job = q.claim(tenant, now=clock())
    if not job:
        return None
    media_id = None
    container_id = None
    try:
        due = datetime.fromisoformat(job['publish_at'])
        if str(provider.account()['id']) != job['channel_id']:
            raise ValueError("La cuenta no coincide.")
        path = asset_path(root, tenant, job['asset_id'])
        if file_id(path) != job['asset_id']:
            raise ValueError("El MP4 cambió desde la aprobación.")
        caption = job['title'] + ('\n\n' + job['description'] if job['description'] else '')
        if len(caption) > 2200:
            raise ValueError("La descripción supera 2.200 caracteres.")
        validate_caption(caption)
        url = stager(path, tenant=tenant, asset_id=job['asset_id'])
        container_id = provider.prepare(url, caption=caption, account_id=job['channel_id'])
        q.checkpoint(tenant, job["id"], container_id=container_id)
        for i in range(20):
            state = provider.status(container_id)
            if state == 'FINISHED':
                break
            if state != 'IN_PROGRESS':
                raise ValueError("Meta no pudo procesar el Reel.")
            pause(6)
        else:
            raise TimeoutError("El contenedor sigue procesándose.")
        current = clock()
        if not due <= current <= due + timedelta(minutes=15):
            raise ValueError("Fuera de la ventana aprobada.")
        media_id = provider.publish(container_id, account_id=job['channel_id'],
                                    in_window=lambda: due <= clock() <= due + timedelta(minutes=15))
        q.checkpoint(tenant, job["id"], remote_id=media_id)
        remote = provider.inspect(media_id)
        if remote['media_product_type'] != 'REELS' or remote['id'] != media_id:
            raise ValueError("Meta no confirmó el Reel.")
        return q.publish_finished(tenant, job['id'], media_id, remote['permalink'])
    except Exception as exc:
        media_id = media_id or getattr(exc, "media_id", None)
        note = "No se pudo confirmar la publicación. Revisá Instagram antes de volver a publicar."
        if container_id and str(container_id).isdigit():
            note += " Contenedor: " + str(container_id)
        return q.finish(tenant, job['id'], 'needs_review', remote_id=media_id, detail=note)


def main():
    cli = argparse.ArgumentParser(prog='publisher-instagram')
    cli.add_argument('--data', default=default_data())
    cli.add_argument('--tenant', default=os.environ.get('PUBLISHER_TENANT', 'demo'))
    sub = cli.add_subparsers(dest='action', required=True)
    p = sub.add_parser('draft')
    p.add_argument('asset_id'); p.add_argument('--account', required=True)
    p.add_argument('--title', required=True); p.add_argument('--description', default='')
    p.add_argument('--at', required=True)
    sub.add_parser('list')
    p = sub.add_parser('approve'); p.add_argument('ids', nargs='+')
    p = sub.add_parser('cancel'); p.add_argument('id')
    sub.add_parser('verify-account', help='Verificar OAuth profesional sin enviar un video.')
    p = sub.add_parser('work'); p.add_argument('--live', action='store_true'); p.add_argument('--watch', action='store_true')
    a = cli.parse_args()
    if not TENANT.fullmatch(a.tenant):
        cli.error("Perfil inválido.")
    root, tenant = Path(a.data).expanduser().resolve(), a.tenant
    try:
        q = InstagramQueue(root)
        obj = None
        if a.action in ('verify-account', 'work') and (a.action == 'verify-account' or a.live):
            from .instagram import InstagramPublisher
            token = os.environ.get('PUBLISHER_IG_ACCESS_TOKEN')
            account_id = os.environ.get('PUBLISHER_IG_ACCOUNT_ID')
            if not token or (a.action == "work" and a.live and not account_id):
                cli.error("Configurá el token privado y, para publicar, el ID profesional esperado.")
            api = InstagramPublisher(token, version=os.environ.get('PUBLISHER_IG_API_VERSION', 'v27.0'))
            account = api.account()
            if account_id and str(account['id']) != account_id:
                cli.error("El token no coincide con el ID profesional configurado.")
            if a.action == 'verify-account':
                obj = account
            else:
                from .ig_storage import stage_for_meta
                if not os.environ.get('PUBLISHER_IG_S3_BUCKET'):
                    cli.error("Falta el depósito privado para que Meta lea los MP4.")
                import boto3  # Fail before claiming if optional dependency is missing.
                while True:
                    job = run_one(q, root, tenant, api, stage_for_meta)
                    if job:
                        print(json.dumps(job, ensure_ascii=False), flush=True)
                    if not a.watch:
                        if job is None:
                            print('{"state":"idle"}')
                        return int(bool(job and job['state'] == 'needs_review'))
                    if not job:
                        time.sleep(12)
        elif a.action == 'draft':
            asset_path(root, tenant, a.asset_id)
            validate_caption(a.title.strip() + ("\n\n" + a.description if a.description else ""))
            obj = q.create(tenant, asset_id=a.asset_id,title=a.title,description=a.description,
                           channel_id=a.account,publish_at=a.at)
        elif a.action == 'list':
            obj = q.list(tenant)
        elif a.action == 'approve':
            obj = q.approve(tenant, a.ids)
        elif a.action == 'cancel':
            obj = q.cancel(tenant, a.id)
        elif a.action == 'work':
            obj = {'live': False, 'approved': [j for j in q.list(tenant) if j['state'] == 'approved']}
        print(json.dumps(obj, ensure_ascii=False), flush=True)
        return 0
    except Exception as exc:
        print("Operación detenida. Verificá datos, acceso o cola. No se reintentó ningún envío.", file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
