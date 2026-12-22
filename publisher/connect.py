"""Interactive Windows launcher for a private OpenAI Secure MCP Tunnel."""
import argparse
from getpass import getpass, GetPassWarning
from hashlib import file_digest
import os
from pathlib import Path
import re
import subprocess
import sys
import warnings

from .assets import default_data, TENANT


def credential(target, *, save=None, remove=False):
    import win32cred
    import pywintypes
    try:
        if remove:
            win32cred.CredDelete(target, win32cred.CRED_TYPE_GENERIC, 0)
        elif save is not None:
            win32cred.CredWrite(dict(Type=win32cred.CRED_TYPE_GENERIC, TargetName=target,
                                    UserName="tunnel-client", CredentialBlob=save,
                                    Persist=win32cred.CRED_PERSIST_LOCAL_MACHINE), 0)
        else:
            return win32cred.CredRead(target, win32cred.CRED_TYPE_GENERIC, 0)["CredentialBlob"].decode("utf-16-le")
    except pywintypes.error as exc:
        if exc.winerror != 1168 or save is not None:
            raise SystemExit("No se pudo acceder al Administrador de credenciales.") from None


def startup(tenant, root, *, remove=False):
    from win32com.client import Dispatch
    shell = Dispatch("WScript.Shell")
    link = Path(shell.SpecialFolders("Startup")) / f"Pueblo Raro MCP - {tenant}.lnk"
    if remove:
        link.unlink(missing_ok=True)
        return
    shortcut = shell.CreateShortcut(str(link))
    shortcut.TargetPath = sys.executable
    shortcut.WorkingDirectory = str(Path(__file__).resolve().parent.parent)
    shortcut.Arguments = subprocess.list2cmdline(
        ["-m", "publisher.connect", "--automatic", "--tenant", tenant, "--data", str(root)])
    shortcut.WindowStyle = 7
    shortcut.Save()


def client_config():
    folder = Path(os.environ["LOCALAPPDATA"]) / "PuebloRaroPublisher" / "tools" / "v0.0.23"
    client = folder / "tunnel-client.exe"
    if not client.is_file():
        raise ValueError("Instalá el cliente oficial como se indica en ACTIVACION.md.")
    with client.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != "c1a06b0ee0f6f5c50eef66069d97a1936188420717f20f9461e39d5f127932a4":
            raise ValueError("El cliente de túnel no coincide con la versión verificada.")
    tunnel = os.getenv("CONTROL_PLANE_TUNNEL_ID")
    config = folder / "tunnel-id.txt"
    if not tunnel and config.is_file():
        tunnel = config.read_text("ascii").strip()
    if not tunnel or not re.fullmatch(r"tunnel_[A-Za-z0-9_-]+", tunnel):
        raise ValueError("Configurá CONTROL_PLANE_TUNNEL_ID.")
    return client, tunnel


def client_env(key):
    if not key or not key.startswith("sk-") or key.startswith("sk-admin-") or any(c.isspace() for c in key):
        raise ValueError("Usá una clave restringida de ejecución.")
    env = {k:v for k,v in os.environ.items() if k.upper() in {
        "SYSTEMROOT", "WINDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "PATH", "TEMP", "TMP", "PATHEXT"}}
    env["CONTROL_PLANE_API_KEY"] = key
    return env


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    for name in ("check", "allow-approval", "setup", "automatic", "disable"):
        modes.add_argument("--" + name, action="store_true")
    parser.add_argument("--tenant", default=os.getenv("PUBLISHER_TENANT", "demo"))
    parser.add_argument("--data", default=default_data())
    args = parser.parse_args()
    tenant = args.tenant
    if not TENANT.fullmatch(tenant):
        parser.error("Perfil inválido.")
    root = Path(args.data).expanduser().resolve()
    target = f"PuebloRaroPublisher/Tunnels/{tenant}"
    if args.disable:
        startup(tenant, root, remove=True)
        credential(target, remove=True)
        print("Inicio automático y credencial local eliminados. Cerrá el túnel si está abierto.")
        return 0
    try:
        client, tunnel = client_config()
    except ValueError as error:
        parser.error(str(error))
    print(f"Perfil {tenant}. Aprobación remota {'habilitada' if args.allow_approval else 'desactivada'}.")
    if args.check:
        print("Cliente e ID de túnel presentes. Sin conexión externa.")
        return 0
    if not args.automatic and not sys.stdin.isatty():
        parser.error("Abrí una terminal interactiva.")
    if args.allow_approval and input("Para permitir aprobaciones desde ChatGPT escribí APROBAR: ") != "APROBAR":
        return 1
    if args.setup:
        print("Windows guardará la clave para este usuario e iniciará el túnel al iniciar sesión.")
        print("Se reemplazará la clave local de este perfil si existe. No se activan trabajadores.")
        if input("Escribí GUARDAR para continuar: ") != "GUARDAR":
            return 1
    key = None if args.setup else credential(target)
    if args.automatic and not key:
        parser.error("Falta la credencial local del túnel.")
    if not key:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            key = getpass("Clave de ejecución de Tunnels (oculta): ").strip()
    try:
        env = client_env(key)
    except ValueError as error:
        parser.error(str(error))
    if args.setup:
        credential(target, save=key)
        startup(tenant, root)
        print("Inicio automático configurado. Iniciando el cliente de túnel.")
    env.update(PUBLISHER_DATA=str(root), PUBLISHER_TENANT=tenant)
    command = [Path(sys.executable).as_posix(), "-m", "publisher.bridge"]
    if args.allow_approval:
        command.append("--allow-approval")
    return subprocess.call([str(client), "run", "--control-plane.tunnel-id", tunnel,
                            "--mcp.command", subprocess.list2cmdline(command),
                            "--health.listen-addr", "127.0.0.1:0"], env=env)


if __name__ == "__main__":
    raise SystemExit(main())
