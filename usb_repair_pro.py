"""USB REPAIR PRO 1.0 - Windows 10/11 x64. Solo biblioteca estándar."""
import ctypes, json, os, queue, subprocess, sys, tempfile, threading
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

SYS32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
PS = os.path.join(SYS32, "WindowsPowerShell", "v1.0", "powershell.exe")
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Solo discos por bus USB que no sean de sistema ni de arranque
QUERY = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$r=@(Get-Disk | Where-Object {$_.BusType -eq 'USB' -and -not $_.IsSystem -and -not $_.IsBoot} | ForEach-Object {
 $d=$_
 $parts=@(Get-Partition -DiskNumber $d.Number -ErrorAction SilentlyContinue | Where-Object {$_.DriveLetter})
 if(-not $parts){
  [pscustomobject]@{letter="";disk=$d.Number;id="$($d.UniqueId)|";model="$($d.FriendlyName)";label="";fs="Sin letra";
   size=$d.Size;free=0;health="$($d.OperationalStatus)";ro=[bool]$d.IsReadOnly}
 }
 $parts | ForEach-Object {
  $v=Get-Volume -Partition $_
  [pscustomobject]@{letter="$($_.DriveLetter)";disk=$d.Number;id="$($d.UniqueId)|$($v.UniqueId)";
   model="$($d.FriendlyName)";label="$($v.FileSystemLabel)";fs="$($v.FileSystem)";
   size=$v.Size;free=$v.SizeRemaining;health="$($v.HealthStatus)";ro=[bool]$d.IsReadOnly}
 }})
ConvertTo-Json -InputObject $r -Compress
"""


def list_drives():
    p = subprocess.run([PS, "-NoProfile", "-NonInteractive", "-Command", QUERY],
                       capture_output=True, stdin=subprocess.DEVNULL,
                       creationflags=NOWIN, timeout=90)
    if p.returncode:
        raise RuntimeError(p.stderr.decode("utf-8", "replace"))
    data = json.loads(p.stdout.decode("utf-8-sig").strip() or "[]")
    data = data if isinstance(data, list) else [data]
    system = os.environ.get("SystemDrive", "C:")[0].upper()
    return [d for d in data if d["letter"].upper() != system]


def is_admin():
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


class App:
    def __init__(self, root):
        self.root, self.drives, self.busy = root, [], False
        self.q = queue.Queue()
        root.title("USB REPAIR PRO 1.1" + (" (Administrador)" if is_admin() else ""))
        root.geometry("920x540")
        root.minsize(700, 450)
        cols = ("Unidad", "Modelo", "Etiqueta", "Sistema", "Capacidad", "Libre", "Estado")
        self.tree = ttk.Treeview(root, columns=cols, show="headings", height=6, selectmode="browse")
        for c, w in zip(cols, (60, 200, 120, 80, 90, 90, 110)):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w)
        self.tree.pack(fill="x", padx=10, pady=10)

        bar = ttk.Frame(root)
        bar.pack(fill="x", padx=10)
        self.buttons = []
        actions = (("Actualizar", self.refresh), ("Diagnosticar", self.diagnose),
                   ("Reparar errores", self.repair), ("Mostrar ocultos", self.unhide),
                   ("Quitar protección", self.unprotect), ("Formatear", self.format),
                   ("Reconstruir", self.rebuild))
        for i, (text, cmd) in enumerate(actions):
            b = ttk.Button(bar, text=text, command=cmd)
            b.grid(row=0, column=i, sticky="ew", padx=2)
            bar.columnconfigure(i, weight=1)
            self.buttons.append(b)
        self.fs = tk.StringVar(value="exFAT")
        ttk.Combobox(bar, textvariable=self.fs, values=("exFAT", "NTFS", "FAT32"),
                     state="readonly", width=8).grid(row=1, column=5, pady=4)

        self.progress = ttk.Progressbar(root, mode="indeterminate")
        self.progress.pack(fill="x", padx=10, pady=4)
        self.log = tk.Text(root, wrap="word", font=("Consolas", 9))
        self.log.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.poll()
        self.refresh()

    def write(self, text):
        self.q.put(("log", text))

    def poll(self):
        while not self.q.empty():
            kind, value = self.q.get()
            if kind == "log":
                self.log.insert("end", value.rstrip() + "\n")
                self.log.see("end")
            elif kind == "drives":
                self.show(value)
            else:
                self.busy = False
                self.progress.stop()
                for b in self.buttons:
                    b.state(["!disabled"])
        self.root.after(100, self.poll)

    def start(self, job):
        if self.busy:
            return
        self.busy = True
        self.progress.start()
        for b in self.buttons:
            b.state(["disabled"])

        def work():
            try:
                job()
            except Exception as e:
                self.write(f"ERROR: {e}")
            finally:
                self.q.put(("done", None))
        threading.Thread(target=work, daemon=True).start()

    def close(self):
        if self.busy:
            messagebox.showwarning("Operación en curso", "Espera a que termine. No retires la USB.")
        else:
            self.root.destroy()

    def show(self, drives):
        self.drives = drives
        self.tree.delete(*self.tree.get_children())
        gb = lambda n: f"{(n or 0) / 1024**3:.1f} GB"
        for i, d in enumerate(drives):
            state = d["health"] + (" / solo lectura" if d["ro"] else "")
            self.tree.insert("", "end", iid=str(i), values=(
                d["letter"] + ":" if d["letter"] else "-", d["model"], d["label"], d["fs"] or "RAW",
                gb(d["size"]), gb(d["free"]), state))

    def refresh(self):
        def job():
            self.q.put(("drives", []))
            found = list_drives()
            self.q.put(("drives", found))
            self.write(f"Unidades USB detectadas: {len(found)}")
        self.start(job)

    def selected(self, need_letter=True):
        """Devuelve la unidad elegida; pide permisos de administrador si faltan."""
        sel = self.tree.selection()
        if self.busy or not sel:
            messagebox.showinfo("USB REPAIR PRO", "Selecciona una unidad USB.")
            return None
        if not is_admin():
            if messagebox.askyesno("Permisos", "Esta acción necesita permisos de administrador. ¿Reabrir como administrador?"):
                os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
                args = "" if getattr(sys, "frozen", False) else f'"{os.path.abspath(__file__)}"'
                if ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, args, None, 1) > 32:
                    self.root.destroy()
            return None
        d = self.drives[int(sel[0])]
        if need_letter and not d["letter"]:
            messagebox.showinfo("Sin letra", "Esta unidad no tiene letra. Usa Reconstruir (borra todo).")
            return None
        return d

    def verify(self, d):
        """La letra debe seguir siendo el mismo dispositivo USB."""
        for now in list_drives():
            if all(now[k] == d[k] for k in ("letter", "id", "disk", "size")):
                return now
        raise RuntimeError("La unidad cambió o se desconectó. Pulsa Actualizar.")

    def run(self, args):
        p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding="oem",
                             errors="replace", creationflags=NOWIN)
        for line in p.stdout:
            if line.strip():
                self.write(line)
        self.write(f"Finalizado (código {p.wait()}).")

    def action(self, d, title, build):
        def job():
            self.write(f"--- {title}: disco {d['disk']} {d['letter']} ---")
            self.verify(d)
            build()
            self.q.put(("drives", list_drives()))
        self.start(job)

    def diagnose(self):
        d = self.selected()
        if d:
            self.action(d, "Diagnóstico (sin cambios)",
                        lambda: self.run([os.path.join(SYS32, "chkdsk.exe"), d["letter"] + ":"]))

    def repair(self):
        d = self.selected()
        if d and messagebox.askyesno("Reparar", "Cierra los archivos de la USB. Si tiene datos importantes, cópialos antes: reparar puede modificarlos. ¿Continuar?"):
            self.action(d, "Reparación",
                        lambda: self.run([os.path.join(SYS32, "chkdsk.exe"), d["letter"] + ":", "/f", "/x"]))

    def unhide(self):
        d = self.selected()
        if d and messagebox.askyesno("Mostrar ocultos", "Se quitarán los atributos Oculto y Sistema de los archivos. No elimina virus. ¿Continuar?"):
            self.action(d, "Mostrar archivos ocultos",
                        lambda: self.run([os.path.join(SYS32, "attrib.exe"), "-h", "-s", d["letter"] + ":\\*", "/s", "/d"]))

    def unprotect(self):
        d = self.selected()
        if not d or not messagebox.askyesno("Protección", "Quitar la protección contra escritura por software. ¿Continuar?"):
            return

        def build():
            fd, path = tempfile.mkstemp(suffix=".txt")
            with os.fdopen(fd, "w") as f:
                f.write(f"select disk {int(d['disk'])}\nattributes disk clear readonly\n")
            try:
                self.run([os.path.join(SYS32, "diskpart.exe"), "/s", path])
            finally:
                os.remove(path)
        self.action(d, "Quitar protección", build)

    def rebuild(self):
        d = self.selected(need_letter=False)
        if not d:
            return
        fs, size = self.fs.get(), d["size"] or 0
        if not size:
            messagebox.showerror("Sin capacidad", "La unidad informa 0 GB: posible daño físico.")
            return
        if fs == "FAT32" and size > 32 * 1024**3:
            messagebox.showerror("FAT32", "Para más de 32 GB usa exFAT o NTFS.")
            return
        typed = simpledialog.askstring("BORRARÁ TODO EL DISCO", f"Se borrarán TODAS las particiones y datos de:\n{d['model']} ({size / 1024**3:.1f} GB), disco {d['disk']}.\nEscribe BORRAR para confirmar:")
        if (typed or "").strip().upper() != "BORRAR":
            return

        def build():
            fd, path = tempfile.mkstemp(suffix=".txt")
            with os.fdopen(fd, "w") as f:
                f.write(f"select disk {int(d['disk'])}\nattributes disk clear readonly\nclean\n"
                        f"create partition primary\nformat fs={fs.lower()} quick label=USB\nassign\n")
            try:
                self.run([os.path.join(SYS32, "diskpart.exe"), "/s", path])
            finally:
                os.remove(path)
        self.action(d, "Reconstruir unidad", build)

    def format(self):
        d = self.selected()
        if not d:
            return
        fs, letter = self.fs.get(), d["letter"]
        if fs == "FAT32" and (d["size"] or 0) > 32 * 1024**3:
            messagebox.showerror("FAT32", "Para unidades de más de 32 GB usa exFAT o NTFS.")
            return
        typed = simpledialog.askstring("BORRARÁ TODO", f"Se borrarán TODOS los datos de {letter}: ({d['model']}, {d['label']}).\nEscribe la letra {letter} para confirmar:")
        if (typed or "").strip().upper() != letter.upper():
            return
        self.action(d, f"Formato {fs}", lambda: self.run(
            [os.path.join(SYS32, "format.com"), letter + ":", f"/FS:{fs}", "/Q", "/V:USB", "/Y"]))


if __name__ == "__main__":
    if "--selftest" in sys.argv:  # usado por la compilación automática
        try:
            tk.Tk().destroy()
            list_drives()
        except BaseException:
            os._exit(1)
        os._exit(0)
    root = tk.Tk()
    App(root)
    root.mainloop()
