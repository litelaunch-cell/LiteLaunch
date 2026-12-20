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
  - Gratuit: versiunile de PvP complet optimizate + Hotwire; restul versiunilor pornite simplu
  - Plus: profil optimizat pentru orice versiune, evenimente de sezon, garderoba completa etc.
  - Tab Moduri: cautare si instalare din Modrinth
  - Tab Evenimente: versiunile de 1 aprilie de la Mojang + evenimente de sezon (Plus)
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
VERSION = "1.2"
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
               "modernfix", "krypton", "dynamic-fps", "lazydfu", "memoryleakfix",
               # Hotwire: pornesti/opresti/adaugi moduri in timp ce joci (tasta H sau /hotwire)
               "irenehotwire"],
    "forge": ["patcher", "embeddium", "ferrite-core", "entityculling", "modernfix",
              "immediatelyfast", "memoryleakfix", "saturn"],
}

# ---------------------------------------------------------------- Gratuit / Plus
SITE = "https://csaszardominicalexandru-cell.github.io/LiteLaunch/"
# Server de licente Plus. Gol = Plus nu e lansat inca (toate functiile Plus apar blocate).
PLUS_API = ""
PRICE = "14,99 € o singura data  ·  ai Plus pentru totdeauna"
# Server online 24/7: link de afiliat la o firma de hosting (comision pentru tine la fiecare server cumparat).
# Gol = butonul arata "in curand". Pune aici linkul tau de afiliat dupa ce te inscrii in program.
HOSTING_URL = ""
SERVERS_DIR = HOME / "servers"
# Versiunile de PvP: complet optimizate in varianta gratuita. Orice versiune mai noua de 26.3 intra automat.
PVP_FIXED = {"1.8.9", "1.21.11", "26.2", "26.3"}
PLUS_PERKS = [
    "Profil complet optimizat pentru orice versiune facuta vreodata",
    "Garderoba completa, cu toate cosmeticele noi care apar",
    "Evenimente de sezon: Craciun, Halloween, 1 aprilie, cu cosmetice limitate",
    "Backup automat al lumilor in cloud",
    "Mai multe conturi Microsoft, schimbare dintr-un click",
    "Profiluri de moduri salvate si partajate prin link",
    "Preset Ultra de performanta + contor FPS",
    "Teme pentru launcher",
    "Insigna Plus vizibila altor jucatori LiteLaunch",
]


def ver_key(v):
    try:
        return tuple(int(x) for x in v.split("."))
    except Exception:
        return None


def is_pvp(v):
    k = ver_key(v)
    return v in PVP_FIXED or (k is not None and k > (26, 3))


def is_april_fools(v):
    """Versiunile de 1 aprilie publicate de Mojang (apar in lista oficiala ca snapshot-uri)."""
    import re
    vid, t = v.get("id", ""), v.get("releaseTime")
    if vid == "15w14a":
        return True
    try:
        md = (t.month, t.day) if hasattr(t, "month") else tuple(int(x) for x in str(t)[5:10].split("-"))
    except Exception:
        return False
    if md not in ((3, 31), (4, 1), (4, 2)):
        return False
    return not re.fullmatch(r"\d\dw\d\d[a-z]|.*-(pre|rc)\d*|[\d.]+", vid)


def lan_ip():
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def check_plus(cfg):
    if not PLUS_API or not cfg.get("plus_key"):
        return False
    try:
        req = urllib.request.Request(PLUS_API, data=json.dumps({"key": cfg["plus_key"]}).encode(),
                                     headers={**UA, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return bool(json.load(r).get("active"))
    except Exception:
        return False


def modrinth_search(query, loader, mc_version):
    facets = [["project_type:mod"], [f"categories:{loader}"], [f"versions:{mc_version}"]]
    q = urllib.parse.urlencode({"query": query, "limit": 30, "index": "relevance", "facets": json.dumps(facets)})
    return http_json(f"https://api.modrinth.com/v2/search?{q}").get("hits", [])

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

BG, PANEL, INK, MUTED, ACC, GOLD = "#16191d", "#1f242a", "#e8ebef", "#8a939e", "#3fae5a", "#ffd23f"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        HOME.mkdir(parents=True, exist_ok=True)
        self.cfg = load_cfg()
        self.q = queue.Queue()
        self.busy = False
        self.plus = False
        self.versions = []      # lista completa de la Mojang
        self.hits = []          # rezultate cautare moduri
        self.title(f"{APP} {VERSION}")
        self.geometry("780x640")
        self.minsize(660, 540)
        self.configure(bg=BG)
        self._style()
        self._build()
        self.after(100, self._pump)
        threading.Thread(target=self._load_versions, daemon=True).start()
        threading.Thread(target=self._check_plus, daemon=True).start()
        if self.cfg.get("account"):
            threading.Thread(target=self._refresh_login, daemon=True).start()

    # ---- stil
    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=INK, fieldbackground=PANEL, font=("Segoe UI", 10))
        for n in ("TFrame", "TLabel"):
            s.configure(n, background=BG, foreground=INK)
        s.configure("Card.TFrame", background=PANEL)
        s.configure("Card.TLabel", background=PANEL, foreground=INK)
        s.configure("Muted.TLabel", background=PANEL, foreground=MUTED, font=("Segoe UI", 9))
        s.configure("Gold.TLabel", background=PANEL, foreground=GOLD, font=("Segoe UI Semibold", 10))
        s.configure("Title.TLabel", background=BG, foreground=INK, font=("Segoe UI Semibold", 20))
        s.configure("H.TLabel", background=PANEL, foreground=INK, font=("Segoe UI Semibold", 13))
        for n in ("TCheckbutton", "TRadiobutton"):
            s.configure(n, background=PANEL, foreground=INK)
            s.map(n, background=[("active", PANEL)])
        s.configure("TButton", background=PANEL, foreground=INK, padding=8, borderwidth=0)
        s.map("TButton", background=[("active", "#2b323a")])
        s.configure("Play.TButton", background=ACC, foreground="white", font=("Segoe UI Semibold", 14), padding=12)
        s.map("Play.TButton", background=[("active", "#359a4d"), ("disabled", "#2c4a33")])
        s.configure("Plus.TButton", background=GOLD, foreground="#1a1400", font=("Segoe UI Semibold", 11), padding=10)
        s.map("Plus.TButton", background=[("active", "#e6bd2f")])
        s.configure("TNotebook", background=BG, borderwidth=0)
        s.configure("TNotebook.Tab", background=BG, foreground=MUTED, padding=(14, 8), font=("Segoe UI Semibold", 10))
        s.map("TNotebook.Tab", background=[("selected", PANEL)], foreground=[("selected", INK)])
        s.configure("Horizontal.TProgressbar", background=ACC, troughcolor=PANEL, borderwidth=0)

    def _lb(self, parent, h=10):
        return tk.Listbox(parent, height=h, bg=PANEL, fg=INK, selectbackground=ACC, relief="flat",
                          highlightthickness=0, font=("Segoe UI", 10), activestyle="none")

    def _build(self):
        top = ttk.Frame(self, padding=(18, 14, 18, 6)); top.pack(fill="x")
        ttk.Label(top, text=APP, style="Title.TLabel").pack(side="left")
        self.badge = ttk.Label(top, text="GRATUIT", foreground=MUTED, font=("Segoe UI Semibold", 9))
        self.badge.pack(side="left", padx=10, pady=(8, 0))
        self.acc_lbl = ttk.Label(top, text="Neconectat", foreground=MUTED)
        self.acc_lbl.pack(side="right")

        self.nb = ttk.Notebook(self); self.nb.pack(fill="x", padx=18)
        self._tab_play(); self._tab_mods(); self._tab_server(); self._tab_events(); self._tab_plus()

        self.prog = ttk.Progressbar(self, mode="determinate"); self.prog.pack(fill="x", padx=18, pady=(10, 0))
        self.status = ttk.Label(self, text="", foreground=MUTED); self.status.pack(fill="x", padx=18, pady=(4, 0))
        self.logbox = tk.Text(self, height=7, bg=PANEL, fg=INK, insertbackground=INK, relief="flat",
                              font=("Consolas", 9), wrap="word")
        self.logbox.pack(fill="both", expand=True, padx=18, pady=(6, 14))
        self._update_ram_label()
        self._show_account()

    # ---- tab Joaca
    def _tab_play(self):
        card = ttk.Frame(self.nb, style="Card.TFrame", padding=16); self.nb.add(card, text="Joacă")
        card.columnconfigure(1, weight=1)

        ttk.Label(card, text="Cont", style="Card.TLabel").grid(row=0, column=0, sticky="w", pady=4)
        accrow = ttk.Frame(card, style="Card.TFrame"); accrow.grid(row=0, column=1, sticky="ew")
        ttk.Button(accrow, text="Login Microsoft", command=self.on_login).pack(side="left")
        ttk.Button(accrow, text="Logout", command=self.on_logout).pack(side="left", padx=6)
        if not CLIENT_ID:
            ttk.Button(accrow, text="Client ID...", command=self.on_client_id).pack(side="left")

        ttk.Label(card, text="Versiune", style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=4)
        vrow = ttk.Frame(card, style="Card.TFrame"); vrow.grid(row=1, column=1, sticky="ew")
        self.ver = tk.StringVar(value=self.cfg.get("version", "1.8.9"))
        self.ver_box = ttk.Combobox(vrow, textvariable=self.ver, width=18, state="readonly")
        self.ver_box.pack(side="left")
        self.ver_box.bind("<<ComboboxSelected>>", lambda e: self._on_version())
        self.show_all = tk.BooleanVar(value=False)
        self.snap = tk.BooleanVar(value=False)
        ttk.Checkbutton(vrow, text="Toate versiunile", variable=self.show_all, command=self._fill_versions).pack(side="left", padx=10)
        ttk.Checkbutton(vrow, text="Snapshot-uri", variable=self.snap, command=self._fill_versions).pack(side="left")

        self.tier_lbl = ttk.Label(card, text="", style="Muted.TLabel")
        self.tier_lbl.grid(row=2, column=1, sticky="w")

        ttk.Label(card, text="Loader", style="Card.TLabel").grid(row=3, column=0, sticky="w", pady=4)
        lrow = ttk.Frame(card, style="Card.TFrame"); lrow.grid(row=3, column=1, sticky="w")
        self.loader = tk.StringVar(value=self.cfg.get("loader", "forge"))
        for txt, val in (("Vanilla", "vanilla"), ("Fabric", "fabric"), ("Forge", "forge")):
            ttk.Radiobutton(lrow, text=txt, value=val, variable=self.loader).pack(side="left", padx=(0, 12))

        ttk.Label(card, text="RAM (MB)", style="Card.TLabel").grid(row=4, column=0, sticky="w", pady=4)
        rrow = ttk.Frame(card, style="Card.TFrame"); rrow.grid(row=4, column=1, sticky="w")
        self.ram_auto = tk.BooleanVar(value=self.cfg.get("ram_auto", True))
        ttk.Checkbutton(rrow, text="Automat", variable=self.ram_auto, command=self._update_ram_label).pack(side="left")
        self.ram = tk.IntVar(value=self.cfg.get("ram", 1536))
        self.ram_spin = ttk.Spinbox(rrow, from_=512, to=16384, increment=256, textvariable=self.ram, width=7)
        self.ram_spin.pack(side="left", padx=8)
        self.ram_info = ttk.Label(rrow, text="", style="Muted.TLabel"); self.ram_info.pack(side="left")

        opts = ttk.Frame(card, style="Card.TFrame"); opts.grid(row=5, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self.perf_mods = tk.BooleanVar(value=self.cfg.get("perf_mods", True))
        self.low_gfx = tk.BooleanVar(value=self.cfg.get("low_gfx", True))
        self.close_on_play = tk.BooleanVar(value=self.cfg.get("close_on_play", False))
        ttk.Checkbutton(opts, text="Pachet de optimizare + Hotwire (moduri în timp ce joci, tasta H)", variable=self.perf_mods).pack(anchor="w")
        ttk.Checkbutton(opts, text="Preset grafică pentru PC slab", variable=self.low_gfx).pack(anchor="w")
        ttk.Checkbutton(opts, text="Închide launcherul când pornește jocul (eliberează RAM)", variable=self.close_on_play).pack(anchor="w")

        btns = ttk.Frame(card, style="Card.TFrame"); btns.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        self.play_btn = ttk.Button(btns, text="JOACĂ", style="Play.TButton", command=self.on_play)
        self.play_btn.pack(side="left", fill="x", expand=True)
        ttk.Button(btns, text="Folder", command=self.on_open_folder).pack(side="left", padx=(8, 0))

    # ---- tab Moduri
    def _tab_mods(self):
        f = ttk.Frame(self.nb, style="Card.TFrame", padding=16); self.nb.add(f, text="Moduri")
        row = ttk.Frame(f, style="Card.TFrame"); row.pack(fill="x")
        self.mod_q = tk.StringVar()
        e = ttk.Entry(row, textvariable=self.mod_q); e.pack(side="left", fill="x", expand=True)
        e.bind("<Return>", lambda _e: self.on_mod_search())
        ttk.Button(row, text="Caută pe Modrinth", command=self.on_mod_search).pack(side="left", padx=(8, 0))
        self.mod_info = ttk.Label(f, text="Caută moduri pentru versiunea și loaderul din tab-ul Joacă.", style="Muted.TLabel")
        self.mod_info.pack(anchor="w", pady=(8, 4))
        self.mod_list = self._lb(f, 9); self.mod_list.pack(fill="x")
        self.mod_list.bind("<<ListboxSelect>>", lambda _e: self._mod_selected())
        self.mod_desc = ttk.Label(f, text="", style="Card.TLabel", wraplength=640, justify="left")
        self.mod_desc.pack(anchor="w", pady=6)
        ttk.Button(f, text="Instalează în profilul curent", command=self.on_mod_install).pack(anchor="w")
        ttk.Label(f, text="Pe Fabric 1.21.1+ și 26.x poți adăuga moduri și din joc: apasă H (Hotwire).",
                  style="Muted.TLabel").pack(anchor="w", pady=(8, 0))

    # ---- tab Server
    def _tab_server(self):
        f = ttk.Frame(self.nb, style="Card.TFrame", padding=16); self.nb.add(f, text="Server")
        ttk.Label(f, text="Server pe PC-ul tău (gratuit)", style="H.TLabel").pack(anchor="w")
        ttk.Label(f, text="Pornește un server oficial Minecraft pe versiunea din tab-ul Joacă. Prietenii din aceeași rețea intră cu IP-ul de mai jos.",
                  style="Muted.TLabel", wraplength=680, justify="left").pack(anchor="w", pady=(0, 6))
        row = ttk.Frame(f, style="Card.TFrame"); row.pack(fill="x")
        ttk.Label(row, text="Jucători max.", style="Card.TLabel").pack(side="left")
        self.srv_players = tk.IntVar(value=8)
        ttk.Spinbox(row, from_=2, to=50, textvariable=self.srv_players, width=4).pack(side="left", padx=(6, 16))
        ttk.Label(row, text="RAM server (MB)", style="Card.TLabel").pack(side="left")
        self.srv_ram = tk.IntVar(value=1024 if total_ram_mb() <= 4608 else 2048)
        ttk.Spinbox(row, from_=512, to=16384, increment=256, textvariable=self.srv_ram, width=6).pack(side="left", padx=6)
        self.eula = tk.BooleanVar(value=False)
        er = ttk.Frame(f, style="Card.TFrame"); er.pack(fill="x", pady=(8, 0))
        ttk.Checkbutton(er, text="Accept Minecraft EULA", variable=self.eula).pack(side="left")
        lk = ttk.Label(er, text="(citește)", foreground="#6fb3ff", style="Card.TLabel", cursor="hand2"); lk.pack(side="left", padx=4)
        lk.bind("<Button-1>", lambda _e: webbrowser.open("https://www.minecraft.net/eula"))
        br = ttk.Frame(f, style="Card.TFrame"); br.pack(fill="x", pady=(8, 0))
        self.srv_btn = ttk.Button(br, text="Pornește serverul", command=self.on_server_start); self.srv_btn.pack(side="left")
        ttk.Button(br, text="Oprește", command=self.on_server_stop).pack(side="left", padx=6)
        ttk.Button(br, text="Folder server", command=lambda: self._open(self.server_dir())).pack(side="left")
        self.srv_ip = ttk.Label(f, text="", style="Gold.TLabel"); self.srv_ip.pack(anchor="w", pady=(6, 14))
        self.srv_proc = None

        ttk.Label(f, text="Server online 24/7", style="H.TLabel").pack(anchor="w")
        ttk.Label(f, text="Merge și când PC-ul e oprit, prietenii intră de oriunde. Îl închiriezi de la partenerul nostru de hosting, cu instalare automată.",
                  style="Muted.TLabel", wraplength=680, justify="left").pack(anchor="w", pady=(0, 6))
        ttk.Button(f, text="Creează server online", style="Plus.TButton", command=self.on_hosting).pack(anchor="w")

    def server_dir(self):
        return SERVERS_DIR / self.ver.get()

    def _open(self, d):
        d.mkdir(parents=True, exist_ok=True)
        if platform.system() == "Windows":
            os.startfile(d)
        else:
            subprocess.Popen(["xdg-open" if platform.system() != "Darwin" else "open", d])

    def on_hosting(self):
        if HOSTING_URL:
            webbrowser.open(HOSTING_URL)
        else:
            messagebox.showinfo(APP, "Serverele online vin în curând.")

    def on_server_start(self):
        if self.srv_proc and self.srv_proc.poll() is None:
            return
        if not self.eula.get():
            messagebox.showinfo(APP, "Ca să pornești un server trebuie să accepți Minecraft EULA."); return
        mc = self.ver.get()

        def work():
            try:
                self.log(f"Pregătesc serverul {mc}...")
                mll.install.install_minecraft_version(mc, str(MC_DIR), callback=self._cb())
                data = json.loads((MC_DIR / "versions" / mc / f"{mc}.json").read_text(encoding="utf-8"))
                url = data.get("downloads", {}).get("server", {}).get("url")
                if not url:
                    raise RuntimeError("Versiunea asta nu are server oficial.")
                d = self.server_dir(); d.mkdir(parents=True, exist_ok=True)
                jar = d / "server.jar"
                if not jar.exists():
                    download(url, jar)
                (d / "eula.txt").write_text("# acceptat in LiteLaunch\neula=true\n", encoding="utf-8")
                props = d / "server.properties"
                if not props.exists():
                    props.write_text(f"motd=Server LiteLaunch {mc}\nmax-players={self.srv_players.get()}\n"
                                     "online-mode=true\nview-distance=6\nsimulation-distance=5\n", encoding="utf-8")
                java = java_for(mc) or "java"
                ram = self.srv_ram.get()
                cmd = [java, f"-Xms{ram}M", f"-Xmx{ram}M", "-jar", "server.jar", "nogui"]
                flags = 0x08000000 if platform.system() == "Windows" else 0
                self.srv_proc = subprocess.Popen(cmd, cwd=str(d), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                 stderr=subprocess.STDOUT, text=True, creationflags=flags)
                ip = lan_ip()
                self.ui(lambda: self.srv_ip.config(text=f"Server pornit · IP pentru prieteni: {ip}:25565"))
                for line in self.srv_proc.stdout:
                    self.log("[server] " + line.rstrip())
                self.ui(lambda: self.srv_ip.config(text="Server oprit."))
            except Exception as e:
                self.log(f"EROARE server: {e}")
        threading.Thread(target=work, daemon=True).start()

    def on_server_stop(self):
        if self.srv_proc and self.srv_proc.poll() is None:
            try:
                self.srv_proc.stdin.write("stop\n"); self.srv_proc.stdin.flush()
            except Exception:
                self.srv_proc.terminate()

    # ---- tab Evenimente
    def _tab_events(self):
        f = ttk.Frame(self.nb, style="Card.TFrame", padding=16); self.nb.add(f, text="Evenimente")
        ttk.Label(f, text="Versiunile de 1 aprilie de la Mojang", style="H.TLabel").pack(anchor="w")
        ttk.Label(f, text="Gratuite pentru toată lumea. Pornesc ca Vanilla.", style="Muted.TLabel").pack(anchor="w", pady=(0, 6))
        self.af_list = self._lb(f, 6); self.af_list.pack(fill="x")
        ttk.Button(f, text="Joacă versiunea aleasă", command=self.on_play_af).pack(anchor="w", pady=(6, 14))
        ttk.Label(f, text="Evenimente de sezon LiteLaunch", style="H.TLabel").pack(anchor="w")
        for name, desc in (("Crăciun", "căciulă de Moș, fulgi de zăpadă care cad în jurul tău, temă de iarnă"),
                           ("Halloween", "dovleac luminos, aripi de liliac, temă de noapte"),
                           ("1 aprilie", "cosmetice ciudate care apar doar o zi")):
            r = ttk.Frame(f, style="Card.TFrame"); r.pack(fill="x", pady=2)
            ttk.Label(r, text="PLUS", style="Gold.TLabel").pack(side="left")
            ttk.Label(r, text=f"  {name}: {desc}", style="Card.TLabel").pack(side="left")
        ttk.Button(f, text="Ce primești cu Plus", style="Plus.TButton",
                   command=lambda: self.nb.select(4)).pack(anchor="w", pady=(10, 0))

    # ---- tab Plus
    def _tab_plus(self):
        f = ttk.Frame(self.nb, style="Card.TFrame", padding=16); self.nb.add(f, text="★ Plus")
        cols = ttk.Frame(f, style="Card.TFrame"); cols.pack(fill="x")
        cols.columnconfigure(0, weight=1); cols.columnconfigure(1, weight=1)
        free = ttk.Frame(cols, style="Card.TFrame"); free.grid(row=0, column=0, sticky="nw", padx=(0, 16))
        ttk.Label(free, text="Gratuit", style="H.TLabel").pack(anchor="w")
        ttk.Label(free, text="0 €", style="Muted.TLabel").pack(anchor="w", pady=(0, 6))
        for t in ("Versiunile de PvP: 1.8.9, 1.21.11, 26.2, 26.3 și toate cele noi",
                  "Pachet de optimizare + Hotwire pe versiunile de PvP",
                  "Browser de moduri Modrinth",
                  "Versiunile de 1 aprilie",
                  "Toate celelalte versiuni, pornite simplu",
                  "Server pe PC-ul tău, ca să joci cu prietenii"):
            ttk.Label(free, text="✓ " + t, style="Card.TLabel", wraplength=300, justify="left").pack(anchor="w", pady=1)
        pl = ttk.Frame(cols, style="Card.TFrame"); pl.grid(row=0, column=1, sticky="nw")
        ttk.Label(pl, text="★ Plus", style="H.TLabel", foreground=GOLD).pack(anchor="w")
        ttk.Label(pl, text=PRICE, style="Gold.TLabel").pack(anchor="w", pady=(0, 6))
        ttk.Label(pl, text="✓ Tot ce are Gratuit, plus:", style="Card.TLabel").pack(anchor="w", pady=1)
        for t in PLUS_PERKS:
            ttk.Label(pl, text="★ " + t, style="Card.TLabel", wraplength=320, justify="left").pack(anchor="w", pady=1)
        act = ttk.Frame(f, style="Card.TFrame"); act.pack(fill="x", pady=(14, 0))
        ttk.Button(act, text="Vreau Plus", style="Plus.TButton", command=lambda: webbrowser.open(SITE + "#plus")).pack(side="left")
        ttk.Label(act, text="   Am deja Plus, cheie:", style="Card.TLabel").pack(side="left")
        self.key = tk.StringVar(value=self.cfg.get("plus_key", ""))
        ttk.Entry(act, textvariable=self.key, width=22).pack(side="left", padx=6)
        ttk.Button(act, text="Activează", command=self.on_activate).pack(side="left")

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

    # ---- Plus
    def _check_plus(self):
        self.plus = check_plus(self.cfg)
        self.ui(lambda: self.badge.config(text="★ PLUS" if self.plus else "GRATUIT", foreground=GOLD if self.plus else MUTED))
        self.ui(self._update_tier)

    def on_activate(self):
        self.cfg["plus_key"] = self.key.get().strip(); save_cfg(self.cfg)
        if not PLUS_API:
            messagebox.showinfo(APP, "Plus se lansează în curând. Cheia ta a fost salvată și se activează automat la lansare.")
            return
        threading.Thread(target=self._check_plus, daemon=True).start()

    def _update_tier(self):
        v = self.ver.get()
        if self.plus:
            t = "★ Plus: profil complet optimizat"
        elif is_pvp(v):
            t = "Versiune PvP: complet optimizată gratuit"
        else:
            t = "Pornește simplu. Cu ★ Plus primești profil complet optimizat și pe această versiune."
        self.tier_lbl.config(text=t)

    # ---- versiuni
    def _load_versions(self):
        try:
            self.versions = mll.utils.get_version_list()
            self.ui(self._fill_versions)
            af = [v["id"] for v in self.versions if is_april_fools(v)]
            self.ui(lambda: (self.af_list.delete(0, "end"), [self.af_list.insert("end", x) for x in af]))
        except Exception as e:
            self.log(f"Nu pot încărca lista de versiuni: {e}")

    def _fill_versions(self):
        types = ("release", "snapshot") if self.snap.get() else ("release",)
        ids = [v["id"] for v in self.versions if v["type"] in types and not is_april_fools(v)]
        if not self.show_all.get():
            ids = [i for i in ids if is_pvp(i)]
        self.ver_box.config(values=ids)
        self._update_tier()

    def _on_version(self):
        v = self.ver.get()
        # Fabric pe versiunile noi (pentru Hotwire), Forge pe cele vechi
        self.loader.set("forge" if is_old_version(v) else "fabric")
        self._update_ram_label(); self._update_tier()

    def _update_ram_label(self):
        if self.ram_auto.get():
            self.ram.set(auto_ram_mb(self.ver.get()))
            self.ram_spin.state(["disabled"])
        else:
            self.ram_spin.state(["!disabled"])
        self.ram_info.config(text=f"PC: {total_ram_mb()} MB, {os.cpu_count()} nuclee")

    # ---- moduri
    def on_mod_search(self):
        mc, loader = self.ver.get(), self.loader.get()
        if loader == "vanilla":
            self.mod_info.config(text="Alege Fabric sau Forge în tab-ul Joacă ca să poți instala moduri."); return
        self.mod_info.config(text=f"Caut pentru {mc} · {loader}...")

        def work():
            try:
                hits = modrinth_search(self.mod_q.get().strip(), loader, mc)
            except Exception as e:
                self.ui(lambda: self.mod_info.config(text=f"Eroare la căutare: {e}")); return
            self.hits = hits

            def show():
                self.mod_list.delete(0, "end")
                for x in hits:
                    self.mod_list.insert("end", f"{x['title']}   ·   {x['downloads']:,} descărcări".replace(",", "."))
                self.mod_info.config(text=f"{len(hits)} rezultate pentru {mc} · {loader}")
            self.ui(show)
        threading.Thread(target=work, daemon=True).start()

    def _mod_selected(self):
        sel = self.mod_list.curselection()
        if sel:
            self.mod_desc.config(text=self.hits[sel[0]].get("description", ""))

    def on_mod_install(self):
        sel = self.mod_list.curselection()
        if not sel:
            return
        hit, mc, loader = self.hits[sel[0]], self.ver.get(), self.loader.get()
        mods = self.instance_dir() / "mods"

        def work():
            try:
                self.log(f"Instalez {hit['title']}:")
                modrinth_install([hit["slug"]], loader, mc, mods, self.log)
                self.log("Gata. Pornește jocul (sau, dacă rulează, folosește Hotwire: tasta H).")
            except Exception as e:
                self.log(f"EROARE: {e}")
        threading.Thread(target=work, daemon=True).start()

    # ---- evenimente
    def on_play_af(self):
        sel = self.af_list.curselection()
        if not sel:
            return
        self.ver.set(self.af_list.get(sel[0])); self.loader.set("vanilla"); self.nb.select(0); self.on_play()

    # ---- cont
    def _show_account(self):
        a = self.cfg.get("account")
        self.acc_lbl.config(text=f"Conectat: {a['name']}" if a else "Neconectat", foreground=ACC if a else MUTED)

    def on_client_id(self):
        win = tk.Toplevel(self); win.title("Azure Client ID"); win.configure(bg=BG); win.resizable(False, False)
        ttk.Label(win, text="Application (client) ID din Azure (vezi CITESTE.txt):").pack(padx=14, pady=(14, 4), anchor="w")
        v = tk.StringVar(value=self.cfg.get("client_id", ""))
        e = ttk.Entry(win, textvariable=v, width=44); e.pack(padx=14); e.focus()

        def ok():
            self.cfg["client_id"] = v.get().strip(); save_cfg(self.cfg); win.destroy()
        ttk.Button(win, text="Salvează", command=ok).pack(pady=12)

    def on_login(self):
        cid = CLIENT_ID or self.cfg.get("client_id")
        if not cid:
            self.on_client_id(); return

        def work():
            try:
                acc = microsoft_login(cid, self.log)
                self.cfg["account"] = {"name": acc["name"], "id": acc["id"], "access_token": acc["access_token"],
                                       "refresh_token": acc.get("refresh_token")}
                save_cfg(self.cfg); self.ui(self._show_account); self.log(f"Conectat ca {acc['name']}.")
            except Exception as e:
                self.log(f"Login eșuat: {e}")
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
            self.log(f"Sesiunea a expirat, fă login din nou ({e}).")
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
            messagebox.showinfo(APP, "Fă mai întâi login cu contul Microsoft care are Minecraft."); return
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
                raise RuntimeError("Nu am un token valid. Fă login din nou.")
            vid = install_and_build(mc, loader, self._cb(), self.log)

            full = self.plus or is_pvp(mc)
            if loader != "vanilla" and self.perf_mods.get():
                if full:
                    self.set_status("Instalez pachetul de optimizare...")
                    self.log("Pachet de optimizare:")
                    modrinth_install(PERF_MODS[loader], loader, mc, gdir / "mods", self.log)
                    if mc == "1.8.9" and loader == "forge":
                        self.log("Sfat: pentru 1.8.9 pune și OptiFine (optifine.net) manual în folderul mods.")
                else:
                    self.log("Versiunea pornește simplu. Cu ★ Plus primește pachetul complet de optimizare.")

            if self.low_gfx.get():
                apply_options(gdir, low_end_options(mc))
                self.log("Preset grafică PC slab aplicat.")

            a = self.cfg["account"]
            options = {"username": a["name"], "uuid": a["id"], "token": a["access_token"],
                       "jvmArguments": jvm_args(self.ram.get(), mc),
                       "gameDirectory": str(gdir), "launcherName": APP, "launcherVersion": VERSION}
            cmd = mll.command.get_minecraft_command(vid, str(MC_DIR), options)
            self.set_status("Pornesc jocul...")
            self.log(f"RAM: {self.ram.get()} MB | Java: {cmd[0]}")
            flags = 0x00008000 | 0x08000000 if platform.system() == "Windows" else 0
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
    app = App()

    def _close():
        app.on_server_stop(); app.destroy()
    app.protocol("WM_DELETE_WINDOW", _close)
    app.mainloop()
