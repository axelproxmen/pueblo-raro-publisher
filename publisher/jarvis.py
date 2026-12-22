"""Session-scoped private tunnel. Only the desktop owns provider credentials."""
from concurrent.futures import Future, TimeoutError
from pathlib import Path
import os
from queue import Empty, Queue
from threading import Thread
import secrets
import subprocess
import sys

from . import connect, control
from .api import make_server
from .queue import QueueConflict


class Session:
    def __init__(self, panel, allowed):
        self.panel = panel
        self.allowed = frozenset(allowed)
        if not self.allowed <= set(control.NETWORKS):
            raise ValueError("Red inválida.")
        self.requests = Queue(maxsize=12)
        self.closed = False
        self.process = None
        self.server = None
        self.dialog_pending = False

    def start(self, key):
        binary, tunnel = connect.client_config()
        env = connect.client_env(key)
        tenant = self.panel.tenant
        draft = secrets.token_urlsafe(36)
        approvals = {tenant: secrets.token_urlsafe(36)} if self.allowed else {}
        self.server = make_server(self.panel.queues["youtube"], self.panel.root,
                                  {tenant: draft}, 0, approvals, desktop=self)
        env.update(PUBLISHER_API_URL=f"http://127.0.0.1:{self.server.server_port}",
                   PUBLISHER_API_TOKEN=approvals.get(tenant, draft),
                   PUBLISHER_DESKTOP="1", PUBLISHER_ALLOW_REMOTE_APPROVAL="1" if self.allowed else "0")
        command = subprocess.list2cmdline([Path(sys.executable).as_posix(), "-m", "publisher.mcp_server"])
        Thread(target=self.server.serve_forever, daemon=True).start()
        try:
            self.process = subprocess.Popen(
                [str(binary), "run", "--control-plane.tunnel-id", tunnel,
                 "--mcp.command", command, "--health.listen-addr", "127.0.0.1:0"],
                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except BaseException:
            self.stop()
            raise
        self.panel.window.after(100, self.poll)

    def stop(self):
        self.closed = True
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        if self.process and self.process.poll() is None:
            self.process.terminate()
        while not self.requests.empty():
            self.requests.get_nowait()[0].cancel()

    def invoke(self, tenant, action, data):
        """HTTP threads cannot touch Tk or execute a timed-out, queued request."""
        if self.closed or tenant != self.panel.tenant or not isinstance(data, dict):
            raise ValueError
        from queue import Full
        from concurrent.futures import CancelledError
        future = Future()
        try:
            self.requests.put_nowait((future, action, data))
            return future.result(timeout=6)
        except (TimeoutError, Full, CancelledError):
            future.cancel()
            raise QueueConflict("Panel ocupado. Consultá la cola.") from None

    def poll(self):
        if self.closed:
            return
        if self.process.poll() is not None:
            self.panel.stop_jarvis()
            self.panel.note("El cliente se cerró. Revisá la clave de Tunnels y el acceso del espacio.")
            return
        try:
            future, action, data = self.requests.get_nowait()
            if future.set_running_or_notify_cancel():
                try:
                    future.set_result(self.handle(action, data))
                except (KeyError, ValueError) as error:
                    future.set_exception(error)
                except Exception:
                    future.set_exception(QueueConflict("Consultá el panel y la cola."))
        except Empty:
            pass
        self.panel.window.after(100, self.poll)

    def handle(self, action, data):
        panel = self.panel
        if self.closed:
            raise ValueError
        if action == "status" and not data:
            return {p: {"destination_id": panel.verified.get(p), "busy": p in panel.busy,
                        "storage_configured": bool(os.getenv("PUBLISHER_IG_S3_BUCKET")) if p == "instagram" else None,
                        "dispatch_enabled": p in self.allowed, "last_operation": panel.outcomes.get(p)}
                    for p in control.NETWORKS}
        if action == "setup" and set(data) == {"task"}:
            task = data["task"]
            if task not in (*control.NETWORKS, "folder"):
                raise ValueError
            if self.dialog_pending or task in panel.busy:
                raise QueueConflict("Ya hay una solicitud local.")
            self.dialog_pending = True
            def prompt():
                try:
                    if not self.closed:
                        panel.request_setup(task)
                finally:
                    self.dialog_pending = False
            panel.window.after(150, prompt)
            return {"state": "requested", "next": "Completá el paso en la ventana local de Pueblo Raro."}
        if action not in ("publish", "refresh") or set(data) != ({"jobs", "review_id"} if action == "publish" else {"jobs"}):
            raise ValueError
        jobs = data["jobs"]
        if not isinstance(jobs, dict) or not jobs or not jobs.keys() <= self.allowed:
            raise ValueError
        if action == "refresh":
            for p, keys in jobs.items():
                rows = panel.queues[p].results(panel.tenant, keys)
                if p in panel.busy or any(row["channel_id"] != panel.verified.get(p) for row in rows):
                    raise QueueConflict("Destino sin verificar u ocupado.")
            panel.lookup(jobs)
            return {"state": "requested", "next": "Consultá jarvis_status y luego campaign_status."}
        if "instagram" in jobs:
            from .ig_storage import _bucket_name, InstagramStorageError
            try:
                _bucket_name()
            except InstagramStorageError:
                raise ValueError("Falta configurar almacenamiento privado.") from None
        plan = control.preview_campaign(panel.tenant, panel.queues, jobs)
        for name, section in plan["plans"].items():
            if name in panel.busy or any(row["channel_id"] != panel.verified.get(name) for row in section["jobs"]):
                raise QueueConflict("Destino sin verificar u ocupado.")
        result = control.approve_campaign(panel.tenant, panel.queues, **data)
        panel.launch_jobs(jobs)
        result["dispatch"] = {p: panel.outcomes.get(p, "not_started") for p in jobs}
        return result
