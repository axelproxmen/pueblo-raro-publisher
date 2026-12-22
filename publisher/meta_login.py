"""Private operator OAuth for Meta. The browser only receives a public app ID."""
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import re
import secrets
import ssl
import time
from urllib.parse import parse_qs, urlencode, urlsplit
import webbrowser

from .instagram import InstagramPublisher, OAUTH_SCOPES

FB_SCOPES = ("pages_show_list", "pages_read_engagement", "pages_manage_posts")


def authorization(platform, client_id, redirect, state):
    if platform == "instagram":
        base, scopes = "https://www.instagram.com/oauth/authorize", OAUTH_SCOPES
    elif platform == "facebook":
        base, scopes = "https://www.facebook.com/v27.0/dialog/oauth", FB_SCOPES
    else:
        raise ValueError
    params = dict(client_id=client_id, redirect_uri=redirect, state=state,
                  response_type="code", scope=",".join(scopes))
    if platform == "instagram":
        params["enable_fb_login"] = "false"
    return base + "?" + urlencode(params)


def parse_callback(target, path, state):
    url = urlsplit(target)
    if url.netloc or url.scheme or url.path != path or url.fragment:
        raise ValueError
    params = parse_qs(url.query, keep_blank_values=True, max_num_fields=12)
    if len(params.get("state", [])) != 1 or not secrets.compare_digest(params["state"][0].encode(), state.encode()):
        raise ValueError
    if "error" in params:
        return None
    if len(params.get("code", [])) != 1 or not params["code"][0]:
        raise ValueError
    return params["code"][0]


def browser_code(platform, config):
    redirect = config["redirect_uri"]
    address = urlsplit(redirect)
    if (address.scheme != "https" or address.username is not None or address.password is not None
            or address.query or address.fragment or not address.hostname
            or address.path != f"/oauth/{platform}"):
        raise ValueError
    state = secrets.token_urlsafe(32)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(config["certificate"], config["private_key"], password=lambda: b"")
    result = []

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            try:
                if self.headers.get("Host", "").lower() != address.netloc.lower():
                    raise ValueError
                result.append(parse_callback(self.path, address.path, state))
            except ValueError:
                self.send_error(400)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write("Volvé al panel de Pueblo Raro para ver el resultado.".encode())

    class LocalServer(HTTPServer):
        allow_reuse_address = False

        def get_request(self):
            sock, client = super().get_request()
            sock.settimeout(5)
            return context.wrap_socket(sock, server_side=True), client

        def handle_error(self, request, client_address):
            pass

    with LocalServer(("127.0.0.1", address.port or 443), Callback) as server:
        server.timeout = 1
        if not webbrowser.open(authorization(platform, config["client_id"], redirect, state)):
            raise RuntimeError
        deadline = time.monotonic() + 240
        while not result and time.monotonic() < deadline:
            server.handle_request()
    if not result or not result[0]:
        raise ValueError
    return result[0]


def request(host, path, params=None, *, form=False, bearer=None):
    headers = {"Accept": "application/json"}
    if bearer:
        headers["Authorization"] = "Bearer " + bearer
    encoded = urlencode(params or {})
    if form:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif encoded:
        path += "?" + encoded
    conn = http.client.HTTPSConnection(host, timeout=30)
    try:
        conn.request("POST" if form else "GET", path, encoded.encode() if form else None, headers)
        response = conn.getresponse()
        body = response.read(1048577)
        if response.status != 200 or len(body) > 1048576:
            raise ValueError
        data = json.loads(body)
        if not isinstance(data, dict) or "error" in data:
            raise ValueError
        return data
    except Exception:
        raise RuntimeError("Meta no confirmó el inicio de sesión.") from None
    finally:
        conn.close()


def exchange(platform, config, code):
    data = dict(client_id=config["client_id"], client_secret=config["client_secret"],
                code=code, redirect_uri=config["redirect_uri"])
    if platform == "instagram":
        data["grant_type"] = "authorization_code"
        response = request("api.instagram.com", "/oauth/access_token", data, form=True)
        items = response.get("data", [response])
        if len(items) != 1:
            raise ValueError
        granted = items[0].get("permissions", "")
        if isinstance(granted, str):
            granted = granted.split(",")
        if not set(OAUTH_SCOPES).issubset(granted):
            raise ValueError
        info = request("graph.instagram.com", "/access_token", dict(
            grant_type="ig_exchange_token", client_secret=config["client_secret"],
            access_token=items[0]["access_token"]))
        token = info["access_token"]
        account = InstagramPublisher(token).account()
        return [(account["id"], account["username"], token)]
    if platform != "facebook":
        raise ValueError
    token = request("graph.facebook.com", "/v27.0/oauth/access_token", data)["access_token"]
    granted = request("graph.facebook.com", "/v27.0/me/permissions", bearer=token)["data"]
    if not set(FB_SCOPES).issubset({item["permission"] for item in granted if item["status"] == "granted"}):
        raise ValueError
    pages = request("graph.facebook.com", "/v27.0/me/accounts",
                    dict(fields="id,name,tasks,access_token", limit=100), bearer=token)["data"]
    return [(str(p["id"]), p["name"], p["access_token"]) for p in pages
            if "CREATE_CONTENT" in p.get("tasks", []) and p.get("access_token")]


def login(platform, path):
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
        if (config["platform"] != platform or not re.fullmatch("[0-9]{1,32}", config["client_id"])
                or not config["client_secret"]):
            raise ValueError
        accounts = exchange(platform, config, browser_code(platform, config))
        if not accounts:
            raise ValueError
        return accounts
    except Exception:
        raise RuntimeError("Revisá la aplicación Meta, el retorno HTTPS y los permisos.") from None
