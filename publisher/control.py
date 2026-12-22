"""Owner-controlled orchestration for official publishing workers."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
import json
import os
import re
from tempfile import NamedTemporaryFile

from .assets import asset_path, file_id
from .facebook_cli import FacebookQueue, validate_facebook
from .instagram_cli import InstagramQueue
from .instagram import validate_caption
from .queue import QueueConflict, _ident, _timestamp
from .service import make_queue
from .youtube import CHANNEL
from .tiktok import InboxQueue

NETWORKS = ("youtube", "instagram", "facebook")
ALL_NETWORKS = NETWORKS + ("tiktok",)
DESTINATIONS = NETWORKS + ("tiktok_inbox",)
BATCH_MAX = 30


QUEUE_FACTORIES = {"youtube": make_queue, "instagram": InstagramQueue, "facebook": FacebookQueue, "tiktok_inbox": InboxQueue}


def queues(root):
    return {name: factory(root) for name, factory in QUEUE_FACTORIES.items()}


def limits(platform):
    if platform not in ALL_NETWORKS:
        raise ValueError("Red no disponible.")
    if platform == "tiktok":
        return {"mode": "manual", "reason": "La publicación por Direct Post requiere un caso de uso admitido y auditoría. Usá TikTok Studio."}
    return {"mode": "official_api", "approval_required": True}


def prepare(root, tenant, platform, queue, entries):
    if platform not in DESTINATIONS or not isinstance(entries, list) or not 1 <= len(entries) <= BATCH_MAX:
        raise ValueError("Elegí de 1 a 30 videos y una red que admita programación.")
    for e in entries:
        if not isinstance(e, dict) or "asset_id" not in e:
            raise ValueError("Faltan datos del borrador.")
        p = asset_path(root, tenant, e["asset_id"])
        if file_id(p) != e["asset_id"]:
            raise ValueError("El MP4 registrado cambió.")
        if platform == "youtube" and not CHANNEL.fullmatch(e.get("channel_id", "") if isinstance(e.get("channel_id"), str) else ""):
            raise ValueError("El ID de canal de YouTube no es válido.")
        if platform == "youtube" and e.get("publish_at") is not None:
            scheduled = datetime.fromisoformat(_timestamp(e["publish_at"]))
            if scheduled.microsecond or scheduled <= datetime.now(timezone.utc) + timedelta(minutes=5):
                raise ValueError("YouTube requiere segundos enteros y más de cinco minutos de margen.")
        if platform == "instagram":
            if not all(isinstance(e.get(k), str) for k in ("title", "description")):
                raise ValueError("El título y la descripción deben ser texto.")
            validate_caption(e["title"].strip() + ("\n\n" + e["description"] if e["description"] else ""))
        if platform == "facebook":
            validate_facebook(p)
    return queue.create_many(tenant, entries)


def spaced_entries(asset_ids, titles, descriptions, destination, start, minutes=30):
    if type(minutes) is not int or not 5 <= minutes <= 1440:
        raise ValueError("Intervalo inválido (de 5 a 1440 minutos).")
    if not all(isinstance(v, list) for v in (asset_ids, titles, descriptions)):
        raise ValueError("Se esperaban listas de videos y textos.")
    if not 1 <= len(asset_ids) == len(titles) == len(descriptions) <= BATCH_MAX:
        raise ValueError("El lote debe tener de 1 a 30 videos con títulos y descripciones.")
    if any(not isinstance(x, str) for x in asset_ids) or len(set(asset_ids)) != len(asset_ids):
        raise ValueError("El lote contiene identificadores inválidos o duplicados.")
    try:
        if not isinstance(start, str) or "T" not in start or len(start) > 64:
            raise ValueError
        dt = datetime.fromisoformat(start)
        if dt.utcoffset() is None or dt.utcoffset() % timedelta(minutes=1) or dt.second or dt.microsecond:
            raise ValueError
        dt = dt.astimezone(timezone.utc)
        result = [(dt + timedelta(minutes=i * minutes)).isoformat(timespec="minutes") for i in range(len(asset_ids))]
    except (ValueError, OverflowError):
        raise ValueError("Usá una fecha ISO 8601 con zona y precisión de minutos.") from None
    return [dict(asset_id=a,title=t,description=d,channel_id=destination,publish_at=w,private=False)
            for a,t,d,w in zip(asset_ids,titles,descriptions,result)]


def preview(tenant, platform, queue, job_ids):
    _ident(tenant, "tenant")
    if platform not in DESTINATIONS or not isinstance(job_ids, list) or not 1 <= len(job_ids) <= BATCH_MAX:
        raise ValueError("Se requiere una lista de 1 a 30 IDs.")
    if any(not isinstance(k, str) for k in job_ids) or len(set(job_ids)) != len(job_ids):
        raise ValueError("Los IDs tienen que ser distintos.")
    keys = ("id", "asset_id", "title", "description", "channel_id", "publish_at", "private")
    rows = []
    current = datetime.now(timezone.utc)
    for job_id in job_ids:
        job = queue.get(tenant, job_id)
        if job["state"] != "draft":
            raise QueueConflict("Solo se pueden aprobar borradores.")
        if job["publish_at"]:
            lead = timedelta(minutes=5) if platform == "youtube" else timedelta(0)
            if datetime.fromisoformat(job["publish_at"]) <= current + lead:
                raise QueueConflict("Un horario ya venció o no deja tiempo para subir el video.")
        row = {k:job[k] for k in keys}
        if platform in NETWORKS and job["publish_at"]:
            local = datetime.fromisoformat(job["publish_at"]).astimezone(timezone(timedelta(hours=-3)))
            row["publish_at_utc_minus_3"] = local.isoformat()
        rows.append(row)
    digest = sha256(json.dumps([tenant,platform,rows], ensure_ascii=False,
                              sort_keys=True,separators=(",",":")).encode()).hexdigest()
    result = {"platform":platform,"review_id":digest,"jobs":rows}
    if platform in ("instagram", "facebook"):
        result["action"] = "La PC debe estar despierta, con conexión y el trabajador activo. Ventana de 15 minutos."
    elif platform == "youtube":
        result["action"] = "YouTube recibe el video privado. Solo los que tienen horario se programan."
    if platform == "tiktok_inbox":
        result["action"] = "Solo entrega al editor. El texto es local. Abrí la notificación para completar la publicación."
    return result


def approve(tenant, platform, queue, job_ids, review_id):
    if not isinstance(review_id, str) or re.fullmatch("[0-9a-f]{64}", review_id) is None:
        raise ValueError("Primero obtené el identificador de la vista previa.")
    reviewed = preview(tenant, platform, queue, job_ids)
    if not compare_digest(reviewed["review_id"], review_id):
        raise QueueConflict("La vista previa cambió o corresponde a otro lote.")
    return queue.approve(tenant, job_ids)


def preview_campaign(tenant, queues_by_name, jobs):
    if not isinstance(jobs, dict) or not jobs or not jobs.keys() <= set(NETWORKS):
        raise ValueError("Elegí al menos una red compatible.")
    plans = {p: preview(tenant, p, queues_by_name[p], jobs[p]) for p in NETWORKS if p in jobs}
    revisions = [(p, plan["review_id"]) for p, plan in plans.items()]
    return {"review_id": sha256(json.dumps(revisions).encode()).hexdigest(), "plans": plans}


def approve_campaign(tenant, queues_by_name, jobs, review_id):
    """Lock participating databases in fixed order before recomputing the exact plan."""
    if not isinstance(review_id, str) or not re.fullmatch("[a-f0-9]{64}", review_id):
        raise ValueError("Revisá la campaña primero.")
    if not isinstance(jobs, dict) or not jobs or not jobs.keys() <= set(NETWORKS):
        raise ValueError("Redes inválidas.")
    names = [p for p in NETWORKS if p in jobs]
    with queues_by_name[names[0]]._connect() as conn:
        aliases = {names[0]: "main"}
        for i, name in enumerate(names[1:], 1):
            aliases[name] = f"network{i}"
            conn.execute(f"ATTACH DATABASE ? AS network{i}", (queues_by_name[name].db_path,))
        conn.execute("BEGIN IMMEDIATE")
        try:
            plan = preview_campaign(tenant, queues_by_name, jobs)
            if not compare_digest(plan["review_id"], review_id):
                raise QueueConflict("La campaña cambió. Volvé a revisar todos los destinos.")
            now = datetime.now(timezone.utc)
            stamp = now.isoformat(timespec="microseconds")
            for name in names:
                cutoff = (now + timedelta(minutes=5 if name == "youtube" else 0)).isoformat(timespec="microseconds")
                changed = conn.executemany(
                    f"""UPDATE {aliases[name]}.publisher_jobs SET state='approved', updated_at=?, approved_at=?
                        WHERE tenant=? AND id=? AND state='draft' AND (publish_at IS NULL OR publish_at>?)""",
                    [(stamp, stamp, tenant, key, cutoff) for key in jobs[name]])
                if changed.rowcount != len(jobs[name]):
                    raise QueueConflict("Revisá los horarios y estados.")
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    return {"approved": jobs, "review_id": review_id}


def readiness(root, tenant):
    from .oauth import credential_path
    configs = {
        "youtube": bool((credential_path(root, tenant).is_file() and not credential_path(root, tenant).is_symlink()) or
                        all(os.environ.get(k) for k in ("GOOGLE_CLIENT_ID","GOOGLE_CLIENT_SECRET","YOUTUBE_REFRESH_TOKEN","YOUTUBE_CHANNEL_ID"))),
        "instagram": all(os.environ.get(k) for k in ("PUBLISHER_IG_ACCESS_TOKEN","PUBLISHER_IG_ACCOUNT_ID","PUBLISHER_IG_S3_BUCKET")),
        "facebook": all(os.environ.get(k) for k in ("PUBLISHER_FB_PAGE_TOKEN","PUBLISHER_FB_PAGE_ID")),
    }
    return {p: dict(limits(p), configuration_present=configs[p], live_verified=False) for p in NETWORKS} | {
        "tiktok": limits("tiktok"),
        "tiktok_inbox": {"mode": "upload_only", "approval_required": True, "live_verified": False,
                         "configuration_present": all(os.getenv(k) for k in ("PUBLISHER_TT_TOKEN","PUBLISHER_TT_OPEN_ID"))}}


def numbered_manifest(root, tenant, asset_ids=None):
    """Read/write the last locally staged numbered batch, never return disk paths."""
    if not isinstance(tenant, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", tenant):
        raise ValueError("Perfil inválido.")
    folder = Path(root) / "manifests" / tenant
    path = folder / "numbered.json"
    if asset_ids is not None:
        if not isinstance(asset_ids, list) or not 1 <= len(asset_ids) <= BATCH_MAX:
            raise ValueError("Lote inválido.")
        for key in asset_ids:
            asset_path(root, tenant, key)
        if len(set(asset_ids)) != len(asset_ids):
            raise ValueError("El lote contiene duplicados.")
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as f:
            tmp = Path(f.name)
            json.dump(asset_ids, f)
        try:
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    if not path.is_file():
        return []
    if path.is_symlink() or path.stat().st_size > 4096:
        raise ValueError("Registro local inválido.")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not 1 <= len(data) <= BATCH_MAX:
        raise ValueError("Registro local inválido.")
    for key in data:
        asset_path(root, tenant, key)
    return [{"number": i, "asset_id": key} for i, key in enumerate(data, 1)]
