"""Persistent, tenant-scoped publication queue. Never auto-retry a claimed upload."""

from __future__ import annotations
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import re
import sqlite3
from uuid import uuid4
from typing import Iterator


class QueueConflict(ValueError):
    """The request conflicts with an existing job or state."""


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _now() -> str:
    return _iso(datetime.now(timezone.utc))


def _timestamp(raw: str | None) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str) or len(raw) > 64 or "T" not in raw:
        raise ValueError("publish_at must be an ISO datetime with a timezone")
    try:
        value = datetime.fromisoformat(raw)
        if value.utcoffset() is None:
            raise ValueError
        return _iso(value)
    except (ValueError, OverflowError) as ex:
        raise ValueError("publish_at must be an ISO datetime with a timezone") from ex


def _ident(value: str, name: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise ValueError(f"invalid {name}")
    return value


def _metadata(title: str, description: str) -> tuple[str, str]:
    if not isinstance(title, str) or not isinstance(description, str):
        raise ValueError("title and description must be text")
    title = title.strip()
    if not (1 <= len(title) <= 100) or any(ord(c) < 32 or c in "<>" for c in title):
        raise ValueError("title must contain 1–100 characters, in one line and without < or >")
    if len(description) > 5000:
        raise ValueError("description exceeds 5000 UTF-8 bytes")
    try:
        if len(description.encode("utf-8")) > 5000:
            raise ValueError("description exceeds 5000 UTF-8 bytes")
        title.encode("utf-8")
    except UnicodeEncodeError as ex:
        raise ValueError("title and description must be valid UTF-8 text") from ex
    if any((ord(c) < 32 and c not in "\n\r\t") or c in "<>" for c in description):
        raise ValueError("description contains unsupported characters")
    return title, description


_SCHEMA = """
CREATE TABLE IF NOT EXISTS publisher_jobs (
    id TEXT PRIMARY KEY,
    tenant TEXT NOT NULL,
    asset_id TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    publish_at TEXT,
    private INTEGER NOT NULL CHECK(private IN (0,1)),
    state TEXT NOT NULL CHECK(state IN
        ('draft','approved','uploading','uploaded_private','scheduled','needs_review','cancelled')),
    remote_id TEXT,
    detail TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    approved_at TEXT,
    UNIQUE(tenant, channel_id, asset_id),
    CHECK((private = 1 AND publish_at IS NULL) OR (private = 0 AND publish_at IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS publisher_jobs_by_tenant
    ON publisher_jobs(tenant, state, approved_at, created_at, id);
CREATE TABLE IF NOT EXISTS publication_checks (
    job_id TEXT PRIMARY KEY,
    remote_id TEXT NOT NULL,
    verified_at TEXT NOT NULL,
    remote_state TEXT NOT NULL,
    verified_url TEXT
);
"""


class Queue:
    """SQLite queue with explicit transitions and one transaction per operation."""

    schema = _SCHEMA
    success_states = ("uploaded_private", "scheduled")

    def validate_remote(self, value):
        _ident(value, "remote_id")

    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        if self.db_path in {"", ":memory:"}:
            raise ValueError("queue requires a durable database path")
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(self.schema)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    @staticmethod
    def _job(row: sqlite3.Row) -> dict:
        job = dict(row)
        job["private"] = bool(job["private"])
        return job

    def _get(self, conn: sqlite3.Connection, tenant: str, job_id: str) -> dict:
        _ident(tenant, "tenant")
        _ident(job_id, "job_id")
        row = conn.execute(
            "SELECT * FROM publisher_jobs WHERE tenant=? AND id=?", (tenant, job_id)
        ).fetchone()
        if row is None:
            raise KeyError("job not found")
        return self._job(row)

    def create(
        self,
        tenant: str,
        *,
        asset_id: str,
        title: str,
        description: str,
        channel_id: str,
        publish_at: str | None = None,
        private: bool = True,
    ) -> dict:
        return self.create_many(tenant, [dict(asset_id=asset_id, title=title,
            description=description, channel_id=channel_id, publish_at=publish_at, private=private)])[0]

    def _validate_destination(self, channel_id, private, publish_at):
        return None

    def create_many(self, tenant: str, entries: list[dict]) -> list[dict]:
        """Validate and insert the entire batch in one queue transaction."""
        tenant = _ident(tenant, "tenant")
        if not isinstance(entries, list) or not 1 <= len(entries) <= 100:
            raise ValueError("expected 1 to 100 drafts")
        validated = []
        for entry in entries:
            known = {"asset_id", "title", "description", "channel_id", "publish_at", "private"}
            if not isinstance(entry, dict) or set(entry) != known:
                raise ValueError("invalid draft fields")
            asset_id = _ident(entry["asset_id"], "asset_id")
            channel_id = _ident(entry["channel_id"], "channel_id")
            title, description = _metadata(entry["title"], entry["description"])
            when = _timestamp(entry["publish_at"])
            private = entry["private"]
            if type(private) is not bool or private != (when is None):
                raise ValueError("private uploads have no schedule; public uploads require a schedule")
            self._validate_destination(channel_id, private, when)
            validated.append((asset_id, title, description, channel_id, when, private))
        with self._write() as conn:
            now = _now()
            if any(e[4] is not None and e[4] <= now for e in validated):
                raise ValueError("publish_at must be in the future")
            ids = [uuid4().hex for _ in validated]
            try:
                conn.executemany(
                    """INSERT INTO publisher_jobs
                    (id, tenant, asset_id, title, description, channel_id, publish_at, private, state,
                    created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)""",
                    [(job_id, tenant, *item, now, now) for job_id, item in zip(ids, validated)],
                )
            except sqlite3.IntegrityError as ex:
                if ex.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_UNIQUE:
                    raise
                raise QueueConflict("asset already has a job for this channel") from None
            return [self._get(conn, tenant, job_id) for job_id in ids]

    def list(self, tenant: str) -> list[dict]:
        _ident(tenant, "tenant")
        with self._connect() as conn:
            return [
                self._job(row)
                for row in conn.execute(
                    "SELECT * FROM publisher_jobs WHERE tenant=? ORDER BY created_at DESC, id DESC",
                    (tenant,),
                )
            ]

    def get(self, tenant: str, job_id: str) -> dict:
        with self._connect() as conn:
            return self._get(conn, tenant, job_id)

    def results(self, tenant, job_ids):
        if not isinstance(job_ids, list) or not 1 <= len(job_ids) <= 30:
            raise ValueError("Se requieren entre 1 y 30 IDs.")
        rows = []
        with self._connect() as conn:
            conn.execute("BEGIN")
            for key in job_ids:
                job = self._get(conn, tenant, key)
                result = {k: job[k] for k in ("id", "title", "channel_id", "publish_at", "state", "remote_id")}
                check = conn.execute("""SELECT verified_at, remote_state, verified_url
                    FROM publication_checks WHERE job_id=? AND remote_id=?""", (key, job["remote_id"])).fetchone()
                if check:
                    result.update(dict(check))
                rows.append(result)
        return rows

    def record_check(self, tenant, key, remote_id, started, state, url):
        with self._write() as conn:
            if not remote_id or self._get(conn, tenant, key)["remote_id"] != remote_id:
                raise QueueConflict("El identificador remoto cambió.")
            conn.execute("""INSERT INTO publication_checks
                (job_id,remote_id,verified_at,remote_state,verified_url) VALUES (?,?,?,?,?)
                ON CONFLICT(job_id) DO UPDATE SET remote_id=excluded.remote_id,
                verified_at=excluded.verified_at, remote_state=excluded.remote_state,
                verified_url=excluded.verified_url WHERE excluded.verified_at >= publication_checks.verified_at""",
                (key, remote_id, started, state, url))

    def approve(self, tenant: str, job_ids: list[str]) -> list[dict]:
        _ident(tenant, "tenant")
        if (
            not isinstance(job_ids, list)
            or not 1 <= len(job_ids) <= 100
            or any(not isinstance(j, str) for j in job_ids)
            or len(set(job_ids)) != len(job_ids)
        ):
            raise ValueError("expected 1 to 100 distinct job ids")
        with self._write() as conn:
            now = _now()
            for job_id in job_ids:
                job = self._get(conn, tenant, job_id)
                if job["state"] != "draft":
                    raise QueueConflict("only draft jobs may be approved")
                if job["publish_at"] is not None and job["publish_at"] <= now:
                    raise QueueConflict("cannot approve an expired schedule")
            conn.executemany(
                """UPDATE publisher_jobs SET state='approved', updated_at=?, approved_at=?
                WHERE tenant=? AND id=?""",
                [(now, now, tenant, job_id) for job_id in job_ids],
            )
            return [self._get(conn, tenant, job_id) for job_id in job_ids]

    def cancel(self, tenant: str, job_id: str) -> dict:
        with self._write() as conn:
            if self._get(conn, tenant, job_id)["state"] not in {"draft", "approved"}:
                raise QueueConflict("only draft or approved jobs can be cancelled")
            conn.execute(
                "UPDATE publisher_jobs SET state='cancelled', updated_at=? WHERE tenant=? AND id=?",
                (_now(), tenant, job_id),
            )
            return self._get(conn, tenant, job_id)

    def restrict_to(self, tenant, ids, destination=None):
        if not ids or len(set(ids)) != len(ids):
            raise ValueError("Seleccioná trabajos distintos.")
        rows = self.results(tenant, ids)
        if any(row["state"] != "approved" or (destination and row["channel_id"] != destination)
               for row in rows):
            raise QueueConflict("Revisá la aprobación y la cuenta de cada trabajo.")
        self._selection = (tenant, tuple(ids))

    def _scope(self, tenant):
        if not hasattr(self, "_selection"):
            return "", ()
        owner, ids = self._selection
        if tenant != owner:
            raise QueueConflict("El perfil cambió.")
        return " AND id IN (" + ",".join("?" for _ in ids) + ")", ids

    def claim(self, tenant: str) -> dict | None:
        _ident(tenant, "tenant")
        scope, ids = self._scope(tenant)
        with self._write() as conn:
            now = _now()
            conn.execute(
                """UPDATE publisher_jobs SET state='needs_review', detail=?, updated_at=?
                WHERE tenant=? AND state='approved' AND publish_at IS NOT NULL AND publish_at<=?""" + scope,
                ("Scheduled time elapsed before upload; no video was sent.", now, tenant, now, *ids),
            )
            row = conn.execute(
                f"""SELECT id FROM publisher_jobs WHERE tenant=? AND state='approved' {scope}
                ORDER BY publish_at IS NULL, publish_at, approved_at, created_at, id LIMIT 1""",
                (tenant, *ids),
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                """UPDATE publisher_jobs SET state='uploading', updated_at=?
                WHERE tenant=? AND id=?""",
                (now, tenant, row["id"]),
            )
            return self._get(conn, tenant, row["id"])

    def checkpoint(self, tenant, job_id, *, remote_id=None, container_id=None):
        """Keep recovery evidence without releasing the claim or confirming success."""
        if (remote_id is None) == (container_id is None):
            raise ValueError("Expected one provider identifier")
        if container_id is not None:
            if not isinstance(container_id, str) or not re.fullmatch("[0-9]{1,32}", container_id):
                raise ValueError("Invalid container ID")
            detail = "Contenedor: " + container_id
        else:
            self.validate_remote(remote_id)
            detail = None
        with self._write() as conn:
            job = self._get(conn, tenant, job_id)
            if job["state"] != "uploading" or job["remote_id"] is not None:
                raise QueueConflict("Expected a claimed upload without a remote ID")
            conn.execute("""UPDATE publisher_jobs SET remote_id=?, detail=COALESCE(?,detail),
                            updated_at=? WHERE tenant=? AND id=?""",
                         (remote_id, detail, _now(), tenant, job_id))

    def finish(
        self,
        tenant: str,
        job_id: str,
        state: str,
        *,
        remote_id: str | None = None,
        detail: str | None = None,
    ) -> dict:
        if state != "needs_review" and state not in self.success_states:
            raise ValueError("invalid target state")
        if remote_id is not None:
            self.validate_remote(remote_id)
        if state != "needs_review" and remote_id is None:
            raise ValueError("successful uploads require a remote id")
        if detail is not None and (not isinstance(detail, str) or len(detail) > 1024):
            raise ValueError("detail must be text of at most 1024 characters")
        with self._write() as conn:
            job = self._get(conn, tenant, job_id)
            if job["state"] != "uploading":
                raise QueueConflict("only an uploading job can be finished")
            if job["remote_id"] and remote_id not in (None, job["remote_id"]):
                raise QueueConflict("Remote ID changed")
            remote_id = remote_id or job["remote_id"]
            if state == "needs_review" and detail is None:
                detail = job["detail"]
            if state in ("uploaded_private", "scheduled") and (state == "uploaded_private") != job["private"]:
                raise QueueConflict("target state does not match approved privacy")
            conn.execute(
                """UPDATE publisher_jobs SET state=?, updated_at=?, remote_id=?, detail=?
                WHERE tenant=? AND id=?""",
                (state, _now(), remote_id, detail, tenant, job_id),
            )
            return self._get(conn, tenant, job_id)
