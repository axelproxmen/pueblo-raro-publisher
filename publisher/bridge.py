"""Single stdio command for a private, draft-first Secure MCP Tunnel."""
from pathlib import Path
import argparse
from threading import Thread
import os
import secrets

from .api import make_server
from .assets import TENANT, default_data
from .mcp_server import PublisherApi, build_server
from .service import make_queue


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-approval", action="store_true")
    args = parser.parse_args()
    root = Path(default_data()).expanduser()
    tenant = os.environ.get("PUBLISHER_TENANT", "demo")
    if not root.is_absolute() or not TENANT.fullmatch(tenant):
        raise SystemExit("Usá una ruta de datos absoluta y un perfil válido.")
    root = root.resolve()
    token = secrets.token_urlsafe(36)
    approvals = {tenant: secrets.token_urlsafe(36)} if args.allow_approval else {}
    with make_server(make_queue(root), root, {tenant: token}, port=0, publisher_tokens=approvals) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = PublisherApi(f"http://127.0.0.1:{server.server_port}", approvals.get(tenant, token))
            build_server(client, enable_batch=True, enable_approval=args.allow_approval).run(transport="stdio")
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
