"""An intentionally local API. Tokens are mapped to server-provisioned tenants."""
from hmac import compare_digest
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from .assets import TENANT, asset_path
from .queue import QueueConflict
from . import control


def parse_tokens(value):
    tokens = json.loads(value or '{}')
    if not isinstance(tokens, dict) or not tokens:
        raise ValueError("Configurá PUBLISHER_TENANT_TOKENS como objeto perfil→token.")
    if any(not TENANT.fullmatch(tenant) or not isinstance(t, str) or len(t) < 32
           or not t.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in t)
           for tenant, t in tokens.items()) or len(set(tokens.values())) != len(tokens):
        raise ValueError("Cada perfil necesita un token distinto de 32 caracteres o más.")
    return tokens


def make_server(queue, root, tokens, port=8787, publisher_tokens=None, *, desktop=None):
    approved = publisher_tokens or {}
    if not approved.keys() <= tokens.keys() or set(approved.values()) & set(tokens.values()):
        raise ValueError("Los permisos de publicación requieren tokens separados para perfiles existentes.")
    by_platform = control.queues(root)
    by_platform["youtube"] = queue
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

        def identity(self):
            auth = self.headers.get('Authorization', '')
            if not auth.startswith('Bearer ') or len(auth) > 512:
                return None, False
            value = auth[7:].encode('utf-8')
            for mapping, can_publish in ((tokens, False), (approved, True)):
                for name, token in mapping.items():
                    if compare_digest(value, token.encode()):
                        return name, can_publish
            return None, False

        def read_body(self):
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 262144 or self.headers.get_content_type() != 'application/json':
                raise ValueError("Esperaba un objeto JSON.")
            return json.loads(self.rfile.read(size))

        def run_v2(self, tenant, can_publish, method, path):
            if desktop is not None and path.startswith("/v2/desktop/"):
                action = path.removeprefix("/v2/desktop/")
                if action == "status" and method == "GET":
                    return self.reply(200, desktop.invoke(tenant, action, {}))
                if method == "POST" and action in ("setup", "publish", "refresh"):
                    if action != "setup" and not can_publish:
                        return self.reply(403, {"error": "Se requiere autorización."})
                    return self.reply(200, desktop.invoke(tenant, action, self.read_body()))
                return self.reply(404, {"error": "No encontrado."})
            if desktop is not None and path.endswith("/approve"):
                return self.reply(403, {"error": "Usá la revisión conjunta desde Jarvis."})
            if method == "POST" and path in ("/v2/campaign/preview", "/v2/campaign/approve"):
                approval = path.endswith("/approve")
                if approval and not can_publish:
                    return self.reply(403, {"error": "Se requiere permiso de aprobación."})
                data = self.read_body()
                fields = {"jobs", "review_id"} if approval else {"jobs"}
                if not isinstance(data, dict) or set(data) != fields:
                    raise ValueError
                if approval:
                    return self.reply(200, control.approve_campaign(tenant, by_platform, **data))
                return self.reply(200, control.preview_campaign(tenant, by_platform, **data))
            if method == "GET" and path == "/v2/platforms":
                return self.reply(200, control.readiness(root, tenant))
            if method == "GET" and path == "/v2/numbered-batch":
                return self.reply(200, control.numbered_manifest(root, tenant))
            parts = path.split("/")
            if len(parts) < 4 or parts[2] not in by_platform:
                return self.reply(404, {"error":"No encontrado."})
            platform = parts[2]
            q = by_platform[platform]
            if method == "POST" and parts[3:] == ["results"] and platform in control.NETWORKS:
                data = self.read_body()
                if not isinstance(data, dict) or set(data) != {"job_ids"}:
                    raise ValueError
                return self.reply(200, q.results(tenant, data["job_ids"]))
            if method == "GET" and parts[3:] == ["jobs"]:
                return self.reply(200, q.list(tenant))
            if method == "GET" and len(parts) == 5 and parts[3] == "jobs":
                return self.reply(200, q.get(tenant, parts[4]))
            if method == "POST" and parts[3:] == ["draft"]:
                draft = self.read_body()
                return self.reply(201, control.prepare(root, tenant, platform, q, [draft])[0])
            if method == "POST" and parts[3:] == ["drafts"]:
                data = self.read_body()
                keys = {"asset_ids","titles","descriptions","destination_id","start","interval_minutes"}
                if not isinstance(data, dict) or set(data) != keys:
                    raise ValueError("Campos del lote inválidos.")
                entries = control.spaced_entries(data["asset_ids"],data["titles"],data["descriptions"],
                          data["destination_id"],data["start"],data["interval_minutes"])
                return self.reply(201, control.prepare(root,tenant,platform,q,entries))
            if method == "POST" and parts[3:] == ["preview"]:
                data = self.read_body()
                if not isinstance(data, dict) or set(data) != {"job_ids"}:
                    raise ValueError("Campos de vista previa inválidos.")
                return self.reply(200, control.preview(tenant,platform,q,data["job_ids"]))
            if method == "POST" and parts[3:] == ["approve"]:
                if not can_publish:
                    return self.reply(403, {"error":"La aprobación remota no está habilitada para esta conexión."})
                data = self.read_body()
                if not isinstance(data, dict) or set(data) != {"job_ids","review_id"}:
                    raise ValueError("Campos de aprobación inválidos.")
                return self.reply(200, control.approve(tenant,platform,q,data["job_ids"],data["review_id"]))
            return self.reply(404, {"error":"No encontrado."})

        def run_api(self, method):
            tenant, can_publish = self.identity()
            if not tenant:
                return self.reply(401, {'error': 'No autorizado.'})
            path = urlsplit(self.path).path
            try:
                if path.startswith('/v2/'):
                    return self.run_v2(tenant, can_publish, method, path)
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

    return ThreadingHTTPServer(('127.0.0.1', port), Handler)


def serve(queue, root, tokens, port=8787, publisher_tokens=None):
    with make_server(queue, root, tokens, port, publisher_tokens) as srv:
        srv.serve_forever()
