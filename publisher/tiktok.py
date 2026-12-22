"""Owner-approved TikTok inbox transfer. No Direct Post or scheduled publication."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit, parse_qs

from .assets import MAX_BYTES, asset_path
from .queue import Queue, _SCHEMA

PUBLISH_ID = re.compile(r"[A-Za-z0-9_.~-]{1,64}")
CHUNK = 10 * 1024 * 1024


class InboxQueue(Queue):
    schema = _SCHEMA.replace("'uploaded_private','scheduled'", "'inbox_delivered'")
    success_states = ("inbox_delivered",)

    def __init__(self, root):
        Path(root).mkdir(mode=0o700, parents=True, exist_ok=True)
        super().__init__(Path(root) / "tiktok-inbox.sqlite3")

    def _validate_destination(self, channel_id, private, publish_at):
        if not private or publish_at:
            raise ValueError("TikTok solo admite entrega al editor sin horario.")

    def validate_remote(self, value):
        if not isinstance(value, str) or not PUBLISH_ID.fullmatch(value):
            raise ValueError("ID de transferencia inválido.")


def request(host, method, path, headers, body=None):
    conn = http.client.HTTPSConnection(host, timeout=90)
    try:
        conn.request(method, path, headers=headers, body=body)
        response = conn.getresponse()
        data = response.read(1048577)
        if len(data) > 1048576:
            raise ValueError
        return response.status, data
    except (OSError, ValueError, http.client.HTTPException):
        raise RuntimeError("TikTok no confirmó la operación.") from None
    finally:
        conn.close()


class TikTokInbox:
    def __init__(self, token, destination):
        if not token or not re.fullmatch("[!-~]{1,4096}", token) or not re.fullmatch("[A-Za-z0-9_-]{1,128}", destination):
            raise ValueError("Falta el token o el open_id de TikTok.")
        self.token = token
        self.destination = destination

    def api(self, route, payload=None):
        headers = {"Authorization": "Bearer " + self.token, "Content-Type": "application/json; charset=UTF-8"}
        code, raw = request("open.tiktokapis.com", "GET" if payload is None else "POST",
                            "/v2/" + route, headers, None if payload is None else json.dumps(payload).encode())
        try:
            result = json.loads(raw)
            if code == 200 and result["error"]["code"] == "ok" and isinstance(result["data"], dict):
                return result["data"]
        except (ValueError, TypeError, KeyError):
            pass
        raise RuntimeError("TikTok no confirmó la solicitud. Revisá permisos y límites.")

    def verify(self):
        user = self.api("user/info/?fields=open_id")["user"]
        if user["open_id"] != self.destination:
            raise ValueError("El token corresponde a otra cuenta.")
        return self.destination

    def transfer(self, stream, size, checkpoint):
        chunk = min(size, CHUNK)
        count = size // chunk
        init = self.api("post/publish/inbox/video/init/", {"source_info": {
            "source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk, "total_chunk_count": count}})
        key = init["publish_id"]
        checkpoint(key)
        url = urlsplit(init["upload_url"])
        if (url.scheme != "https" or url.netloc != "open-upload.tiktokapis.com"
                or url.path != "/video/" or url.fragment
                or not {"upload_id", "upload_token"} <= parse_qs(url.query).keys()):
            raise ValueError("Destino de transferencia inválido.")
        for index in range(count):
            start = index * chunk
            last = index == count - 1
            end = size if last else start + chunk
            block = stream.read(end - start)
            if len(block) != end - start:
                raise ValueError("Cambió el archivo.")
            code, _ = request(url.netloc, "PUT", url.path + "?" + url.query, {
                "Content-Type": "video/mp4", "Content-Length": str(len(block)),
                "Content-Range": f"bytes {start}-{end-1}/{size}"}, block)
            if code != (201 if last else 206):
                raise RuntimeError("Transferencia sin confirmar.")
        for attempt in range(6):
            if attempt:
                time.sleep(6)
            status = self.api("post/publish/status/fetch/", {"publish_id": key})["status"]
            if status != "PROCESSING_UPLOAD":
                break
        return status


def run_one(queue, root, tenant, provider):
    job = queue.claim(tenant)
    if not job:
        return None
    key = job["id"]
    remote = None

    def checkpoint(value):
        nonlocal remote
        queue.checkpoint(tenant, key, remote_id=value)
        remote = value

    try:
        if provider.verify() != job["channel_id"]:
            raise ValueError
        with asset_path(root, tenant, job["asset_id"]).open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            if not 0 < size <= MAX_BYTES or hashlib.file_digest(stream, "sha256").hexdigest() != job["asset_id"]:
                raise ValueError
            stream.seek(0)
            status = provider.transfer(stream, size, checkpoint)
        if status == "SEND_TO_USER_INBOX":
            return queue.finish(tenant, key, "inbox_delivered", remote_id=remote,
                                detail="Abrí la notificación de TikTok para editar y confirmar.")
    except Exception:
        pass
    return queue.finish(tenant, key, "needs_review", remote_id=remote,
                        detail="Entrega sin confirmar. Revisá TikTok antes de cualquier otro envío.")
