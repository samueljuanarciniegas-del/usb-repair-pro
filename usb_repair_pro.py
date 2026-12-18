"""USB & DISK REPAIR PRO - Windows 10/11 x64. Diagnóstico de unidades de datos."""
import ctypes, hashlib, json, mmap, os, queue, shutil, subprocess, sys, tempfile, threading, time
from datetime import datetime
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

SYS32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
PS = os.path.join(SYS32, "WindowsPowerShell", "v1.0", "powershell.exe")
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Discos USB, HDD y SSD de datos. Se excluyen discos de sistema y arranque por seguridad.
QUERY = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$r=@(Get-Disk | Where-Object {-not $_.IsSystem -and -not $_.IsBoot -and $_.OperationalStatus -ne 'Offline'} | ForEach-Object {
 $d=$_
 $parts=@(Get-Partition -DiskNumber $d.Number -ErrorAction SilentlyContinue | Where-Object {$_.DriveLetter})
 if(-not $parts){
  [pscustomobject]@{letter="";disk=$d.Number;id="$($d.UniqueId)|";model="$($d.FriendlyName)";bus="$($d.BusType)";label="";fs="Sin letra";
   size=$d.Size;free=0;health="$($d.OperationalStatus)";ro=[bool]$d.IsReadOnly}
 }
 $parts | ForEach-Object {
  $v=Get-Volume -Partition $_
  [pscustomobject]@{letter="$($_.DriveLetter)";disk=$d.Number;id="$($d.UniqueId)|$($v.UniqueId)";
   model="$($d.FriendlyName)";bus="$($d.BusType)";label="$($v.FileSystemLabel)";fs="$($v.FileSystem)";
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


CHUNK = 4 * 1024**2


def raw_io(path, buf, write):
    """Escribe o lee un bloque directamente en la unidad, sin la caché de Windows."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = ctypes.c_void_p
    handle = k.CreateFileW(path, 0x40000000 if write else 0x80000000, 1, None,
                           1 if write else 3, 0xA0000000 if write else 0x20000000, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        done = ctypes.c_ulong()
        data = (ctypes.c_char * CHUNK).from_buffer(buf)
        call = k.WriteFile if write else k.ReadFile
        ok = call(ctypes.c_void_p(handle), data, CHUNK, ctypes.byref(done), None)
        if not ok or done.value != CHUNK:
            raise OSError(f"error de {'escritura' if write else 'lectura'} {ctypes.get_last_error()}")
    finally:
        del data
        k.CloseHandle(ctypes.c_void_p(handle))


def storage_test(root, limit, stop, log):
    """Llena espacio libre con datos únicos, los relee y borra solo lo que creó."""
    blocks = max(0, min(limit or 10**18, shutil.disk_usage(root).free - 16 * 1024**2)) // CHUNK
    if not blocks:
        log("No hay espacio libre suficiente para la prueba.")
        return
    folder = tempfile.mkdtemp(prefix="_PRUEBA_USBRP_", dir=root)
    nonce, buf = os.urandom(16), mmap.mmap(-1, CHUNK)
    pattern = lambda i: hashlib.shake_128(nonce + i.to_bytes(8, "little")).digest(CHUNK)
    name = lambda i: os.path.join(folder, f"{i:07d}.bin")
    written = good = bad = 0
    try:
        start = time.time()
        for i in range(blocks):
            if stop.is_set():
                break
            buf[:] = pattern(i)
            try:
                raw_io(name(i), buf, True)
            except OSError as e:
                log(f"Fallo al escribir: {e}")
                bad += 1
                break
            written += 1
            if written % 64 == 0 or written == blocks:
                log(f"Escrito {written * 4} de {blocks * 4} MB ({written * 4 / max(time.time() - start, .1):.0f} MB/s)")
        start = time.time()
        for i in range(written):
            if stop.is_set():
                break
            try:
                raw_io(name(i), buf, False)
                if buf[:] == pattern(i):
                    good += 1
                else:
                    bad += 1
            except OSError as e:
                log(str(e))
                bad += 1
            if (i + 1) % 64 == 0 or i + 1 == written:
                log(f"Verificado {(i + 1) * 4} de {written * 4} MB ({(i + 1) * 4 / max(time.time() - start, .1):.0f} MB/s)")
        log(f"Correctos: {good * 4} MB. Bloques con fallo: {bad}.")
        if stop.is_set():
            log("Prueba CANCELADA: resultado incompleto.")
        elif bad:
            log("FALLÓ: la memoria está dañada o su capacidad puede ser falsa.")
        else:
            log("Sin errores en la zona probada.")
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        if os.path.exists(folder):
            log(f"No se pudo borrar {folder}; bórrala a mano.")


class App:
    def __init__(self, root):
        self.root, self.drives, self.busy = root, [], False
        self.stop = threading.Event()
        self.q = queue.Queue()
        self.history_lock = threading.Lock()
        self.monitoring = False
        self.monitor_stop = threading.Event()
        self.monitor_thread = None
        self.last_seen = {}
        self.history_path = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "USB_DISK_REPAIR_PRO", "history.json")
        root.title("USB & DISK REPAIR PRO 2.0" + (" (Administrador)" if is_admin() else ""))
        root.geometry("920x540")
        root.minsize(700, 450)
        cols = ("Unidad", "Tipo", "Modelo", "Etiqueta", "Sistema", "Capacidad", "Libre", "Estado")
        self.tree = ttk.Treeview(root, columns=cols, show="headings", height=6, selectmode="browse")
        for c, w in zip(cols, (55, 65, 170, 100, 75, 85, 85, 110)):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w)
        self.tree.pack(fill="x", padx=10, pady=10)

        bar = ttk.Frame(root)
        bar.pack(fill="x", padx=10)
        self.buttons = []
        actions = (("Actualizar", self.refresh), ("Analizar disco", self.diagnose),
                   ("Reparar errores", self.repair), ("Reparar RAW", self.repair_raw), ("Mostrar ocultos", self.unhide),
                   ("Quitar protección", self.unprotect), ("Formatear", self.format),
                   ("Reconstruir", self.rebuild))
        for i, (text, cmd) in enumerate(actions):
            b = ttk.Button(bar, text=text, command=cmd)
            b.grid(row=0, column=i, sticky="ew", padx=2)
            bar.columnconfigure(i, weight=1)
            self.buttons.append(b)
        b = ttk.Button(bar, text="Verificar almacenamiento", command=self.check_storage)
        b.grid(row=1, column=0, sticky="ew", padx=2, pady=4)
        self.buttons.append(b)
        self.monitor_button = ttk.Button(bar, text="Iniciar vigilancia", command=self.toggle_monitor)
        self.monitor_button.grid(row=1, column=1, sticky="ew", padx=2, pady=4)
        ttk.Button(bar, text="Ver historial", command=self.show_history).grid(row=1, column=2, sticky="ew", padx=2, pady=4)
        ttk.Button(bar, text="Borrar historial", command=self.clear_history).grid(row=1, column=3, sticky="ew", padx=2, pady=4)
        ttk.Button(bar, text="Cancelar prueba", command=self.stop.set).grid(row=1, column=3, sticky="ew", padx=2)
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


    def history_key(self, d):
        return str(d.get("id") or "").strip() or f"{d.get('model','')}|{d.get('size',0)}|{d.get('bus','')}"

    def record_history(self, event, d=None, details=""):
        entry = {
            "time": datetime.now().astimezone().isoformat(timespec="seconds"),
            "event": str(event),
            "device": (d or {}).get("model", "Monitor"),
            "drive": (d or {}).get("letter", ""),
            "disk": (d or {}).get("disk", ""),
            "identity": self.history_key(d) if d else "",
            "filesystem": (d or {}).get("fs", ""),
            "health": (d or {}).get("health", ""),
            "capacity": (d or {}).get("size", 0),
            "free": (d or {}).get("free", 0),
            "details": str(details)
        }
        try:
            os.makedirs(os.path.dirname(self.history_path), exist_ok=True)
            with self.history_lock:
                try:
                    with open(self.history_path, "r", encoding="utf-8") as fh:
                        history = json.load(fh)
                    if not isinstance(history, list):
                        history = []
                except (OSError, ValueError):
                    history = []
                history.append(entry)
                history = history[-5000:]
                tmp = self.history_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(history, fh, ensure_ascii=False, indent=2)
                os.replace(tmp, self.history_path)
        except Exception as exc:
            self.write(f"No se pudo guardar el historial: {exc}")

    def toggle_monitor(self):
        if self.monitoring:
            self.monitor_stop.set()
            self.monitoring = False
            self.monitor_button.configure(text="Iniciar vigilancia")
            self.record_history("Vigilancia detenida", details="El usuario detuvo el monitor.")
            self.write("Vigilancia USB detenida.")
            return
        self.monitor_stop.clear()
        self.monitoring = True
        self.monitor_button.configure(text="Detener vigilancia")
        self.record_history("Vigilancia iniciada", details="Comprobación automática cada 30 segundos.")
        self.write("Vigilancia iniciada: comprobación cada 30 segundos. La aplicación debe permanecer abierta.")
        self.monitor_thread = threading.Thread(target=self.monitor_loop, daemon=True)
        self.monitor_thread.start()

    def monitor_loop(self):
        while not self.monitor_stop.is_set():
            try:
                current = list_drives()
                found = {self.history_key(d): d for d in current}
                for key, d in found.items():
                    old = self.last_seen.get(key)
                    if old is None:
                        self.record_history("Unidad detectada", d, "La unidad apareció durante la vigilancia.")
                    else:
                        fields = (("letter", "Letra"), ("fs", "Sistema de archivos"),
                                  ("health", "Estado informado por Windows"), ("ro", "Solo lectura"),
                                  ("size", "Capacidad"))
                        for field, label in fields:
                            if old.get(field) != d.get(field):
                                self.record_history("Cambio detectado", d,
                                    f"{label}: {old.get(field)} -> {d.get(field)}")
                        old_free, new_free = old.get("free") or 0, d.get("free") or 0
                        if old_free and new_free and abs(new_free-old_free) >= 1024**3:
                            self.record_history("Cambio de espacio libre", d,
                                f"Libre: {old_free/1024**3:.2f} GB -> {new_free/1024**3:.2f} GB")
                for key, old in self.last_seen.items():
                    if key not in found:
                        self.record_history("Unidad desconectada", old,
                                            "La unidad ya no aparece en la consulta de Windows.")
                self.last_seen = found
                self.q.put(("log", f"Vigilancia: {len(current)} unidad(es) revisada(s)."))
            except Exception as exc:
                self.record_history("Error de vigilancia", details=str(exc))
                self.q.put(("log", f"Error de vigilancia: {exc}"))
            self.monitor_stop.wait(30)

    def clear_history(self):
        if not os.path.exists(self.history_path):
            messagebox.showinfo("Historial", "No hay historial guardado para borrar.")
            return
        if not messagebox.askyesno("Borrar historial completo",
            "¿Seguro que quieres borrar TODOS los registros históricos guardados? Esta acción no se puede deshacer. La vigilancia seguirá funcionando y creará nuevos registros."):
            return
        try:
            with self.history_lock:
                if os.path.exists(self.history_path):
                    os.remove(self.history_path)
                tmp = self.history_path + ".tmp"
                if os.path.exists(tmp):
                    os.remove(tmp)
            self.write("Historial borrado por solicitud del usuario.")
            messagebox.showinfo("Historial", "Se borró el historial guardado. La vigilancia puede seguir registrando eventos nuevos.")
        except Exception as exc:
            messagebox.showerror("Historial", f"No se pudo borrar el historial: {exc}")

    def show_history(self):
        win = tk.Toplevel(self.root)
        win.title("Historial y seguimiento de unidades")
        win.geometry("980x430")
        cols = ("Fecha", "Evento", "Unidad", "Modelo", "Sistema", "Estado", "Detalles")
        tree = ttk.Treeview(win, columns=cols, show="headings")
        widths = (145, 150, 65, 170, 80, 110, 260)
        for col, width in zip(cols, widths):
            tree.heading(col, text=col)
            tree.column(col, width=width)
        tree.pack(fill="both", expand=True, padx=8, pady=8)
        try:
            with self.history_lock:
                with open(self.history_path, "r", encoding="utf-8") as fh:
                    history = json.load(fh)
            for item in reversed(history):
                tree.insert("", "end", values=(
                    item.get("time", ""), item.get("event", ""), item.get("drive", ""),
                    item.get("device", ""), item.get("filesystem", ""), item.get("health", ""),
                    item.get("details", "")))
        except FileNotFoundError:
            tree.insert("", "end", values=("", "Sin historial", "", "", "", "",
                                           "Inicia la vigilancia para registrar eventos."))
        except Exception as exc:
            messagebox.showerror("Historial", f"No se pudo leer el historial: {exc}")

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
            elif kind == "offer_rebuild":
                self.root.after(0, self.offer_raw_rebuild)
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
            if self.monitoring:
                self.monitor_stop.set()
                self.monitoring = False
            self.root.destroy()

    def show(self, drives):
        self.drives = drives
        self.tree.delete(*self.tree.get_children())
        gb = lambda n: f"{(n or 0) / 1024**3:.1f} GB"
        for i, d in enumerate(drives):
            state = d["health"] + (" / solo lectura" if d["ro"] else "")
            self.tree.insert("", "end", iid=str(i), values=(
                d["letter"] + ":" if d["letter"] else "-", d.get("bus", "—"), d["model"], d["label"], d["fs"] or "RAW",
                gb(d["size"]), gb(d["free"]), state))

    def refresh(self):
        def job():
            self.q.put(("drives", []))
            found = list_drives()
            self.q.put(("drives", found))
            self.write(f"Unidades de datos detectadas (USB/HDD/SSD): {len(found)}")
        self.start(job)

    def selected(self, need_letter=True, need_admin=True):
        """Devuelve la unidad elegida; pide permisos de administrador si faltan."""
        sel = self.tree.selection()
        if self.busy or not sel:
            messagebox.showinfo("USB REPAIR PRO", "Selecciona una unidad USB, HDD o SSD de datos.")
            return None
        if need_admin and not is_admin():
            if messagebox.askyesno("Permisos", "Esta acción necesita permisos de administrador. ¿Reabrir como administrador?"):
                os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
                args = "" if getattr(sys, "frozen", False) else f'"{os.path.abspath(__file__)}"'
                if ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, args, None, 1) > 32:
                    self.root.destroy()
            return None
        d = self.drives[int(sel[0])]
        if need_letter and not d["letter"]:
            messagebox.showinfo("Sin letra", "Esta unidad no tiene letra. Reconstruirla borrará todas sus particiones y datos.")
            return None
        return d

    def verify(self, d):
        """La letra debe seguir siendo el mismo dispositivo USB."""
        for now in list_drives():
            if all(now[k] == d[k] for k in ("letter", "id", "disk", "size")):
                return now
        raise RuntimeError("La unidad cambió o se desconectó. Pulsa Actualizar.")

    def run(self, args):
        """Ejecuta una herramienta y detiene la operación si informa un fallo."""
        p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding="oem",
                             errors="replace", creationflags=NOWIN)
        output = []
        for line in p.stdout:
            if line.strip():
                output.append(line.rstrip())
                self.write(line)
        code = p.wait()
        self.write(f"Finalizado (código {code}).")
        joined = "\n".join(output).casefold()
        failure_markers = (
            "no se encontró ninguna extensión disponible",
            "no se encontro ninguna extension disponible",
            "el medio no es válido", "el medio no es valido",
            "error de formato", "diskpart ha encontrado un error",
            "virtual disk service error", "error del servicio de disco virtual",
            "acceso denegado", "access is denied",
        )
        if code != 0 or any(marker in joined for marker in failure_markers):
            raise RuntimeError("Windows informó un error. Se detuvo la operación para evitar continuar sobre una unidad que no pudo prepararse. Revisa el registro anterior.")
        return output

    def action(self, d, title, build):
        def job():
            self.write(f"--- {title}: disco {d['disk']} {d['letter']} ---")
            self.record_history("Operación iniciada", d, title)
            try:
                self.verify(d)
                build()
                self.record_history("Operación completada", d, title)
            except Exception as exc:
                self.record_history("Operación fallida", d, f"{title}: {exc}")
                raise
            self.q.put(("drives", list_drives()))
        self.start(job)

    def check_storage(self):
        d = self.selected(need_admin=False)
        if not d:
            return
        full = messagebox.askyesnocancel("Verificar almacenamiento", "Sí: prueba COMPLETA del espacio libre (puede tardar horas).\nNo: prueba rápida de 1 GB (no detecta capacidad falsa).\n\nTus archivos no se borran, pero copia antes lo importante.")
        if full is None:
            return
        self.stop.clear()
        self.action(d, "Verificación de almacenamiento",
                    lambda: storage_test(d["letter"] + ":\\", None if full else 1024**3, self.stop, self.write))

    def diagnose(self):
        d = self.selected()
        if d:
            self.action(d, "Análisis del sistema de archivos",
                        lambda: self.run([os.path.join(SYS32, "chkdsk.exe"), d["letter"] + ":", "/scan"]))

    def repair(self):
        d = self.selected()
        if d and messagebox.askyesno("Reparar", "Cierra los archivos de esta unidad. Haz copia de seguridad antes: CHKDSK /f puede modificar el sistema de archivos. ¿Continuar?"):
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


    def repair_raw(self):
        d = self.selected()
        if not d:
            return
        fs = (d.get("fs") or "").strip().upper()
        if fs != "RAW":
            messagebox.showinfo("Reparar RAW", f"Windows informa que {d['letter']}: usa {fs or 'un sistema de archivos reconocido'}. Usa «Reparar errores» para ejecutar CHKDSK.")
            return
        if not messagebox.askyesno("Diagnóstico RAW", f"La unidad {d['letter']}: aparece como RAW. Primero se harán comprobaciones que no formatean ni reconstruyen el disco.\n\nSi Windows no puede reparar el sistema de archivos, podrás decidir si reconstruirlo (eso borra todos los datos). ¿Continuar?"):
            return

        def job():
            self.write(f"--- Diagnóstico y reparación segura RAW: {d['letter']}: ---")
            self.verify(d)
            self.write("Comprobando nuevamente el sistema de archivos y la identidad de la unidad...")
            current = self.verify(d)
            current_fs = (current.get("fs") or "").strip().upper()
            if current_fs == "RAW":
                self.write("Windows sigue detectando el volumen como RAW.")
                self.write("CHKDSK no puede reparar un volumen RAW; no se ha escrito ni borrado nada.")
                self.write("La recuperación de datos debe hacerse antes de reconstruir si necesitas conservar archivos.")
                self.q.put(("offer_rebuild", None))
            else:
                self.write(f"El volumen ahora aparece como {current_fs or 'sin sistema de archivos'}.")
                self.write("Ejecutando CHKDSK /f /x. Esta operación puede modificar el sistema de archivos.")
                self.run([os.path.join(SYS32, "chkdsk.exe"), d["letter"] + ":", "/f", "/x"])
        self.start(job)

    def offer_raw_rebuild(self):
        if messagebox.askyesno("RAW no reparable por CHKDSK",
            "Windows no ofrece una reparación CHKDSK para este volumen RAW. ¿Quieres abrir la reconstrucción?\n\nATENCIÓN: reconstruir elimina todas las particiones y TODOS los datos de esa unidad. Si necesitas archivos, pulsa No y recupéralos primero."):
            self.rebuild()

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
                        f"convert mbr\ncreate partition primary\nformat fs={fs.lower()} quick label=USB\nassign\n")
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
