"""An intentionally local API. Tokens are mapped to server-provisioned tenants."""
from hmac import compare_digest
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from .assets import TENANT, asset_path
from .queue import QueueConflict


def parse_tokens(value):
    tokens = json.loads(value or '{}')
    if not isinstance(tokens, dict) or not tokens:
        raise ValueError("Configurá PUBLISHER_TENANT_TOKENS como objeto perfil→token.")
    if any(not TENANT.fullmatch(tenant) or not isinstance(t, str) or len(t) < 32
           or not t.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in t)
           for tenant, t in tokens.items()) or len(set(tokens.values())) != len(tokens):
        raise ValueError("Cada perfil necesita un token distinto de 32 caracteres o más.")
    return tokens


def serve(queue, root, tokens, port=8787):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(12)

        def log_message(self, *args):
            pass

        def reply(self, status, data):
            raw = json.dumps(data, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def tenant(self):
            auth = self.headers.get('Authorization', '')
            if not auth.startswith('Bearer '):
                return None
            value = auth[7:].encode('utf-8')
            return next((name for name, token in tokens.items() if compare_digest(value, token.encode())), None)

        def run_api(self, method):
            tenant = self.tenant()
            if not tenant:
                return self.reply(401, {'error': 'No autorizado.'})
            path = urlsplit(self.path).path
            try:
                if method == 'GET' and path == '/v1/jobs':
                    return self.reply(200, queue.list(tenant))
                if method == 'GET' and path.startswith('/v1/jobs/'):
                    return self.reply(200, queue.get(tenant, path.removeprefix('/v1/jobs/')))
                if method == 'POST' and path == '/v1/jobs':
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= 32768 or self.headers.get_content_type() != 'application/json':
                        return self.reply(400, {'error': 'Esperaba un objeto JSON de hasta 32 KiB.'})
                    body = json.loads(self.rfile.read(length))
                    known = {'asset_id','title','description','channel_id','publish_at','private'}
                    if not isinstance(body, dict) or set(body) - known or not {'asset_id','title','channel_id'} <= set(body):
                        return self.reply(400, {'error': 'Campos inválidos.'})
                    body.setdefault('description', '')
                    asset_path(root, tenant, body['asset_id'])
                    return self.reply(201, queue.create(tenant, **body))
                return self.reply(404, {'error': 'No encontrado.'})
            except (FileNotFoundError, KeyError):
                return self.reply(404, {'error': 'No encontrado.'})
            except QueueConflict:
                return self.reply(409, {'error': 'Ya existe un trabajo para este video y canal.'})
            except (ValueError, TypeError):
                return self.reply(400, {'error': 'Datos inválidos.'})

        def do_GET(self):
            self.run_api('GET')

        def do_POST(self):
            self.run_api('POST')

    with ThreadingHTTPServer(('127.0.0.1', port), Handler) as srv:
        srv.serve_forever()
