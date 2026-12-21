"""Stage a validated video for Meta in a private AWS S3 bucket.

The caller must treat the returned temporary URL like a credential: send it to
Meta's media-container request only, and never persist it in a job or log.
"""
from base64 import b64encode
from hashlib import file_digest
from pathlib import Path
import os
import re
import stat

from .assets import ASSET, MAX_BYTES, TENANT

PREFIX = "pueblo-raro/instagram/"
TTL_SECONDS = 15 * 60
_BUCKET = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]\Z")
_PUBLIC_ACCESS_FLAGS = ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")


class InstagramStorageError(RuntimeError):
    """A sanitized storage failure. The original exception may contain secrets."""


def _client():
    try:
        import boto3
        from botocore.config import Config
    except ImportError:
        raise InstagramStorageError("Instalá el extra de Instagram para usar el almacenamiento S3.") from None
    # Real AWS endpoints only, not a proxy endpoint injected through AWS_ENDPOINT_URL.
    return boto3.client("s3", config=Config(
        signature_version="s3v4",
        ignore_configured_endpoint_urls=True,
        connect_timeout=10,
        read_timeout=90,
    ))


def _bucket_name():
    bucket = os.environ.get("PUBLISHER_IG_S3_BUCKET", "")
    if (not _BUCKET.fullmatch(bucket) or ".." in bucket
            or re.fullmatch(r"(?:\d+\.){3}\d+", bucket)):
        raise InstagramStorageError("Configurá PUBLISHER_IG_S3_BUCKET con el nombre de un bucket privado de AWS S3.")
    return bucket


def stage_for_meta(path, *, tenant, asset_id) -> str:
    """Upload one video to its scoped key and return a 15-minute GET URL."""
    if not isinstance(tenant, str) or not TENANT.fullmatch(tenant):
        raise ValueError("Perfil inválido.")
    if not isinstance(asset_id, str) or not ASSET.fullmatch(asset_id):
        raise ValueError("ID de archivo inválido.")
    bucket = _bucket_name()
    key = f"{PREFIX}{tenant}/{asset_id}.mp4"
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise InstagramStorageError("No se encontró un MP4 local válido.")

    try:
        with path.open("rb") as src:
            opened = os.fstat(src.fileno())
            if not stat.S_ISREG(opened.st_mode) or not 0 < opened.st_size <= MAX_BYTES:
                raise InstagramStorageError("El archivo excede el límite de almacenamiento o está vacío.")
            digest = file_digest(src, "sha256")
            if digest.hexdigest() != asset_id:
                raise InstagramStorageError("El MP4 cambió desde su aprobación.")
            src.seek(0)
            aws = _client()
            access = aws.get_public_access_block(Bucket=bucket).get("PublicAccessBlockConfiguration", {})
            if any(access.get(flag) is not True for flag in _PUBLIC_ACCESS_FLAGS):
                raise InstagramStorageError("Activá los cuatro bloqueos de acceso público en el bucket S3.")
            aws.put_object(
                Bucket=bucket, Key=key, Body=src, ContentType="video/mp4",
                ContentLength=opened.st_size, ChecksumSHA256=b64encode(digest.digest()).decode("ascii"),
                ServerSideEncryption="AES256", CacheControl="private, no-store",
            )
            return aws.generate_presigned_url(
                "get_object", Params={"Bucket": bucket, "Key": key},
                ExpiresIn=TTL_SECONDS, HttpMethod="GET",
            )
    except InstagramStorageError:
        raise
    except Exception:
        raise InstagramStorageError("No se pudo preparar el MP4 en S3. Revisá el bucket y los permisos de AWS.") from None
