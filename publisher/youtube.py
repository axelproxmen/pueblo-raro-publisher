"""Official YouTube Data API adapter. Access tokens remain in memory.

OAuth needs OAUTH_SCOPES to upload and confirm channel identity/status.
Uncertain writes are never retried automatically; a worker must reconcile them.
"""
from datetime import datetime, timedelta, timezone
import http.client
import json
import os
import re
import stat
from urllib.parse import parse_qs, urlencode, urlsplit

OAUTH_SCOPES = (
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
)
API_HOST = "www.googleapis.com"
UPLOAD_PATH = "/upload/youtube/v3/videos"
UPLOAD_HOSTS = {API_HOST, "youtube.googleapis.com"}
CHANNEL = re.compile(r"UC[A-Za-z0-9_-]{22}\Z")
VIDEO = re.compile(r"[A-Za-z0-9_-]{11}\Z")
_RESPONSE_LIMIT = 1024 * 1024
_MIN_SCHEDULE_LEAD = timedelta(minutes=5)


class YouTubeError(RuntimeError):
    """Sanitized provider failure with an optional known remote video ID."""
    def __init__(self, message, *, video_id=None):
        super().__init__(message)
        self.video_id = video_id


def _request(host, method, target, *, headers=None, body=None, timeout=30):
    connection = http.client.HTTPSConnection(host, timeout=timeout)
    try:
        connection.request(method, target, body=body, headers=headers or {})
        response = connection.getresponse()
        data = response.read(_RESPONSE_LIMIT + 1)
        if len(data) > _RESPONSE_LIMIT:
            raise YouTubeError("Google returned an unexpected response size.")
        return response.status, {k.lower(): v for k, v in response.getheaders()}, data
    except (OSError, http.client.HTTPException, ValueError):
        raise YouTubeError("Google request could not be confirmed.") from None
    finally:
        connection.close()


def _json(data):
    try:
        obj = json.loads(data)
    except (ValueError, UnicodeError):
        raise YouTubeError("Google returned an invalid response.") from None
    if not isinstance(obj, dict):
        raise YouTubeError("Google returned an invalid response.")
    return obj


def _require(status, valid, action):
    if status in valid:
        return
    if status == 401:
        raise YouTubeError("Google authorization expired or was revoked.")
    if status == 403:
        raise YouTubeError("Google denied the request; check OAuth scopes and quota.")
    if status == 429:
        raise YouTubeError("Google rate limited the request.")
    raise YouTubeError(f"Google did not confirm {action} (HTTP {status}).")


def _utc_time(value):
    try:
        moment = value if isinstance(value, datetime) else datetime.fromisoformat(value)
        if moment.utcoffset() is None:
            raise ValueError
        return moment.astimezone(timezone.utc).replace(microsecond=0)
    except (ValueError, TypeError, OverflowError):
        raise YouTubeError("Use a valid publication time with a timezone.") from None


def _resumable_target(location):
    try:
        url = urlsplit(location)
        if (url.scheme != "https" or url.netloc.lower() not in UPLOAD_HOSTS
                or url.path != UPLOAD_PATH or url.fragment
                or not parse_qs(url.query).get("upload_id")):
            raise ValueError
        return url.hostname, f"{url.path}?{url.query}"
    except (ValueError, TypeError, AttributeError):
        raise YouTubeError("Google did not provide a trusted resumable upload URL.") from None


def refresh_access_token(client_id, client_secret, refresh_token):
    """Exchange a refresh token without persisting it or returning raw errors."""
    if not all(isinstance(x, str) and x and not any(c.isspace() for c in x)
               for x in (client_id, client_secret, refresh_token)):
        raise YouTubeError("Google OAuth credentials are incomplete or invalid.")
    body = urlencode({
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }).encode("ascii")
    status, _, data = _request("oauth2.googleapis.com", "POST", "/token", body=body,
                               headers={"Content-Type": "application/x-www-form-urlencoded"})
    _require(status, {200}, "OAuth token refresh")
    token = _json(data).get("access_token")
    if not isinstance(token, str) or not token or any(c.isspace() for c in token):
        raise YouTubeError("Google did not return an access token.")
    return token


class YouTubePublisher:
    def __init__(self, access_token):
        if (not isinstance(access_token, str) or not access_token
                or not access_token.isascii()
                or any(ord(c) < 33 or ord(c) > 126 for c in access_token)):
            raise YouTubeError("Google access token is missing or invalid.")
        self._headers = {"Authorization": f"Bearer {access_token}"}

    def channel_id(self):
        """Return the unique channel associated with the authorized credential."""
        status, _, data = _request(API_HOST, "GET",
                                   "/youtube/v3/channels?part=id&mine=true",
                                   headers=self._headers)
        _require(status, {200}, "channel lookup")
        obj = _json(data)
        items = obj.get("items")
        if (not isinstance(items, list) or len(items) != 1 or obj.get("nextPageToken")
                or not isinstance(items[0], dict)):
            raise YouTubeError("Could not identify one authorized YouTube channel.")
        channel = items[0].get("id")
        if not isinstance(channel, str) or not CHANNEL.fullmatch(channel):
            raise YouTubeError("Could not identify one authorized YouTube channel.")
        return channel

    def upload(self, path, *, title, description, channel_id, publish_at=None, synthetic=False):
        """Upload privately, optionally attaching an explicit future publication time."""
        if (not isinstance(title, str) or not title.strip() or len(title) > 100
                or any(c in title for c in "<>\r\n\0") or not isinstance(description, str)
                or len(description.encode("utf-8", errors="replace")) > 5000
                or any(c in description for c in "<>\0")
                or not isinstance(synthetic, bool)):
            raise YouTubeError("Invalid YouTube title, description, or disclosure.")
        if not isinstance(channel_id, str) or not CHANNEL.fullmatch(channel_id):
            raise YouTubeError("The target YouTube channel ID is invalid.")
        meta = {
            "snippet": {"title": title, "description": description, "categoryId": "22"},
            "status": {"privacyStatus": "private"},
        }
        if synthetic:
            meta["status"]["containsSyntheticMedia"] = True
        scheduled_for = None
        if publish_at is not None:
            scheduled_for = _utc_time(publish_at)
            if scheduled_for <= datetime.now(timezone.utc) + _MIN_SCHEDULE_LEAD:
                raise YouTubeError("Choose a publication time more than five minutes ahead.")
            meta["status"]["publishAt"] = scheduled_for.isoformat().replace("+00:00", "Z")
        try:
            with open(path, "rb") as file:
                info = os.fstat(file.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
                    raise YouTubeError("The selected media must be a nonempty local file.")
                if self.channel_id() != channel_id:
                    raise YouTubeError("The authorized YouTube channel does not match the approved destination.")
                # YouTube can publish immediately if given a past publishAt.
                # Check again after the channel request, before the upload is initiated.
                if scheduled_for and scheduled_for <= datetime.now(timezone.utc) + _MIN_SCHEDULE_LEAD:
                    raise YouTubeError("Choose a publication time more than five minutes ahead.")
                size = str(info.st_size)
                status, headers, _ = _request(
                    API_HOST, "POST", f"{UPLOAD_PATH}?uploadType=resumable&part=snippet,status",
                    headers={**self._headers, "Content-Type": "application/json; charset=UTF-8",
                             "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": size},
                    body=json.dumps(meta).encode("utf-8"),
                )
                _require(status, {200, 201}, "upload session creation")
                host, target = _resumable_target(headers.get("location"))
                if scheduled_for and scheduled_for <= datetime.now(timezone.utc) + _MIN_SCHEDULE_LEAD:
                    raise YouTubeError("Insufficient time remaining to start the upload.")
                status, _, data = _request(
                    host, "PUT", target, timeout=180,
                    headers={**self._headers, "Content-Type": "video/mp4", "Content-Length": size},
                    body=file,
                )
        except (OSError, TypeError, ValueError):
            raise YouTubeError("The selected local media could not be read.") from None
        _require(status, {200, 201}, "video upload; check YouTube Studio before attempting it again")
        obj = _json(data)
        vid = obj.get("id")
        if not isinstance(vid, str) or not VIDEO.fullmatch(vid):
            raise YouTubeError("YouTube did not confirm a video ID; reconcile in YouTube Studio.")
        state, snippet = obj.get("status"), obj.get("snippet")
        if (not isinstance(state, dict) or not isinstance(snippet, dict)
                or snippet.get("channelId") != channel_id or state.get("privacyStatus") != "private"):
            raise YouTubeError("YouTube did not confirm the approved channel and private visibility.",
                               video_id=vid)
        try:
            actual_publish = _utc_time(state.get("publishAt")) if state.get("publishAt") else None
        except YouTubeError:
            raise YouTubeError("YouTube returned an unexpected publication time.", video_id=vid) from None
        if actual_publish != scheduled_for:
            raise YouTubeError("YouTube did not confirm the approved publication time.", video_id=vid)
        if state.get("uploadStatus") in {"failed", "rejected", "deleted"}:
            raise YouTubeError("YouTube rejected or removed the received video.", video_id=vid)
        return vid

    def inspect(self, video_id):
        """Read the real owner-visible video state; a missing processing value stays unknown."""
        if not isinstance(video_id, str) or not VIDEO.fullmatch(video_id):
            raise YouTubeError("The YouTube video ID is invalid.")
        channel_id = self.channel_id()
        q = urlencode({"id": video_id, "part": "snippet,status,processingDetails"})
        status, _, data = _request(API_HOST, "GET", f"/youtube/v3/videos?{q}", headers=self._headers)
        _require(status, {200}, "video-state lookup")
        items = _json(data).get("items")
        if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
            raise YouTubeError("YouTube did not return the requested video.")
        obj = items[0]
        snippet, state = obj.get("snippet"), obj.get("status")
        if (obj.get("id") != video_id or not isinstance(snippet, dict)
                or snippet.get("channelId") != channel_id or not isinstance(state, dict)):
            raise YouTubeError("YouTube did not confirm the requested video and channel.")
        privacy = state.get("privacyStatus")
        if privacy not in ("private", "public", "unlisted"):
            raise YouTubeError("YouTube did not confirm video visibility.")
        processing = obj.get("processingDetails")
        return {
            "id": video_id, "channel_id": channel_id, "privacy": privacy,
            "publish_at": state.get("publishAt"), "upload_status": state.get("uploadStatus"),
            "processing_status": processing.get("processingStatus") if isinstance(processing, dict) else None,
        }
