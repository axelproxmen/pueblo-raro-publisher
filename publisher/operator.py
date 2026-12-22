"""Single-owner worker and media staging; no account writes except explicit work --live."""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
from threading import Event, Lock
from . import control, tiktok
from .assets import default_data, TENANT, stage
from .facebook import FacebookPublisher
from .facebook_cli import run_one as run_facebook
from .instagram import InstagramPublisher
from .instagram_cli import run_one as run_instagram
from .service import provider_from_env, run_one as run_youtube
from .youtube import CHANNEL
from .verification import verify


def detect(root, tenant, network):
    """Verify the configured identity on its real API, without publishing."""
    if network == "youtube":
        provider = provider_from_env(root, tenant)
        if not isinstance(provider.channel, str) or not CHANNEL.fullmatch(provider.channel):
            raise ValueError("Falta configurar el ID de canal autorizado de YouTube.")
        if provider.api.channel_id() != provider.channel:
            raise ValueError("YouTube: la credencial no coincide con el canal autorizado.")
        return provider.channel, provider, run_youtube, None
    if network == "instagram":
        wanted = os.environ.get("PUBLISHER_IG_ACCOUNT_ID", "")
        token = os.environ.get("PUBLISHER_IG_ACCESS_TOKEN")
        if not token or not wanted.isascii() or not wanted.isdecimal():
            raise ValueError("Instagram: faltan credenciales o el ID de cuenta.")
        provider = InstagramPublisher(token, version=os.getenv("PUBLISHER_IG_API_VERSION", "v27.0"))
        if str(provider.account()["id"]) != wanted:
            raise ValueError("Instagram: la credencial no coincide con la cuenta autorizada.")
        return wanted, provider, run_instagram, "instagram"
    if network == "facebook":
        wanted = os.environ.get("PUBLISHER_FB_PAGE_ID", "")
        token = os.environ.get("PUBLISHER_FB_PAGE_TOKEN")
        if not token or not wanted.isascii() or not wanted.isdecimal():
            raise ValueError("Facebook: faltan credenciales o el ID de página.")
        provider = FacebookPublisher(token, version=os.getenv("PUBLISHER_FB_API_VERSION", "v27.0"))
        if str(provider.page()["id"]) != wanted:
            raise ValueError("Facebook: la credencial no coincide con la página autorizada.")
        return wanted, provider, run_facebook, None
    if network == "tiktok_inbox":
        provider = tiktok.TikTokInbox(os.getenv("PUBLISHER_TT_TOKEN"), os.getenv("PUBLISHER_TT_OPEN_ID", ""))
        return provider.verify(), provider, tiktok.run_one, None
    raise ValueError("Destino inválido.")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data",default=default_data())
    p.add_argument("--tenant",default=os.getenv("PUBLISHER_TENANT","demo"))
    sub=p.add_subparsers(dest="action",required=True)
    upload=sub.add_parser("stage-folder")
    upload.add_argument("folder",type=Path)
    upload.add_argument("--count",type=int,required=True)
    check=sub.add_parser("check")
    check.add_argument("--verify",choices=control.DESTINATIONS,nargs="+")
    inspect = sub.add_parser("verify-jobs", help="Consulta IDs remotos sin reenviar videos.")
    inspect.add_argument("platform", choices=control.NETWORKS)
    inspect.add_argument("ids", nargs="+")
    for action in ("preview", "approve"):
        review = sub.add_parser(action)
        review.add_argument("platform", choices=control.DESTINATIONS)
        review.add_argument("ids", nargs="+")
        if action == "approve":
            review.add_argument("--review-id", required=True)
    work=sub.add_parser("work")
    work.add_argument("--platforms",choices=control.DESTINATIONS,nargs="+",required=True)
    work.add_argument("--live",action="store_true")
    work.add_argument("--watch",action="store_true")
    work.add_argument("--ids", nargs="+", help="Solo estos trabajos aprobados de una red.")
    a=p.parse_args()
    if not TENANT.fullmatch(a.tenant):
        p.error("Perfil inválido.")
    root=Path(a.data).expanduser().resolve()
    tenant=a.tenant
    lock=Lock()
    def emit(obj):
        with lock:
            print(json.dumps(obj,ensure_ascii=False),flush=True)
    if a.action=="stage-folder":
        try:
            if not 1 <= a.count <= control.BATCH_MAX:
                raise ValueError
            folder=a.folder.expanduser().resolve(strict=True)
            files=[folder/f"{n}.mp4" for n in range(1,a.count+1)]
            if not folder.is_dir() or any(not f.is_file() or f.is_symlink() for f in files):
                raise ValueError
            ids=[stage(root,tenant,f) for f in files]
            manifest=control.numbered_manifest(root,tenant,ids)
        except (OSError,ValueError):
            print("Verificá que la carpeta tenga todos los MP4 numerados, válidos y distintos.", file=sys.stderr)
            return 1
        emit({"staged":manifest,"uploaded":False})
        return 0
    if a.action=="check":
        statuses=control.readiness(root,tenant)
        for network in dict.fromkeys(a.verify or ()):
            try:
                destination,*_=detect(root,tenant,network)
                statuses[network].update(identity_verified=True,destination_id=destination)
            except Exception:
                statuses[network].update(identity_verified=False,detail="La plataforma no confirmó la identidad configurada.")
        emit(statuses)
        return int(any(statuses[n].get("identity_verified") is False for n in a.verify or ()))
    if a.action == "verify-jobs":
        try:
            queue = control.QUEUE_FACTORIES[a.platform](root)
            results = verify(queue, tenant, a.platform, a.ids, lambda: detect(root, tenant, a.platform))
        except Exception:
            print("No se pudo verificar. Revisá los IDs, el perfil y la conexión de la cuenta.", file=sys.stderr)
            return 1
        emit(results)
        return int(any(row.get("remote_state") not in ("scheduled", "private", "published", "reel_confirmed")
                       for row in results))
    if a.action in ("preview", "approve"):
        queue = control.QUEUE_FACTORIES[a.platform](root)
        try:
            if a.action == "preview":
                emit(control.preview(tenant, a.platform, queue, a.ids))
            else:
                emit(control.approve(tenant, a.platform, queue, a.ids, a.review_id))
            return 0
        except (ValueError, KeyError):
            p.error("Revisá los IDs, el horario y la vista previa.")
    names=list(dict.fromkeys(a.platforms))
    if a.ids:
        if len(names) != 1 or names[0] not in control.NETWORKS:
            p.error("Elegí solo YouTube, Facebook o Instagram para limitar el lote.")
        try:
            selected = control.QUEUE_FACTORIES[names[0]](root)
            selected.restrict_to(tenant, a.ids)
        except (KeyError, ValueError):
            p.error("Revisá los IDs y sus aprobaciones.")
        if not a.live:
            emit({names[0]: {"live": False, "approved": selected.results(tenant, a.ids)}})
            return 0
    if not a.live:
        emit({p:{"live":False,"approved":[j for j in control.QUEUE_FACTORIES[p](root).list(tenant) if j["state"]=="approved"]} for p in names})
        return 0
    halt = Event()

    def worker(network):
        try:
            queue = control.QUEUE_FACTORIES[network](root)
            destination, provider, run, store = detect(root, tenant, network)
            if a.ids:
                queue.restrict_to(tenant, a.ids, destination)
            kwargs = {}
            if store:
                import boto3  # Check the dependency before claiming a job.
                from .ig_storage import stage_for_meta, _bucket_name
                _bucket_name()
                kwargs["stager"] = stage_for_meta
        except Exception:
            emit({"platform": network, "state": "configuration_error",
                  "detail": "Revisá identidad, credenciales y almacenamiento. Esta red no inició."})
            return 1
        try:
            while not halt.is_set():
                job=run(queue,root,tenant,provider,**kwargs)
                if job is not None:
                    emit({"platform":network,"job":job})
                if a.ids and a.watch:
                    rows = queue.results(tenant, a.ids)
                    if not any(row["state"] == "approved" for row in rows):
                        return int(any(row["state"] not in ("scheduled", "uploaded_private", "published")
                                       for row in rows))
                if not a.watch:
                    if job is None:
                        emit({"platform":network,"state":"idle"})
                    return int(bool(job and job["state"]=="needs_review"))
                if job is None:
                    halt.wait(12)
            return 0
        except Exception:
            emit({"platform":network,"state":"worker_error","detail":"Revisá la cola y la cuenta; no se reintentó el envío."})
            return 1
    with ThreadPoolExecutor(max_workers=len(names)) as pool:
        futures=[pool.submit(worker,n) for n in names]
        try:
            results=[f.result() for f in futures]
        except KeyboardInterrupt:
            halt.set()
            return 130
    return int(any(results))


if __name__=="__main__":
    raise SystemExit(main())
