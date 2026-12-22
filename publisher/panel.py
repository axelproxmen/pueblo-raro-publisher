"""Local desktop controls. No network operations on startup."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

from . import control
from .assets import TENANT, default_data
from .connect import credential
from .jarvis import Session
from .youtube import CHANNEL

NAMES = {"youtube": "YouTube", "instagram": "Instagram", "facebook": "Facebook"}
META = {"instagram": ("PUBLISHER_IG_ACCOUNT_ID", "PUBLISHER_IG_ACCESS_TOKEN"),
        "facebook": ("PUBLISHER_FB_PAGE_ID", "PUBLISHER_FB_PAGE_TOKEN")}
STATES = dict(draft="Borrador", approved="Aprobado", uploading="En curso · revisar si se cortó",
              scheduled="Programado", published="Publicado", uploaded_private="Privado",
              needs_review="Revisar", cancelled="Cancelado")


def local_time(value):
    if not value:
        return "Privado"
    return datetime.fromisoformat(value).astimezone(timezone(-timedelta(hours=3))).strftime("%d/%m/%Y %H:%M:%S")


def group(keys):
    jobs = {}
    for item in keys:
        name, key = item.split("/")
        jobs.setdefault(name, []).append(key)
    if not jobs or any(len(ids) > control.BATCH_MAX for ids in jobs.values()):
        raise ValueError("Elegí entre 1 y 30 trabajos por red.")
    return jobs


class Panel:
    def __init__(self, window, root, tenant):
        self.window, self.root, self.tenant = window, root, tenant
        self.queues = {p: control.QUEUE_FACTORIES[p](root) for p in NAMES}
        self.session = {}
        self.verified = {}
        self.outcomes = {}
        self.jarvis = None
        self.busy = set()
        window.title("Pueblo Raro  ·  Publicaciones")
        window.geometry("1130x700")
        window.minsize(910, 580)
        window.configure(bg="#f3f5f8")
        window.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", rowheight=32, font=("Segoe UI", 10), borderwidth=0)
        style.configure("Treeview.Heading", font=("Segoe UI", 10, "bold"), padding=7)
        style.configure("TButton", padding=(10, 8), font=("Segoe UI", 10))
        style.configure("Accent.TButton", background="#126555", foreground="white")
        style.map("Accent.TButton", background=[("active", "#104a42")])
        header = tk.Frame(window, bg="#15293a", padx=22, pady=15)
        header.pack(fill="x")
        tk.Label(header, text="Pueblo Raro", font=("Segoe UI", 19, "bold"), fg="white", bg="#15293a").pack(side="left")
        self.link = ttk.Button(header, text="Conectar Jarvis", command=self.toggle_jarvis)
        self.link.pack(side="left", padx=24)
        tk.Label(header, text=f"Perfil  /  {tenant}      •      UTC−03:00", fg="#addecf", bg="#15293a",
                 font=("Segoe UI", 11)).pack(side="right")
        accounts = tk.Frame(window, bg="#f3f5f8")
        accounts.pack(fill="x", padx=16, pady=14)
        self.labels = {}
        for p, name in NAMES.items():
            box = tk.Frame(accounts, bg="white", padx=12, pady=10)
            box.pack(side="left", expand=True, fill="both", padx=5)
            tk.Label(box, text=name, font=("Segoe UI", 13, "bold"), bg="white").pack(anchor="w")
            self.labels[p] = tk.StringVar(value="Identidad sin verificar")
            tk.Label(box, textvariable=self.labels[p], bg="white", fg="#365569").pack(anchor="w", pady=5)
            ttk.Button(box, text="Conectar",
                       command=lambda n=p: self.configure(n)).pack(side="left")
            ttk.Button(box, text="Verificar cuenta", command=lambda n=p: self.check(n)).pack(side="left", padx=4)
        bar = tk.Frame(window, bg="#f3f5f8")
        bar.pack(fill="x", padx=21)
        self.count = tk.StringVar()
        tk.Label(bar, textvariable=self.count, bg="#f3f5f8", font=("Segoe UI", 12, "bold")).pack(side="left")
        for label, action in [("Actualizar", self.refresh), ("Seleccionar borradores", self.select_drafts),
                              ("Registrar carpeta", self.stage)]:
            ttk.Button(bar, text=label, command=action).pack(side="right", padx=3)
        body = tk.Frame(window)
        body.pack(fill="both", expand=True, padx=21, pady=10)
        self.table = ttk.Treeview(body, columns=("p","at","title","dest","state"), show="headings")
        scroll = ttk.Scrollbar(body, command=self.table.yview)
        scroll.pack(side="right", fill="y")
        self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(fill="both", expand=True)
        for col, label, width in zip(self.table["columns"], ["Red","Hora local","Título","Destino","Estado"],
                                     [98,165,270,205,160]):
            self.table.heading(col, text=label, anchor="w")
            self.table.column(col, width=width, minwidth=75)
        self.table.tag_configure("needs_review", foreground="#ab3a20")
        self.table.tag_configure("approved", foreground="#126555")
        actions = tk.Frame(window, bg="#f3f5f8")
        actions.pack(fill="x", padx=18)
        for label, action in [("Revisar y aprobar", self.review), ("Ejecutar aprobados", self.start),
                              ("Consultar resultados", self.inspect), ("Ver detalle", self.details),
                              ("Cancelar trabajo", self.cancel)]:
            ttk.Button(actions, text=label, command=action,
                       style="Accent.TButton" if action == self.review else "TButton").pack(side="left", padx=3)
        self.log = ScrolledText(window, height=4, bg="#15293a", fg="#e2f3ef", font=("Segoe UI", 10), state="disabled")
        self.log.pack(fill="x", padx=21, pady=12)
        self.note("Seleccioná filas con Ctrl o Mayús. Abrir este panel no inicia envíos.")
        self.refresh()

    def request_setup(self, task):
        self.window.deiconify()
        self.window.lift()
        if task == "folder":
            if messagebox.askyesno("Jarvis", "¿Elegir una carpeta de videos para registrar localmente?"):
                self.stage()
            return
        answer = messagebox.askyesnocancel("Jarvis · " + NAMES[task],
            "¿Ya configuraste esta cuenta?\n\nSí · Verificar la conexión guardada\nNo · Conectar una cuenta\nCancelar · Ignorar esta solicitud")
        if answer is True:
            self.check(task)
        elif answer is False:
            self.configure(task)

    def toggle_jarvis(self):
        if self.jarvis:
            self.stop_jarvis()
            return
        popup = tk.Toplevel(self.window)
        popup.title("Conectar Jarvis · sesión privada")
        popup.resizable(False, False)
        box = ttk.Frame(popup, padding=20)
        box.pack()
        ttk.Label(box, text="¿Qué redes podrá ejecutar Jarvis?", font=("Segoe UI", 14, "bold")).pack(anchor="w")
        ttk.Label(box, text="Solo para tu complemento privado. Cerrá antes el túnel de la demo.\n"
                  "Sin marcar redes, podés conectar cuentas y preparar borradores.").pack(anchor="w", pady=10)
        flags = {}
        for p, name in NAMES.items():
            flags[p] = tk.BooleanVar(value=False)
            suffix = " · S3 puede generar cargos" if p == "instagram" else ""
            ttk.Checkbutton(box, text=name + suffix, variable=flags[p]).pack(anchor="w", pady=3)
        ttk.Label(box, text="Las redes habilitadas podrán publicar tras confirmar el lote en el chat.\n"
                  "No se pedirá otra confirmación en Windows. Dejá el panel abierto.").pack(anchor="w", pady=10)
        def activate():
            allowed = [p for p in flags if flags[p].get()]
            popup.destroy()
            target = f"PuebloRaroPublisher/Tunnels/{self.tenant}"
            try:
                key = credential(target)
            except SystemExit:
                key = None
            if not key:
                key = simpledialog.askstring("OpenAI Tunnels", "Clave de ejecución restringida (Read + Use). Solo para esta sesión.", show="*")
                if not key:
                    return
            session = Session(self, allowed)
            session.start(key.strip())
            self.jarvis = session
            self.link.configure(text="Desconectar Jarvis")
            self.note("Cliente iniciado. Refrescá las herramientas en ChatGPT y pedí jarvis_status para confirmar la conexión.")
            self.note("Ejecución habilitada para " + (", ".join(NAMES[p] for p in allowed) or "ninguna red"))
        ttk.Button(box, text="Iniciar sesión de Jarvis", command=activate, style="Accent.TButton").pack(fill="x")
        popup.grab_set()

    def stop_jarvis(self):
        if self.jarvis:
            self.jarvis.stop()
            self.jarvis = None
            self.link.configure(text="Conectar Jarvis")
            self.note("Túnel cerrado. Los trabajos ya iniciados siguen en curso.")

    def note(self, message):
        self.log.configure(state="normal")
        self.log.insert("end", message + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def refresh(self):
        selected = self.table.selection()
        self.table.delete(*self.table.get_children())
        self.rows = {}
        rows = [(p, j) for p, q in self.queues.items() for j in q.list(self.tenant)]
        for p, job in sorted(rows, key=lambda pair: pair[1]["publish_at"] or ""):
            key = p + "/" + job["id"]
            self.rows[key] = job
            self.table.insert("", "end", iid=key, tags=(job["state"],), values=(
                NAMES[p], local_time(job["publish_at"]), job["title"], job["channel_id"], STATES[job["state"]]))
        self.table.selection_set([i for i in selected if i in self.rows])
        try:
            count = len(control.numbered_manifest(self.root, self.tenant))
            self.count.set(f"{count} MP4 registrados   ·   {len(rows)} trabajos")
        except (ValueError, OSError):
            self.count.set("Revisá el registro de MP4")

    def select_drafts(self):
        self.table.selection_set([i for i, j in self.rows.items() if j["state"] == "draft"])

    def run(self, name, args, callback, extra=None, module="publisher.operator", live=False):
        if name in self.busy:
            self.note(f"{name} ya tiene una operación activa.")
            return
        env = dict(os.environ, PUBLISHER_TENANT=self.tenant, PUBLISHER_DATA=str(self.root), PYTHONUTF8="1")
        env.update(extra or {})
        try:
            proc = subprocess.Popen([sys.executable, "-m", module, *args], env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL if live else subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            self.outcomes[name] = "not_started"
            self.note("No se pudo iniciar el proceso local.")
            return
        self.busy.add(name)
        self.outcomes[name] = "worker_started" if live else "running"
        self.note(f"{name} · operación iniciada")
        from threading import Thread
        result = []
        def collect():
            result.append(proc.communicate()[0])
        Thread(target=collect, daemon=True).start()
        def poll():
            if not result:
                if live:
                    self.refresh()
                self.window.after(2000 if live else 300, poll)
                return
            self.busy.discard(name)
            self.outcomes[name] = "review_required" if proc.returncode else "completed"
            try:
                payload = json.loads(result[0]) if result[0] else None
            except ValueError:
                payload = None
            self.refresh()
            callback(proc.returncode, payload)
        poll()

    def vault_name(self, p):
        return f"PuebloRaroPublisher/Meta/{self.tenant}/{p}"

    def config(self, p):
        if p not in META:
            return {}
        if p in self.session:
            return self.session[p]
        try:
            saved = credential(self.vault_name(p))
            if saved:
                values = json.loads(saved)
                return {k: values[k] for k in META[p]}
        except (SystemExit, ValueError, KeyError, TypeError):
            self.note("Revisá la credencial de Windows para " + NAMES[p])
            raise ValueError("No se pudo leer la credencial.") from None
        return {}

    def configure(self, p):
        if p in self.busy:
            return
        if p == "youtube":
            channel = simpledialog.askstring("YouTube", "ID del canal autorizado (UC…)")
            if not channel:
                return
            if not CHANNEL.fullmatch(channel.strip()):
                return self.note("El ID del canal debe comenzar con UC y tener 24 caracteres.")
            source = filedialog.askopenfilename(title="Cliente OAuth de escritorio de Google", filetypes=[("JSON","*.json")])
            if source:
                def enrolled(code, _):
                    if code:
                        self.note("No se conectó YouTube. Revisá el JSON, el canal o si ya existe una conexión.")
                    else:
                        self.verified[p] = channel.strip()
                        self.labels[p].set("ID verificado · " + channel.strip())
                        self.note("Canal verificado por Google.")
                self.run(p, [source, "--channel", channel.strip()], enrolled, module="publisher.oauth")
            return
        oauth = messagebox.askyesnocancel(NAMES[p],
            "¿Iniciar sesión en el navegador?\n\nSí · Elegir JSON privado de la app Meta con retorno HTTPS local.\n"
            "No · Usar un token oficial que ya tengas.\nCancelar · Volver al panel.")
        if oauth is None:
            return
        if oauth:
            return self.meta_browser(p)
        dest = simpledialog.askstring(NAMES[p], "ID numérico de la página o cuenta profesional")
        if not dest:
            return
        if not dest.isascii() or not dest.isdecimal():
            return self.note("Ingresá un ID numérico.")
        token = simpledialog.askstring(NAMES[p], "Token de página" if p == "facebook" else "Token de Instagram Login", show="*")
        if token:
            self.check(p, dict(zip(META[p], (dest, token.strip()))))

    def meta_browser(self, p):
        from threading import Thread
        from .meta_login import login
        path = filedialog.askopenfilename(title="Configuración privada de " + NAMES[p], filetypes=[("JSON", "*.json")])
        if not path:
            return
        self.verified.pop(p, None)
        self.labels[p].set("Esperando autorización…")
        self.busy.add(p)
        result = []
        def authenticate():
            try:
                result.append(login(p, Path(path)))
            except Exception:
                result.append([])
        def poll():
            if not result:
                self.window.after(300, poll)
                return
            self.busy.discard(p)
            self.labels[p].set("Identidad sin verificar")
            if not result[0]:
                return self.note(NAMES[p] + " · revisá el JSON, el retorno HTTPS, la autorización y los permisos.")
            accounts = result[0]
            choices = "\n".join(f"{i}. {name} · {dest}" for i, (dest, name, _) in enumerate(accounts, 1))
            index = simpledialog.askinteger(NAMES[p], "Seleccioná el número de destino\n" + choices,
                                            minvalue=1, maxvalue=len(accounts))
            if index:
                dest, _, token = accounts[index-1]
                self.check(p, dict(zip(META[p], (dest, token))))
        Thread(target=authenticate, daemon=True).start()
        poll()

    def check(self, p, supplied=None):
        if not messagebox.askyesno(NAMES[p], "¿Consultar la identidad en la API oficial? No se enviarán videos."):
            return
        self.verified.pop(p, None)
        def done(code, data):
            if code or not data or not data[p].get("identity_verified"):
                self.labels[p].set("Identidad sin confirmar")
                return self.note(f"{NAMES[p]} · revisá el ID, la credencial y los permisos.")
            self.labels[p].set("ID verificado · " + data[p]["destination_id"])
            self.verified[p] = data[p]["destination_id"]
            self.note(f"{NAMES[p]} · identidad confirmada. Falta probar la publicación.")
            if p == "instagram" and not data[p]["configuration_present"]:
                self.note("Instagram requiere configurar almacenamiento privado. S3 puede tener costo.")
            if supplied:
                self.session[p] = supplied
                if messagebox.askyesno(NAMES[p], "¿Guardar o reemplazar esta conexión en las credenciales de Windows?"):
                    try:
                        credential(self.vault_name(p), save=json.dumps(supplied))
                    except (SystemExit, ValueError, TypeError):
                        self.note("No se guardó la conexión. Sigue disponible en esta sesión.")
        self.run(p, ["check", "--verify", p], done, supplied or self.config(p))

    def stage(self):
        folder = filedialog.askdirectory(title="Carpeta con 1.mp4, 2.mp4…")
        if not folder:
            return
        n = simpledialog.askinteger("Registro local", "Cantidad de MP4 numerados", initialvalue=15, minvalue=1, maxvalue=30)
        if n:
            self.run("Registro", ["stage-folder", folder, "--count", str(n)],
                     lambda code, _: self.note("Revisá numeración, formato y duplicados." if code else
                                              "Registro actualizado. Ya podés pedirle el lote a Jarvis."))

    def show(self, text, confirm=None):
        dialog = tk.Toplevel(self.window)
        dialog.title("Revisión de publicaciones")
        dialog.geometry("830x570")
        area = ScrolledText(dialog, wrap="word", font=("Segoe UI", 11), padx=15, pady=12)
        area.pack(fill="both", expand=True)
        area.insert("end", text)
        area.configure(state="disabled")
        if confirm:
            def accept(execute=False):
                dialog.destroy()
                confirm(execute)
            ttk.Button(dialog, text="Aprobar e iniciar envíos reales", command=lambda: accept(True),
                       style="Accent.TButton").pack(side="right", padx=10, pady=10)
            ttk.Button(dialog, text="Solo aprobar", command=accept).pack(side="right", padx=10, pady=10)
        ttk.Button(dialog, text="Cerrar", command=dialog.destroy).pack(side="left", padx=10, pady=10)
        dialog.grab_set()

    def details(self):
        rows = []
        for p, ids in group(self.table.selection()).items():
            for row in self.queues[p].results(self.tenant, ids):
                job = self.rows[p + "/" + row["id"]]
                rows.append(f"{NAMES[p]} · {row['title']}\n{job['description']}\n{json.dumps(row, ensure_ascii=False, indent=2)}")
        self.show("\n\n".join(rows))

    def review(self):
        jobs = group(self.table.selection())
        plan = control.preview_campaign(self.tenant, self.queues, jobs)
        lines = ["Aprobar habilita envíos si ya hay trabajadores activos. Horarios UTC−03:00."]
        lines.append("Iniciar envíos puede publicar en las cuentas indicadas. Mantené la PC despierta y conectada.")
        if "instagram" in jobs:
            lines.append("La transferencia de Instagram usa S3 y puede generar cargos.")
        for p, part in plan["plans"].items():
            lines.append(f"\n{NAMES[p]}  ·  {len(part['jobs'])} trabajos\n{part['action']}")
            for row in part["jobs"]:
                lines.append(f"\n{local_time(row['publish_at'])}  ·  {row['channel_id']}\nMP4 {row['asset_id']}\n"
                             f"{row['title']}\n{row['description']}")
        def approve(execute=False):
            if execute and any(p in self.busy for p in jobs):
                return self.note("Esperá a que terminen las operaciones en las redes seleccionadas.")
            control.approve_campaign(self.tenant, self.queues, jobs, plan["review_id"])
            self.refresh()
            if execute:
                self.launch_jobs(jobs)
            else:
                self.note("Selección aprobada. El panel no inició trabajadores.")
        self.show("\n".join(lines), approve)

    def cancel(self):
        items = self.table.selection()
        if len(items) != 1:
            return self.note("Seleccioná un único trabajo.")
        p, key = items[0].split("/")
        if messagebox.askyesno("Cancelar", "¿Cancelar este trabajo local? El mismo archivo quedará reservado para ese destino."):
            self.queues[p].cancel(self.tenant, key)
            self.refresh()

    def inspect(self):
        jobs = group(self.table.selection())
        if messagebox.askyesno("Verificación", "¿Consultar los videos seleccionados en las cuentas reales?"):
            self.lookup(jobs)

    def lookup(self, jobs):
        for p, ids in jobs.items():
            try:
                settings = self.config(p)
            except ValueError:
                self.outcomes[p] = "not_started"
                continue
            self.run(p, ["verify-jobs", p, *ids], lambda code, _, n=p:
                     self.note(NAMES[n] + (" · revisá la conexión o los resultados." if code else
                                          " · consulta completa. Abrí Ver detalle.")), settings)

    def start(self):
        jobs = group(self.table.selection())
        lines = []
        for p, ids in jobs.items():
            rows = self.queues[p].results(self.tenant, ids)
            if any(r["state"] != "approved" for r in rows):
                return self.note("Elegí solo trabajos aprobados.")
            lines.append(f"{NAMES[p]} · {len(ids)} · " + ", ".join(sorted({r["channel_id"] for r in rows})))
        if "instagram" in jobs:
            lines.append("Instagram usa S3 y puede generar cargos.")
        if not messagebox.askyesno("Envíos reales", "\n".join(lines) +
                "\n¿Iniciar envíos reales solo para esta selección? Pueden ser públicos. Mantené el equipo despierto."):
            return
        self.launch_jobs(jobs)

    def launch_jobs(self, jobs):
        for p, ids in jobs.items():
            try:
                settings = self.config(p)
            except ValueError:
                self.outcomes[p] = "not_started"
                self.note(NAMES[p] + " · no se inició. Revisá la credencial.")
                continue
            self.run(p, ["work", "--platforms", p, "--ids", *ids, "--watch", "--live"],
                     lambda code, _, n=p: self.note(NAMES[n] + (" · revisá la configuración o la cola." if code else
                                                                " · lote procesado. Verificá los resultados.")),
                     settings, live=True)

    def close(self):
        if self.busy:
            return self.note("Hay operaciones activas. Cancelá los trabajos pendientes o esperá a que terminen.")
        self.stop_jarvis()
        self.window.destroy()


def main():
    tenant = os.getenv("PUBLISHER_TENANT", "demo")
    if not TENANT.fullmatch(tenant):
        raise SystemExit("Perfil inválido.")
    window = tk.Tk()
    panel = Panel(window, Path(default_data()).expanduser().resolve(), tenant)
    def report(kind, error, trace):
        panel.note(str(error) if type(error) in (ValueError, control.QueueConflict) else
                   "No se completó la operación. Actualizá la cola y revisá la selección.")
    window.report_callback_exception = report
    if "--jarvis" in sys.argv[1:]:
        window.after(200, panel.toggle_jarvis)
    window.mainloop()


if __name__ == "__main__":
    main()
