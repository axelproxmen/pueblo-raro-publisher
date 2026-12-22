"""Read provider status without claiming, retrying, or changing the approved job."""
from datetime import datetime

from .queue import _now
from .service import assert_matches
from .youtube import VIDEO


def inspect_job(platform, job, provider, started):
    remote_id = job["remote_id"]
    if platform == "facebook":
        video = provider.inspect(remote_id, page_id=job["channel_id"])
        if video["id"] != remote_id or video.get("page_id") != job["channel_id"]:
            return "owner_unconfirmed", None
        if video["published"] is True:
            return "published", video.get("permalink")
        if any(video.get(k) in ("failed", "error") for k in ("video_status", "publishing_status")):
            return "failed", None
        return "unconfirmed", None
    if platform == "instagram":
        reel = provider.inspect(remote_id)
        if reel["id"] == remote_id and reel["media_product_type"] == "REELS":
            return "reel_confirmed", reel["permalink"]
        return "unconfirmed", None
    if platform != "youtube" or not VIDEO.fullmatch(remote_id):
        raise ValueError("Destino inválido.")
    video = provider.inspect(remote_id)
    if video["id"] != remote_id or video["channel_id"] != job["channel_id"]:
        return "owner_unconfirmed", None
    if (video.get("upload_status") in ("failed", "deleted", "rejected")
            or video.get("processing_status") in ("failed", "terminated")):
        return "failed", None
    now = datetime.fromisoformat(started)
    due = datetime.fromisoformat(job["publish_at"]) if job["publish_at"] else None
    if video["privacy"] == "public":
        if not due or now < due:
            return "unexpected_public", None
        if video.get("upload_status") != "processed":
            return "public_processing_unconfirmed", None
        return "published", "https://www.youtube.com/watch?v=" + remote_id
    if video["privacy"] == "private" and due and now >= due:
        return "still_private", None
    try:
        assert_matches(job, video)
    except ValueError:
        return "settings_changed", None
    return ("scheduled" if due else "private"), None


def verify(queue, tenant, platform, ids, connect):
    jobs = queue.results(tenant, ids)
    if len(set(ids)) != len(ids):
        raise ValueError("IDs repetidos.")
    if any(job["remote_id"] for job in jobs):
        destination, provider, *_ = connect()
    results = []
    for job in jobs:
        key = job["id"]
        if not job["remote_id"]:
            results.append({"id": key, "error": "missing_remote_id"})
            continue
        if job["channel_id"] != destination:
            results.append({"id": key, "error": "wrong_destination"})
            continue
        started = _now()
        try:
            state, url = inspect_job(platform, job, provider, started)
        except Exception:
            state, url = "unconfirmed", None
        queue.record_check(tenant, key, job["remote_id"], started, state, url)
        results.append(queue.results(tenant, [key])[0])
    return results
