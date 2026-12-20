"""
LiteLaunch - launcher Minecraft usor, optimizat pentru calculatoare slabe.
Porneste jocul ORIGINAL (necesita cont Microsoft cu Minecraft cumparat).

Functii:
  - Login Microsoft (OAuth, cu Azure Client ID propriu - vezi CITESTE.txt)
  - Instalare automata versiuni Vanilla / Fabric / Forge (inclusiv 1.8.9)
  - Java descarcat automat (versiunea corecta pentru fiecare versiune MC)
  - Argumente JVM calibrate automat dupa RAM si nucleele procesorului
  - Moduri de performanta descarcate automat de pe Modrinth (cu dependinte)
  - Preset de grafica pentru PC slab (options.txt)
  - Instante separate per versiune (modurile nu se amesteca)
"""
import json
import os
import platform
import queue
import secrets
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import tkinter as tk
from tkinter import ttk, messagebox

try:
    import minecraft_launcher_lib as mll
except ImportError:
    root = tk.Tk(); root.withdraw()
    messagebox.showerror("LiteLaunch", "Lipseste minecraft-launcher-lib.\nRuleaza: pip install -r requirements.txt")
    sys.exit(1)

APP = "LiteLaunch"
VERSION = "1.0"
HOME = Path(os.environ.get("APPDATA") or Path.home()) / ".litelaunch"
MC_DIR = HOME / "minecraft"
INST_DIR = HOME / "instances"
CFG_FILE = HOME / "config.json"
# Client ID-ul aplicatiei Azure a launcherului. La build pe GitHub se completeaza automat
# din variabila de repository AZURE_CLIENT_ID, ca utilizatorii sa nu-l mai introduca.
CLIENT_ID = ""
REDIRECT_PORT = 28562
REDIRECT_URI = f"http://localhost:{REDIRECT_PORT}"
UA = {"User-Agent": f"LiteLaunch/{VERSION} (personal launcher)"}

# Moduri de performanta (slug-uri Modrinth). Cele care nu exista pentru versiunea aleasa sunt sarite.
PERF_MODS = {
    "fabric": ["sodium", "lithium", "ferrite-core", "entityculling", "immediatelyfast",
               "modernfix", "krypton", "dynamic-fps", "lazydfu", "memoryleakfix"],
    "forge": ["patcher", "embeddium", "ferrite-core", "entityculling", "modernfix",
              "immediatelyfast", "memoryleakfix", "saturn"],
}

# ---------------------------------------------------------------- utilitare sistem

def total_ram_mb():
    try:
        import psutil
        return psutil.virtual_memory().total // (1024 * 1024)
    except Exception:
        pass
    if platform.system() == "Windows":
        import ctypes

        class MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = MS(); m.dwLength = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.ullTotalPhys // (1024 * 1024)
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // (1024 * 1024)
    except Exception:
        return 4096


def auto_ram_mb(mc_version):
    """RAM alocat jocului: destul cat sa nu sacadeze, dar fara sa sufoce Windows-ul."""
    total = total_ram_mb()
    old = is_old_version(mc_version)
    if total <= 3072:
        ram = 768 if old else 1024
    elif total <= 4608:
        ram = 1024 if old else 1536
    elif total <= 8704:
        ram = 1536 if old else 2560
    elif total <= 16896:
        ram = 2048 if old else 4096
    else:
        ram = 3072 if old else 6144
    return ram


def is_old_version(v):
    try:
        parts = [int(x) for x in v.split(".")[:2]]
        return parts[0] == 1 and parts[1] <= 12
    except Exception:
        return False


def major_version(v):
    """'1.8.9' -> 1, '26.4.1' -> 26 (Mojang numeroteaza dupa an din 2026)."""
    try:
        return int(v.split(".")[0])
    except Exception:
        return 1


def jvm_args(ram_mb, mc_version):
    cores = os.cpu_count() or 2
    args = [f"-Xms{ram_mb}M", f"-Xmx{ram_mb}M"]
    if ram_mb <= 1024 or cores <= 2:
        # PC foarte slab: GC simplu, overhead minim de CPU
        args += ["-XX:+UseSerialGC", "-XX:+DisableExplicitGC", "-XX:+UseCompressedOops"]
    else:
        args += ["-XX:+UseG1GC", "-XX:+ParallelRefProcEnabled", "-XX:MaxGCPauseMillis=130",
                 "-XX:+UnlockExperimentalVMOptions", "-XX:+DisableExplicitGC",
                 "-XX:G1NewSizePercent=30", "-XX:G1MaxNewSizePercent=40",
                 "-XX:G1HeapRegionSize=8M", "-XX:G1ReservePercent=20",
                 "-XX:G1HeapWastePercent=5", "-XX:G1MixedGCCountTarget=4",
                 "-XX:InitiatingHeapOccupancyPercent=15", "-XX:G1MixedGCLiveThresholdPercent=90",
                 "-XX:SurvivorRatio=32", "-XX:+PerfDisableSharedMem", "-XX:MaxTenuringThreshold=1",
                 f"-XX:ParallelGCThreads={max(1, cores - 1)}", f"-XX:ConcGCThreads={max(1, cores // 4)}"]
    if major_version(mc_version) >= 26:
        # Minecraft 26.x ruleaza pe Java 25: obiecte mai mici in memorie = mai putin RAM folosit
        args.append("-XX:+UseCompactObjectHeaders")
    args += ["-Dfml.ignorePatchDiscrepancies=true", "-Dfml.ignoreInvalidMinecraftCertificates=true",
             "-Dsun.rmi.dgc.server.gcInterval=2147483646", "-Djava.net.preferIPv4Stack=true",
             "-Dfile.encoding=UTF-8"]
    return args


def low_end_options(mc_version):
    old = is_old_version(mc_version)
    o = {
        "renderDistance": "6", "maxFps": "120", "enableVsync": "false", "ao": "0" if old else "false",
        "mipmapLevels": "0", "entityShadows": "false", "particles": "2", "fboEnable": "true",
        "renderClouds": "false" if old else '"false"', "bobView": "false", "pauseOnLostFocus": "true",
        "showSubtitles": "false", "biomeBlendRadius": "0", "entityDistanceScaling": "0.5",
        "simulationDistance": "5", "graphicsMode": "0", "prioritizeChunkUpdates": "0",
        "fullscreen": "false",
    }
    if old:
        o.update({"fancyGraphics": "false", "useVbo": "true", "anaglyph3d": "false"})
        for k in ("biomeBlendRadius", "entityDistanceScaling", "simulationDistance",
                  "graphicsMode", "prioritizeChunkUpdates", "showSubtitles"):
            o.pop(k, None)
    return o


def apply_options(game_dir, opts):
    f = Path(game_dir) / "options.txt"
    lines, seen = [], set()
    if f.exists():
        for line in f.read_text(encoding="utf-8", errors="ignore").splitlines():
            k = line.split(":", 1)[0]
            if k in opts:
                lines.append(f"{k}:{opts[k]}"); seen.add(k)
            else:
                lines.append(line)
    for k, v in opts.items():
        if k not in seen:
            lines.append(f"{k}:{v}")
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")


def http_json(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def download(url, dest):
    req = urllib.request.Request(url, headers=UA)
    tmp = Path(str(dest) + ".part")
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        while chunk := r.read(65536):
            f.write(chunk)
    tmp.replace(dest)


def load_cfg():
    try:
        return json.loads(CFG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_cfg(cfg):
    HOME.mkdir(parents=True, exist_ok=True)
    CFG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

# ---------------------------------------------------------------- login Microsoft

class _AuthHandler(BaseHTTPRequestHandler):
    result = None

    def do_GET(self):
        _AuthHandler.result = f"{REDIRECT_URI}{self.path}"
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write("<h2>Autentificare reusita. Poti inchide fereastra si reveni in LiteLaunch.</h2>".encode())

    def log_message(self, *a):
        pass


def microsoft_login(client_id, log):
    url, state, verifier = mll.microsoft_account.get_secure_login_data(client_id, REDIRECT_URI)
    _AuthHandler.result = None
    srv = HTTPServer(("localhost", REDIRECT_PORT), _AuthHandler)
    srv.timeout = 1
    webbrowser.open(url)
    log("S-a deschis browserul pentru login Microsoft...")
    deadline = time.time() + 300
    while _AuthHandler.result is None and time.time() < deadline:
        srv.handle_request()
    srv.server_close()
    if not _AuthHandler.result:
        raise RuntimeError("Login expirat (5 minute).")
    code = mll.microsoft_account.parse_auth_code_url(_AuthHandler.result, state)
    return mll.microsoft_account.complete_login(client_id, None, REDIRECT_URI, code, verifier)


def microsoft_refresh(client_id, refresh_token):
    return mll.microsoft_account.complete_refresh(client_id, None, REDIRECT_URI, refresh_token)

# ---------------------------------------------------------------- moduri (Modrinth)

def modrinth_install(slugs, loader, mc_version, mods_dir, log):
    mods_dir.mkdir(parents=True, exist_ok=True)
    done, todo = set(), list(slugs)
    while todo:
        slug = todo.pop(0)
        if slug in done:
            continue
        done.add(slug)
        q = urllib.parse.urlencode({"loaders": json.dumps([loader]), "game_versions": json.dumps([mc_version])})
        try:
            versions = http_json(f"https://api.modrinth.com/v2/project/{slug}/version?{q}")
        except Exception:
            log(f"  - {slug}: nu exista pe Modrinth, sarit"); continue
        if not versions:
            log(f"  - {slug}: nu are versiune pentru {loader} {mc_version}, sarit"); continue
        v = versions[0]
        f = next((x for x in v["files"] if x.get("primary")), v["files"][0])
        dest = mods_dir / f["filename"]
        if not dest.exists():
            # sterge versiunile vechi ale aceluiasi mod
            for old in mods_dir.glob(f"{slug}*.jar"):
                old.unlink(missing_ok=True)
            download(f["url"], dest)
            log(f"  + {f['filename']}")
        else:
            log(f"  = {f['filename']} (deja instalat)")
        for d in v.get("dependencies", []):
            if d.get("dependency_type") == "required" and d.get("project_id"):
                todo.append(d["project_id"])

# ---------------------------------------------------------------- instalare + pornire

def java_for(version_id):
    try:
        data = json.loads((MC_DIR / "versions" / version_id / f"{version_id}.json").read_text(encoding="utf-8"))
        comp = data.get("javaVersion", {}).get("component", "jre-legacy")
        return mll.runtime.get_executable_path(comp, str(MC_DIR))
    except Exception:
        return None


def install_and_build(mc_version, loader, cb, log):
    log(f"Instalez Minecraft {mc_version}...")
    mll.install.install_minecraft_version(mc_version, str(MC_DIR), callback=cb)
    java = java_for(mc_version)
    if loader == "fabric":
        log("Instalez Fabric...")
        lv = mll.fabric.get_latest_loader_version()
        mll.fabric.install_fabric(mc_version, str(MC_DIR), loader_version=lv, callback=cb, java=java)
        return f"fabric-loader-{lv}-{mc_version}"
    if loader == "forge":
        fv = mll.forge.find_forge_version(mc_version)
        if not fv:
            raise RuntimeError(f"Nu exista Forge pentru {mc_version}.")
        installed = mll.forge.forge_to_installed_version(fv)
        if not (MC_DIR / "versions" / installed).exists():
            log(f"Instalez Forge {fv}...")
            mll.forge.install_forge_version(fv, str(MC_DIR), callback=cb, java=java)
        return installed
    return mc_version

# ---------------------------------------------------------------- interfata

BG, PANEL, INK, MUTED, ACC = "#16191d", "#1f242a", "#e8ebef", "#8a939e", "#3fae5a"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        HOME.mkdir(parents=True, exist_ok=True)
        self.cfg = load_cfg()
        self.q = queue.Queue()
        self.busy = False
        self.title(f"{APP} {VERSION}")
        self.geometry("720x560")
        self.minsize(620, 480)
        self.configure(bg=BG)
        self._style()
        self._build()
        self.after(100, self._pump)
        threading.Thread(target=self._load_versions, daemon=True).start()
        if self.cfg.get("account"):
            threading.Thread(target=self._refresh_login, daemon=True).start()

    # ---- stil
    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=INK, fieldbackground=PANEL, font=("Segoe UI", 10))
        s.configure("TFrame", background=BG)
        s.configure("Card.TFrame", background=PANEL)
        s.configure("TLabel", background=BG, foreground=INK)
        s.configure("Card.TLabel", background=PANEL, foreground=INK)
        s.configure("Muted.TLabel", background=PANEL, foreground=MUTED, font=("Segoe UI", 9))
        s.configure("Title.TLabel", background=BG, foreground=INK, font=("Segoe UI Semibold", 20))
        s.configure("TCheckbutton", background=PANEL, foreground=INK)
        s.map("TCheckbutton", background=[("active", PANEL)])
        s.configure("TRadiobutton", background=PANEL, foreground=INK)
        s.map("TRadiobutton", background=[("active", PANEL)])
        s.configure("TButton", background=PANEL, foreground=INK, padding=8, borderwidth=0)
        s.map("TButton", background=[("active", "#2b323a")])
        s.configure("Play.TButton", background=ACC, foreground="white", font=("Segoe UI Semibold", 14), padding=12)
        s.map("Play.TButton", background=[("active", "#359a4d"), ("disabled", "#2c4a33")])
        s.configure("TCombobox", fieldbackground=PANEL, background=PANEL, foreground=INK, arrowcolor=INK)
        s.configure("Horizontal.TProgressbar", background=ACC, troughcolor=PANEL, borderwidth=0)

    def _build(self):
        top = ttk.Frame(self, padding=(18, 14, 18, 6)); top.pack(fill="x")
        ttk.Label(top, text=APP, style="Title.TLabel").pack(side="left")
        self.acc_lbl = ttk.Label(top, text="Neconectat", foreground=MUTED)
        self.acc_lbl.pack(side="right")

        card = ttk.Frame(self, style="Card.TFrame", padding=16); card.pack(fill="x", padx=18, pady=6)
        card.columnconfigure(1, weight=1)

        ttk.Label(card, text="Cont", style="Card.TLabel").grid(row=0, column=0, sticky="w", pady=4)
        accrow = ttk.Frame(card, style="Card.TFrame"); accrow.grid(row=0, column=1, sticky="ew")
        self.login_btn = ttk.Button(accrow, text="Login Microsoft", command=self.on_login)
        self.login_btn.pack(side="left")
        ttk.Button(accrow, text="Logout", command=self.on_logout).pack(side="left", padx=6)
        if not CLIENT_ID:
            ttk.Button(accrow, text="Client ID...", command=self.on_client_id).pack(side="left")

        ttk.Label(card, text="Versiune", style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=4)
        vrow = ttk.Frame(card, style="Card.TFrame"); vrow.grid(row=1, column=1, sticky="ew")
        self.ver = tk.StringVar(value=self.cfg.get("version", "1.8.9"))
        self.ver_box = ttk.Combobox(vrow, textvariable=self.ver, width=16, state="readonly")
        self.ver_box.pack(side="left")
        self.ver_box.bind("<<ComboboxSelected>>", lambda e: self._update_ram_label())
        self.snap = tk.BooleanVar(value=False)
        ttk.Checkbutton(vrow, text="Arata snapshot-uri", variable=self.snap,
                        command=lambda: threading.Thread(target=self._load_versions, daemon=True).start()
                        ).pack(side="left", padx=10)

        ttk.Label(card, text="Loader", style="Card.TLabel").grid(row=2, column=0, sticky="w", pady=4)
        lrow = ttk.Frame(card, style="Card.TFrame"); lrow.grid(row=2, column=1, sticky="w")
        self.loader = tk.StringVar(value=self.cfg.get("loader", "forge"))
        for txt, val in (("Vanilla", "vanilla"), ("Fabric", "fabric"), ("Forge", "forge")):
            ttk.Radiobutton(lrow, text=txt, value=val, variable=self.loader).pack(side="left", padx=(0, 12))

        ttk.Label(card, text="RAM (MB)", style="Card.TLabel").grid(row=3, column=0, sticky="w", pady=4)
        rrow = ttk.Frame(card, style="Card.TFrame"); rrow.grid(row=3, column=1, sticky="w")
        self.ram_auto = tk.BooleanVar(value=self.cfg.get("ram_auto", True))
        ttk.Checkbutton(rrow, text="Automat", variable=self.ram_auto, command=self._update_ram_label).pack(side="left")
        self.ram = tk.IntVar(value=self.cfg.get("ram", 1536))
        self.ram_spin = ttk.Spinbox(rrow, from_=512, to=16384, increment=256, textvariable=self.ram, width=7)
        self.ram_spin.pack(side="left", padx=8)
        self.ram_info = ttk.Label(rrow, text="", style="Muted.TLabel"); self.ram_info.pack(side="left")

        opts = ttk.Frame(card, style="Card.TFrame"); opts.grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self.perf_mods = tk.BooleanVar(value=self.cfg.get("perf_mods", True))
        self.low_gfx = tk.BooleanVar(value=self.cfg.get("low_gfx", True))
        self.close_on_play = tk.BooleanVar(value=self.cfg.get("close_on_play", True))
        ttk.Checkbutton(opts, text="Moduri de performanta (Modrinth)", variable=self.perf_mods).pack(anchor="w")
        ttk.Checkbutton(opts, text="Preset grafica pentru PC slab", variable=self.low_gfx).pack(anchor="w")
        ttk.Checkbutton(opts, text="Inchide launcherul cand porneste jocul (elibereaza RAM)",
                        variable=self.close_on_play).pack(anchor="w")

        btns = ttk.Frame(self, padding=(18, 8)); btns.pack(fill="x")
        self.play_btn = ttk.Button(btns, text="JOACA", style="Play.TButton", command=self.on_play)
        self.play_btn.pack(side="left", fill="x", expand=True)
        ttk.Button(btns, text="Folder instanta", command=self.on_open_folder).pack(side="left", padx=(8, 0))

        self.prog = ttk.Progressbar(self, mode="determinate"); self.prog.pack(fill="x", padx=18)
        self.status = ttk.Label(self, text="", foreground=MUTED); self.status.pack(fill="x", padx=18, pady=(4, 0))

        self.logbox = tk.Text(self, height=8, bg=PANEL, fg=INK, insertbackground=INK, relief="flat",
                              font=("Consolas", 9), wrap="word")
        self.logbox.pack(fill="both", expand=True, padx=18, pady=(6, 14))
        self._update_ram_label()
        self._show_account()

    # ---- thread-safe UI
    def ui(self, fn, *a):
        self.q.put((fn, a))

    def _pump(self):
        try:
            while True:
                fn, a = self.q.get_nowait(); fn(*a)
        except queue.Empty:
            pass
        self.after(100, self._pump)

    def log(self, msg):
        def w():
            self.logbox.insert("end", msg + "\n"); self.logbox.see("end")
        self.ui(w)

    def set_status(self, msg):
        self.ui(lambda: self.status.config(text=msg))

    def _cb(self):
        mx = {"v": 1}
        return {
            "setStatus": lambda t: self.set_status(t),
            "setMax": lambda m: (mx.__setitem__("v", max(1, m)), self.ui(lambda: self.prog.config(maximum=mx["v"], value=0))),
            "setProgress": lambda p: self.ui(lambda: self.prog.config(value=p)),
        }

    # ---- versiuni
    def _load_versions(self):
        try:
            vs = mll.utils.get_version_list()
            types = ("release", "snapshot") if self.snap.get() else ("release",)
            ids = [v["id"] for v in vs if v["type"] in types]
            self.ui(lambda: self.ver_box.config(values=ids))
        except Exception as e:
            self.log(f"Nu pot incarca lista de versiuni: {e}")

    def _update_ram_label(self):
        total = total_ram_mb()
        if self.ram_auto.get():
            self.ram.set(auto_ram_mb(self.ver.get()))
            self.ram_spin.state(["disabled"])
        else:
            self.ram_spin.state(["!disabled"])
        self.ram_info.config(text=f"PC: {total} MB, {os.cpu_count()} nuclee")

    # ---- cont
    def _show_account(self):
        a = self.cfg.get("account")
        self.acc_lbl.config(text=f"Conectat: {a['name']}" if a else "Neconectat",
                            foreground=ACC if a else MUTED)

    def on_client_id(self):
        win = tk.Toplevel(self); win.title("Azure Client ID"); win.configure(bg=BG); win.resizable(False, False)
        ttk.Label(win, text="Application (client) ID din Azure (vezi CITESTE.txt):").pack(padx=14, pady=(14, 4), anchor="w")
        v = tk.StringVar(value=self.cfg.get("client_id", ""))
        e = ttk.Entry(win, textvariable=v, width=44); e.pack(padx=14); e.focus()

        def ok():
            self.cfg["client_id"] = v.get().strip(); save_cfg(self.cfg); win.destroy()
        ttk.Button(win, text="Salveaza", command=ok).pack(pady=12)

    def on_login(self):
        cid = CLIENT_ID or self.cfg.get("client_id")
        if not cid:
            self.on_client_id(); return

        def work():
            try:
                acc = microsoft_login(cid, self.log)
                self.cfg["account"] = {"name": acc["name"], "id": acc["id"],
                                       "access_token": acc["access_token"],
                                       "refresh_token": acc.get("refresh_token")}
                save_cfg(self.cfg); self.ui(self._show_account); self.log(f"Conectat ca {acc['name']}.")
            except Exception as e:
                self.log(f"Login esuat: {e}")
        threading.Thread(target=work, daemon=True).start()

    def _refresh_login(self):
        a, cid = self.cfg.get("account"), CLIENT_ID or self.cfg.get("client_id")
        if not (a and cid and a.get("refresh_token")):
            return False
        try:
            acc = microsoft_refresh(cid, a["refresh_token"])
            a.update(name=acc["name"], id=acc["id"], access_token=acc["access_token"],
                     refresh_token=acc.get("refresh_token", a["refresh_token"]))
            save_cfg(self.cfg); self.ui(self._show_account)
            return True
        except Exception as e:
            self.log(f"Sesiunea a expirat, fa login din nou ({e}).")
            return False

    def on_logout(self):
        self.cfg.pop("account", None); save_cfg(self.cfg); self._show_account()

    # ---- joc
    def instance_dir(self):
        return INST_DIR / f"{self.ver.get()}-{self.loader.get()}"

    def on_open_folder(self):
        d = self.instance_dir(); d.mkdir(parents=True, exist_ok=True)
        if platform.system() == "Windows":
            os.startfile(d)
        elif platform.system() == "Darwin":
            subprocess.Popen(["open", d])
        else:
            subprocess.Popen(["xdg-open", d])

    def on_play(self):
        if self.busy:
            return
        if not self.cfg.get("account"):
            messagebox.showinfo(APP, "Fa mai intai login cu contul Microsoft care are Minecraft."); return
        if not self.ver.get():
            return
        for k in ("perf_mods", "low_gfx", "close_on_play", "ram_auto"):
            self.cfg[k] = getattr(self, k).get()
        self.cfg.update(version=self.ver.get(), loader=self.loader.get(), ram=self.ram.get())
        save_cfg(self.cfg)
        self.busy = True; self.play_btn.state(["disabled"])
        threading.Thread(target=self._play, daemon=True).start()

    def _play(self):
        try:
            mc, loader = self.ver.get(), self.loader.get()
            gdir = self.instance_dir(); gdir.mkdir(parents=True, exist_ok=True)
            if not self._refresh_login():
                raise RuntimeError("Nu am un token valid. Fa login din nou.")
            vid = install_and_build(mc, loader, self._cb(), self.log)

            if loader != "vanilla" and self.perf_mods.get():
                self.set_status("Instalez moduri de performanta...")
                self.log("Moduri de performanta:")
                modrinth_install(PERF_MODS[loader], loader, mc, gdir / "mods", self.log)
                if mc == "1.8.9" and loader == "forge":
                    self.log("Sfat: pentru 1.8.9 pune si OptiFine (optifine.net) manual in folderul mods.")

            first = not (gdir / "options.txt").exists()
            if self.low_gfx.get():
                apply_options(gdir, low_end_options(mc))
                self.log("Preset grafica PC slab aplicat." if first else "Preset grafica reaplicat.")

            a = self.cfg["account"]
            options = {
                "username": a["name"], "uuid": a["id"], "token": a["access_token"],
                "jvmArguments": jvm_args(self.ram.get(), mc),
                "gameDirectory": str(gdir), "launcherName": APP, "launcherVersion": VERSION,
            }
            cmd = mll.command.get_minecraft_command(vid, str(MC_DIR), options)
            self.set_status("Pornesc jocul...")
            self.log(f"RAM: {self.ram.get()} MB | Java: {cmd[0]}")
            flags = 0
            if platform.system() == "Windows":
                flags = 0x00008000 | 0x08000000  # ABOVE_NORMAL_PRIORITY + fara consola
            subprocess.Popen(cmd, cwd=str(gdir), creationflags=flags)
            if self.close_on_play.get():
                self.ui(self.destroy); return
            self.set_status("Jocul a pornit.")
        except Exception as e:
            self.log(f"EROARE: {e}"); self.set_status("Eroare - vezi jurnalul.")
        finally:
            self.busy = False
            self.ui(lambda: self.play_btn.winfo_exists() and self.play_btn.state(["!disabled"]))


if __name__ == "__main__":
    App().mainloop()
