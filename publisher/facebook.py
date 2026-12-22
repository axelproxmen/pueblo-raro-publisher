"""Official Facebook Page Reels API transport. Callers authorize and schedule writes.

https://www.postman.com/meta/facebook/documentation/r56bjfd/facebook-api
"""
import http.client
import json
import os
import re
import stat
from pathlib import Path
from urllib.parse import urlencode, urlsplit

API_HOST = "graph.facebook.com"
UPLOAD_HOST = "rupload.facebook.com"
_ID = re.compile(r"[0-9]{1,32}\Z")
_VERSION = re.compile(r"v[1-9][0-9]{0,2}\.0\Z")
_STATUS = re.compile(r"[a-z_]{1,32}\Z")
_LINK = re.compile(r"(?:/reel/[0-9]+|(?:/[A-Za-z0-9_.-]+)?/videos/[0-9]+|/watch/?)\/?\Z")
_MAX_RESPONSE = 1024 * 1024


class FacebookError(RuntimeError):
    """A sanitized remote failure, with an optional known Reel video ID."""
    def __init__(self, message, *, video_id=None, graph_code=None):
        super().__init__(message)
        self.video_id = video_id
        self.graph_code = graph_code


def _valid_id(value):
    if type(value) is int:
        value = str(value)
    return value if isinstance(value, str) and _ID.fullmatch(value) else None


def _id(value):
    result = _valid_id(value)
    if result is None:
        raise FacebookError("Identificador de Facebook inválido.")
    return result


def _request(host, method, path, *, headers, body=None, video_id=None):
    conn = http.client.HTTPSConnection(host, timeout=90)
    try:
        conn.request(method, path, headers=headers, body=body)
        response = conn.getresponse()
        code = response.status
        raw = response.read(_MAX_RESPONSE + 1)
        if len(raw) > _MAX_RESPONSE:
            raise FacebookError("Facebook devolvió una respuesta demasiado larga.", video_id=video_id)
    except (OSError, ValueError, http.client.HTTPException):
        raise FacebookError("No se pudo confirmar la solicitud con Facebook.", video_id=video_id) from None
    finally:
        conn.close()
    if code in (401, 403):
        raise FacebookError("Facebook rechazó el acceso. Revisá el token de Página y sus permisos.", video_id=video_id)
    if code == 429:
        raise FacebookError("Facebook limitó la frecuencia de solicitudes.", video_id=video_id)
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError
    except (ValueError, UnicodeError):
        raise FacebookError(f"Facebook no devolvió una confirmación válida (HTTP {code}).",
                            video_id=video_id) from None
    if not 200 <= code < 300 or "error" in data:
        error = data.get("error")
        graph_code = error.get("code") if isinstance(error, dict) else None
        raise FacebookError(f"Facebook no confirmó la operación (HTTP {code}).",
                            video_id=video_id or _valid_id(data.get("video_id")),
                            graph_code=graph_code if type(graph_code) is int else None)
    return data


def _status(value):
    value = value.lower() if isinstance(value, str) else ""
    return value if _STATUS.fullmatch(value) else None


def _permalink(value):
    if not isinstance(value, str) or not value.isascii() or len(value) > 512:
        return None
    if any(ord(c) < 33 for c in value) or "\\" in value or "#" in value:
        return None
    if value.startswith("/") and not value.startswith("//"):
        value = "https://www.facebook.com" + value
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    if (url.scheme != "https" or url.netloc not in ("www.facebook.com", "facebook.com", "m.facebook.com")
            or not _LINK.fullmatch(url.path)):
        return None
    if url.path.rstrip("/") == "/watch":
        return value if re.fullmatch(r"v=[0-9]+", url.query) else None
    return value if not url.query else None


class FacebookPublisher:
    def __init__(self, page_token, *, version="v27.0"):
        if (not isinstance(page_token, str) or not 1 <= len(page_token) <= 4096
                or not page_token.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in page_token)):
            raise FacebookError("Token de Página de Facebook ausente o inválido.")
        if not isinstance(version, str) or not _VERSION.fullmatch(version):
            raise FacebookError("Versión de Graph API inválida.")
        self._token = page_token
        self._version = version

    def _call(self, method, route, params, *, video_id=None):
        headers = {"Authorization": "Bearer " + self._token, "Accept": "application/json"}
        path = "/" + self._version + "/" + route
        body = None
        if method == "GET":
            path += "?" + urlencode(params)
        else:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            body = urlencode(params).encode("ascii")
        return _request(API_HOST, method, path, headers=headers, body=body, video_id=video_id)

    def page(self):
        # category is a Page field, so /me cannot silently accept a User token.
        data = self._call("GET", "me", {"fields": "id,name,category"})
        if (not isinstance(data.get("name"), str) or not data["name"].strip()
                or not isinstance(data.get("category"), str) or not data["category"].strip()):
            raise FacebookError("Meta no confirmó la identidad de una Página de Facebook.")
        return {"id": _id(data.get("id")), "name": data["name"]}

    def _ensure_page(self, page_id):
        page_id = _id(page_id)
        if self.page()["id"] != page_id:
            raise FacebookError("El token de Facebook no corresponde a la Página aprobada.")
        return page_id

    def upload_local(self, path, *, page_id):
        """Initialize and upload a regular local file, without publishing it."""
        video_id = None
        try:
            path = Path(path)
            if not stat.S_ISREG(path.stat().st_mode):
                raise FacebookError("No se puede subir un video que no sea un archivo local regular.")
            with path.open("rb") as body:
                info = os.fstat(body.fileno())
                size = info.st_size
                if not stat.S_ISREG(info.st_mode) or size <= 0:
                    raise FacebookError("El archivo local no es un video válido para subir.")
                self._ensure_page(page_id)
                start = self._call("POST", "me/video_reels", {"upload_phase": "start"})
                video_id = _id(start.get("video_id"))
                upload_path = f"/video-upload/{self._version}/{video_id}"
                if start.get("upload_url") != f"https://{UPLOAD_HOST}{upload_path}":
                    raise FacebookError("Facebook no confirmó una URL de carga válida.", video_id=video_id)
                result = _request(UPLOAD_HOST, "POST", upload_path, headers={
                    "Authorization": "OAuth " + self._token,
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(size),
                    "Accept": "application/json",
                    "offset": "0",
                    "file_size": str(size),
                }, body=body, video_id=video_id)
                if result.get("success") is not True:
                    raise FacebookError("Facebook no confirmó la carga del archivo.", video_id=video_id)
        except (OSError, ValueError, TypeError):
            raise FacebookError("No se pudo leer el archivo de video local.", video_id=video_id) from None
        return video_id

    def finish(self, video_id, *, page_id, title, description, in_window=None):
        """Send a single publish request; a successful request is not verification."""
        video_id = _id(video_id)
        try:
            if not all(isinstance(field, str) for field in (title, description)):
                raise FacebookError("Título o descripción de Facebook inválidos.")
            try:
                title.encode("utf-8")
                description.encode("utf-8")
            except UnicodeError:
                raise FacebookError("Título o descripción de Facebook inválidos.") from None
            self._ensure_page(page_id)
            if in_window is not None and not in_window():
                raise ValueError("Fuera de la ventana aprobada.")
            data = self._call("POST", "me/video_reels", {
                "upload_phase": "finish", "video_id": video_id, "video_state": "PUBLISHED",
                "title": title, "description": description,
            }, video_id=video_id)
            if data.get("success") is not True:
                raise FacebookError("Facebook no confirmó la solicitud de publicación.")
        except FacebookError as exc:
            raise FacebookError(str(exc), video_id=video_id) from None

    def inspect(self, video_id, *, page_id):
        """Read actual Meta status; never infer publication from a finish response."""
        video_id = _id(video_id)
        try:
            page_id = self._ensure_page(page_id)
            # Older/limited Graph surfaces may reject optional fields. Only
            # GET is retried, with the minimum documented status query.
            for fields in ("id,from,status,permalink_url", "id,from,status", "status"):
                try:
                    data = self._call("GET", video_id, {"fields": fields}, video_id=video_id)
                    break
                except FacebookError as exc:
                    if exc.graph_code != 100 or fields == "status":
                        raise
            if _id(data.get("id")) != video_id:
                raise FacebookError("Facebook respondió con otro video.")
            owner = data.get("from")
            owner_id = _valid_id(owner.get("id")) if isinstance(owner, dict) else None
            if owner_id is not None and owner_id != page_id:
                raise FacebookError("El video no corresponde a la Página aprobada.")
            status = data.get("status")
            if not isinstance(status, dict):
                raise FacebookError("Facebook no confirmó el estado del video.")
            phase = status.get("publishing_phase")
            publishing_status = _status(phase.get("status")) if isinstance(phase, dict) else None
            video_status = _status(status.get("video_status"))
            if video_status is None and publishing_status is None:
                raise FacebookError("Facebook no confirmó el estado del video.")
            published = owner_id == page_id and publishing_status == "complete" and video_status == "ready"
            return {
                "id": video_id, "page_id": owner_id, "video_status": video_status,
                "publishing_status": publishing_status, "published": published,
                "permalink": _permalink(data.get("permalink_url")) if published else None,
            }
        except FacebookError as exc:
            raise FacebookError(str(exc), video_id=video_id) from None
