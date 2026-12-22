"""Operator entry point. Only the worker with --live may transmit MP4s."""
import argparse
import json
import os
import secrets
import sys
import time
from pathlib import Path

from .api import parse_tokens, serve
from .assets import default_data, TENANT, asset_path, stage
from .service import make_queue, provider_from_env, run_one


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False, default=str), flush=True)


def main():
    cli = argparse.ArgumentParser(prog='publisher')
    cli.add_argument('--data', default=default_data())
    cli.add_argument('--tenant', default=os.getenv('PUBLISHER_TENANT', 'demo'))
    sp = cli.add_subparsers(dest='action', required=True)
    sub = sp.add_parser('stage', help='Registrar un MP4 para este perfil.')
    sub.add_argument('file')
    sub = sp.add_parser('draft', help='Crear borrador; no lo sube.')
    sub.add_argument('asset_id')
    sub.add_argument('--title', required=True)
    sub.add_argument('--description', default='')
    sub.add_argument('--channel', required=True)
    sub.add_argument('--at', help='Hora ISO 8601 con zona, ej. 2027-01-05T17:00:00-03:00.')
    sub = sp.add_parser('approve', help='Aprobar un lote de IDs sin publicar todavía.')
    sub.add_argument('ids', nargs='+')
    sub = sp.add_parser('show')
    sub.add_argument('id')
    sub = sp.add_parser('cancel')
    sub.add_argument('id')
    sp.add_parser('list')
    sp.add_parser('new-api-token')
    sub = sp.add_parser('serve')
    sub.add_argument('--port', type=int, default=8787)
    sub = sp.add_parser('work')
    sub.add_argument('--live', action='store_true', help='Permite subir a YouTube vía OAuth.')
    sub.add_argument('--watch', action='store_true', help='Atender la cola en bucle.')
    args = cli.parse_args()
    if not TENANT.fullmatch(args.tenant):
        cli.error("Perfil inválido.")
    root = Path(args.data).expanduser().resolve()
    t = args.tenant
    try:
        if args.action == 'new-api-token':
            print(secrets.token_urlsafe(36))
            return 0
        q = make_queue(root)
        if args.action == 'stage':
            emit({'asset_id': stage(root, t, args.file)})
        elif args.action == 'draft':
            asset_path(root, t, args.asset_id)
            emit(q.create(t, asset_id=args.asset_id, title=args.title, description=args.description,
                          channel_id=args.channel, publish_at=args.at, private=not bool(args.at)))
        elif args.action == 'approve':
            emit(q.approve(t, args.ids))
        elif args.action == 'show':
            emit(q.get(t, args.id))
        elif args.action == 'list':
            emit(q.list(t))
        elif args.action == 'cancel':
            emit(q.cancel(t, args.id))
        elif args.action == 'serve':
            raw_publish = os.environ.get('PUBLISHER_PUBLISH_TOKENS')
            enabled = os.environ.get('PUBLISHER_ALLOW_REMOTE_APPROVAL') == '1'
            if enabled and not raw_publish:
                raise ValueError("Faltan los tokens separados de aprobación remota.")
            publish_tokens = parse_tokens(raw_publish) if enabled else None
            serve(q, root, parse_tokens(os.environ.get('PUBLISHER_TENANT_TOKENS')),
                  port=args.port, publisher_tokens=publish_tokens)
        elif args.action == 'work':
            if not args.live:
                emit({'live': False, 'approved': [j for j in q.list(t) if j['state'] == 'approved']})
                return 0
            provider = provider_from_env(root, t)
            while True:
                job = run_one(q, root, t, provider)
                if job:
                    emit(job)
                if not args.watch:
                    if job is None:
                        emit({'state': 'idle'})
                    return int(bool(job and job['state'] == 'needs_review'))
                if job is None:
                    time.sleep(15)
                # Re-issue an access token on idle ticks and each iteration
                # only if nearing expiration, when the provider supports it.
                if hasattr(provider, 'refresh_if_needed'):
                    provider.refresh_if_needed()
        return 0
    except (ValueError, KeyError, FileNotFoundError) as e:
        msg = e.args[0] if type(e) is ValueError and e.args else None
        print(str(msg or 'No se pudo completar la operación; revisá el perfil y el ID.'), file=sys.stderr)
        return 1
    except Exception:
        print('Operación detenida. Verificá la configuración, el acceso y la cola. No se reintentó una subida dudosa.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
