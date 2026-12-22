"""Build an offline handoff for an operator using the official TikTok Studio."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Iterable

from .assets import MAX_BYTES, asset_path, file_id, validate_mp4

STUDIO_URL = "https://www.tiktok.com/tiktokstudio"
SCHEMA_VERSION = 1
# Local planner limits, not claims about the TikTok Studio account.
MAX_ITEMS = 100
MAX_CAPTION = 2200


@dataclass(frozen=True)
class ApprovedTikTokAsset:
    """A trusted caller's approval for local handoff only, not for posting."""

    job_id: str
    asset_id: str
    caption: str
    publish_at: str


def _time(value: str) -> datetime:
    if not isinstance(value, str) or len(value) > 64 or "T" not in value:
        raise ValueError("publish_at requiere fecha ISO 8601 con hora y zona.")
    try:
        result = datetime.fromisoformat(value)
        if result.utcoffset() is not None:
            return result
    except (ValueError, OverflowError):
        pass
    raise ValueError("publish_at requiere fecha ISO 8601 con hora y zona.")


def _caption(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_CAPTION:
        raise ValueError(f"El caption requiere 1–{MAX_CAPTION} caracteres.")
    if any(ord(c) < 32 and c not in "\n\r\t" for c in value):
        raise ValueError("El caption contiene caracteres de control.")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("El caption debe ser texto UTF-8 válido.") from None
    return value


def build_plan(root: str | Path, tenant: str,
               approved_assets: Iterable[ApprovedTikTokAsset]) -> dict:
    """Validate local staged assets and return a JSON-ready manual plan.

    The caller must authenticate the owner and supply its approved records.
    The result does not assert anything about TikTok eligibility or state.
    """
    items = []
    seen_jobs = set()
    seen_assets = set()
    root = Path(root).expanduser().resolve()
    for entry in approved_assets:
        if not isinstance(entry, ApprovedTikTokAsset):
            raise ValueError("Se requieren registros aprobados para entrega manual.")
        if len(items) >= MAX_ITEMS:
            raise ValueError(f"El plan admite hasta {MAX_ITEMS} videos.")
        if not isinstance(entry.job_id, str) or not re.fullmatch(
                r"[A-Za-z0-9_-]{1,128}", entry.job_id):
            raise ValueError("ID de trabajo inválido.")
        caption = _caption(entry.caption)
        when = _time(entry.publish_at)
        path = asset_path(root, tenant, entry.asset_id)
        if entry.job_id in seen_jobs or entry.asset_id in seen_assets:
            raise ValueError("El plan contiene trabajos o MP4 duplicados.")
        if path.resolve(strict=True) != path:
            raise ValueError("No se permiten enlaces en la ruta del MP4.")
        size = path.stat().st_size
        if not 0 < size <= MAX_BYTES:
            raise ValueError("El tamaño del MP4 supera los límites locales.")
        if file_id(path) != entry.asset_id:
            raise ValueError("El SHA-256 del MP4 no coincide con el archivo aprobado.")
        validate_mp4(path)
        try:
            utc = when.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            raise ValueError("publish_at queda fuera del rango de fechas.") from None
        seen_jobs.add(entry.job_id)
        seen_assets.add(entry.asset_id)
        items.append((utc, {
            "job_id": entry.job_id,
            "asset_id": entry.asset_id,
            "asset_path": str(path),
            "size_bytes": size,
            "caption": caption,
            "requested_at": when.isoformat(),
            "requested_at_utc": utc.isoformat(),
            "state": "manual_required",
        }))
    if not items:
        raise ValueError("El plan necesita al menos un MP4 aprobado.")
    items.sort(key=lambda item: (item[0], item[1]["job_id"]))
    return {
        "schema_version": SCHEMA_VERSION,
        "tenant": tenant,
        "state": "manual_required",
        "live": False,
        "studio_url": STUDIO_URL,
        "items": [row for _, row in items],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, help="Raíz local del almacén de MP4")
    parser.add_argument("--tenant", required=True, help="Perfil local del operador")
    parser.add_argument("manifest", type=Path, help="JSON local revisado por el operador")
    args = parser.parse_args(argv)
    try:
        if args.manifest.stat().st_size > 1024 * 1024:
            raise ValueError("El manifiesto local supera 1 MiB.")
        rows = json.loads(args.manifest.read_text(encoding="utf-8"))
        if not isinstance(rows, list) or not 0 < len(rows) <= MAX_ITEMS:
            raise ValueError(f"El manifiesto necesita una lista de 1–{MAX_ITEMS} videos.")
        plan = build_plan(
            args.root, args.tenant, [ApprovedTikTokAsset(**row) for row in rows]
        )
    except TypeError:
        parser.error("Cada registro requiere job_id, asset_id, caption y publish_at.")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(plan, indent=2, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
