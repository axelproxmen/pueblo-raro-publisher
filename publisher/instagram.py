"""Instagram API with Instagram Login adapter; only the caller may authorize publication.

Uses Meta's Reel container workflow. `prepare` does not publish, while `publish`
is a single remote write with no retry. The worker must reconcile uncertain writes.
See https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/content-publishing/
"""
import http.client
import ipaddress
import json
import re
from urllib.parse import urlencode, urlsplit

API_HOST = "graph.instagram.com"
# Use the scope named in the Business Login docs. Some App Review material
# spells the corresponding permission label "content_publishing".
OAUTH_SCOPES = ("instagram_business_basic", "instagram_business_content_publish")
_ID = re.compile(r"[0-9]{1,32}\Z")
_VERSION = re.compile(r"v[1-9][0-9]{0,2}\.0\Z")
_HANDLE = re.compile(r"[A-Za-z0-9_.]{1,30}\Z")
_REEL = re.compile(r"/reel/[A-Za-z0-9_-]{1,64}/?\Z")
_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\Z")
_STATUS = {"EXPIRED", "ERROR", "FINISHED", "IN_PROGRESS", "PUBLISHED"}
_MAX_RESPONSE = 1024 * 1024


class InstagramError(RuntimeError):
    """Sanitized provider error; preserve any known non-secret media ID."""
    def __init__(self, message, *, media_id=None):
        super().__init__(message)
        self.media_id = media_id


def _id(value):
    if type(value) is int:
        value = str(value)
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise InstagramError("Identificador de Instagram inválido.")
    return value


def _video_url(value):
    # We do not fetch this URL locally. It is normally signed and provided by
    # the operator's private media staging backend, not an untrusted URL tool.
    try:
        if (not isinstance(value, str) or not 1 <= len(value) <= 8192
                or not value.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in value)
                or any(c in value for c in "\\<>\x22\x27")):
            raise ValueError
        url = urlsplit(value)
        host = url.hostname
        if (url.scheme != "https" or not host or not _HOST.fullmatch(host)
                or "." not in host or any(not label for label in host.split("."))
                or host in ("localhost", "localhost.localdomain")
                or host.endswith((".localhost", ".local", ".internal", ".test", ".invalid", ".onion"))
                or url.username is not None or url.password is not None
                or url.port not in (None, 443) or url.fragment or not url.path.strip("/")):
            raise ValueError
        try:
            ipaddress.ip_address(host)
        except ValueError:
            # Reject ambiguous numeric IP encodings as well.
            if not any(c.isalpha() for c in host.split(".")[-1]):
                raise ValueError from None
        else:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise InstagramError("El video requiere una URL HTTPS válida del almacenamiento.") from None
    return value


def _request(method, path, *, headers, body=None):
    conn = http.client.HTTPSConnection(API_HOST, timeout=30)
    try:
        conn.request(method, path, headers=headers, body=body)
        response = conn.getresponse()
        status = response.status
        raw = response.read(_MAX_RESPONSE + 1)
        if len(raw) > _MAX_RESPONSE:
            raise InstagramError("Meta devolvió una respuesta de tamaño inesperado.")
        return status, raw
    except (OSError, ValueError, http.client.HTTPException):
        raise InstagramError("No se pudo confirmar la solicitud con Meta.") from None
    finally:
        conn.close()


def validate_caption(caption):
    if (not isinstance(caption, str) or len(caption) > 2200 or caption.count("#") > 30
            or caption.count("@") > 20 or any((ord(c) < 32 and c not in "\n\t") or 0xd800 <= ord(c) <= 0xdfff for c in caption)):
        raise ValueError("La descripción supera los límites o contiene caracteres inválidos.")


class InstagramPublisher:
    """Client for one Instagram professional account, using a caller-held token."""
    def __init__(self, access_token, *, version="v27.0"):
        if (not isinstance(access_token, str) or not 1 <= len(access_token) <= 4096
                or not access_token.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in access_token)):
            raise InstagramError("Token de Instagram ausente o inválido.")
        if not isinstance(version, str) or not _VERSION.fullmatch(version):
            raise InstagramError("Versión de Graph API inválida.")
        self._token = access_token
        self._version = version

    def _call(self, method, route, params=None):
        headers = {"Authorization": "Bearer " + self._token, "Accept": "application/json"}
        url, body = "/" + self._version + "/" + route, None
        if method == "GET" and params:
            url += "?" + urlencode(params)
        if method == "POST":
            headers["Content-Type"] = "application/json; charset=utf-8"
            body = json.dumps(params, ensure_ascii=True).encode("ascii")
        code, raw = _request(method, url, headers=headers, body=body)
        if code in (401, 403):
            raise InstagramError("Meta rechazó el acceso. Revisá el token y sus permisos.")
        if code == 429:
            raise InstagramError("Meta limitó la frecuencia de solicitudes.")
        if code != 200:
            raise InstagramError(f"Meta no confirmó la operación (HTTP {code}).")
        try:
            data = json.loads(raw)
            if not isinstance(data, dict) or "error" in data:
                raise ValueError
        except (ValueError, UnicodeError):
            raise InstagramError("Meta no devolvió una confirmación válida.") from None
        return data

    def account(self):
        data = self._call("GET", "me", {"fields": "user_id,username"})
        name = data.get("username")
        if not isinstance(name, str) or not _HANDLE.fullmatch(name):
            raise InstagramError("Meta no confirmó el nombre de la cuenta profesional.")
        # The scoped Graph node `id` is not interchangeable with `user_id`.
        return {"id": _id(data.get("user_id")), "username": name}

    def _ensure_account(self, account_id):
        account_id = _id(account_id)
        if self.account()["id"] != account_id:
            raise InstagramError("El token no corresponde a la cuenta aprobada.")
        return account_id

    def prepare(self, video_url, *, caption, account_id):
        url = _video_url(video_url)
        try:
            validate_caption(caption)
        except ValueError as exc:
            raise InstagramError(str(exc)) from None
        account_id = self._ensure_account(account_id)
        data = self._call("POST", account_id + "/media", {
            "media_type": "REELS", "video_url": url, "caption": caption, "share_to_feed": True,
        })
        return _id(data.get("id"))

    def status(self, container_id):
        container_id = _id(container_id)
        data = self._call("GET", container_id, {"fields": "status_code"})
        status = data.get("status_code")
        if _id(data.get("id")) != container_id or not isinstance(status, str) or status not in _STATUS:
            raise InstagramError("Meta no confirmó el estado del contenedor.")
        return status

    def publish(self, container_id, *, account_id, in_window=None):
        container_id = _id(container_id)
        account_id = self._ensure_account(account_id)
        if self.status(container_id) != "FINISHED":
            raise InstagramError("El contenedor no está listo para publicar o ya fue usado.")
        if in_window is not None and not in_window():
            raise ValueError("Fuera de la ventana aprobada.")
        data = self._call("POST", account_id + "/media_publish", {"creation_id": container_id})
        media_id = _id(data.get("id"))
        if data.get("config_issue"):
            raise InstagramError("Meta publicó el Reel pero informó una incidencia en su configuración.",
                                 media_id=media_id)
        return media_id

    def inspect(self, media_id):
        media_id = _id(media_id)
        data = self._call("GET", media_id, {"fields": "id,permalink,media_product_type"})
        permalink = data.get("permalink")
        try:
            link = urlsplit(permalink)
            if (not isinstance(permalink, str) or any(ord(c) < 33 for c in permalink)
                    or link.scheme != "https" or link.netloc not in {"www.instagram.com", "instagram.com"}
                    or not _REEL.fullmatch(link.path) or link.query or link.fragment
                    or _id(data.get("id")) != media_id or data.get("media_product_type") != "REELS"):
                raise ValueError
        except (TypeError, ValueError, AttributeError):
            raise InstagramError("Meta no confirmó un enlace válido para el Reel.", media_id=media_id) from None
        return {"id": media_id, "permalink": permalink, "media_product_type": "REELS"}
