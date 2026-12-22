"""Immutable MP4 staging for the operator's renderer, partitioned by tenant."""
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

TENANT = re.compile(r'[a-z0-9][a-z0-9_-]{0,39}\Z')
ASSET = re.compile(r'[a-f0-9]{64}\Z')
MAX_BYTES = 250 * 1024 * 1024


def default_data():
    configured = os.getenv("PUBLISHER_DATA")
    if configured:
        return configured
    base = os.getenv("LOCALAPPDATA") if os.name == "nt" else os.getenv("XDG_DATA_HOME")
    return str((Path(base) if base else Path.home() / ".local" / "share") / "PuebloRaroPublisher")


def asset_path(root, tenant, asset_id):
    if not isinstance(tenant, str) or not TENANT.fullmatch(tenant):
        raise ValueError("Perfil inválido.")
    if not isinstance(asset_id, str) or not ASSET.fullmatch(asset_id):
        raise ValueError("ID de archivo inválido.")
    p = Path(root) / 'media' / tenant / (asset_id + '.mp4')
    if not p.is_file() or p.is_symlink():
        raise FileNotFoundError("El MP4 no está disponible para este perfil.")
    return p


def file_id(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def validate_mp4(p):
    try:
        proc = subprocess.run(['ffprobe', '-v', 'error', '-show_entries',
                               'format=format_name,duration:stream=codec_type,codec_name,width,height',
                               '-of', 'json', str(p)], capture_output=True, check=True, timeout=25)
        data = json.loads(proc.stdout)
        fmt = data['format']
        video = next(s for s in data['streams'] if s['codec_type'] == 'video')
        audio = next(s for s in data['streams'] if s['codec_type'] == 'audio')
        w, h = video['width'], video['height']
        ok = (0 < float(fmt['duration']) <= 180 and 'mp4' in fmt['format_name'].split(',')
              and w <= h and h > 0 and w > 0 and video['codec_name'] == 'h264'
              and audio['codec_name'] == 'aac')
    except FileNotFoundError:
        raise ValueError("Instalá FFmpeg con ffprobe para validar el MP4.") from None
    except (subprocess.SubprocessError, ValueError, KeyError, TypeError, StopIteration):
        ok = False
    if not ok:
        raise ValueError("Usá MP4 vertical o cuadrado, H.264/AAC, de hasta 3 minutos.")


def stage(root, tenant, source):
    if not TENANT.fullmatch(tenant):
        raise ValueError("Perfil inválido.")
    src = Path(source).expanduser().resolve(strict=True)
    if src.suffix.lower() != '.mp4' or not src.is_file():
        raise ValueError("Seleccioná un archivo .mp4.")
    directory = Path(root).resolve() / 'media' / tenant
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=directory, suffix='.mp4', delete=False) as out:
        tmp = Path(out.name)
        digest = hashlib.sha256()
        size = 0
        try:
            with src.open('rb') as stream:
                while block := stream.read(1024 * 1024):
                    size += len(block)
                    if size > MAX_BYTES:
                        raise ValueError("El límite local para el MP4 es 250 MiB.")
                    out.write(block)
                    digest.update(block)
            out.flush()
        except BaseException:
            out.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        validate_mp4(tmp)
        sha = digest.hexdigest()
        os.replace(tmp, directory / (sha + '.mp4'))
        return sha
    finally:
        tmp.unlink(missing_ok=True)
