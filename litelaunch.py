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

def _fatal(msg):
    try:
        import tkinter as tk
        from tkinter import messagebox
        r = tk.Tk(); r.withdraw(); messagebox.showerror("LiteLaunch", msg)
    except Exception:
        print(msg)
    sys.exit(1)


try:
    import minecraft_launcher_lib as mll
    import webview
except ImportError as _e:
    _fatal(f"Lipseste o componenta ({_e.name}).\nRuleaza: pip install -r requirements.txt")

APP = "LiteLaunch"
VERSION = "2.1.0"  # la build pe GitHub se inlocuieste cu tag-ul release-ului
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
    # Pachet mare de optimizare. Fiecare mod se instaleaza doar daca exista pentru versiunea aleasa;
    # cele care nu exista sunt sarite automat. Am lasat deoparte modurile care se bat intre ele.
    "fabric": ["fabric-api", "sodium", "sodium-extra", "reeses-sodium-options", "indium",
               "lithium", "c2me-fabric", "ferrite-core", "modernfix", "starlight",
               "entityculling", "moreculling", "immediatelyfast", "ebe", "badoptimizations",
               "krypton", "vmp-fabric", "memoryleakfix", "lazydfu", "ksyxis", "clumps",
               "dynamic-fps", "fastquit",
               # Hotwire: pornesti/opresti/adaugi moduri in timp ce joci (tasta H sau /hotwire)
               "irenehotwire"],
    # 1.8.9 si alte versiuni vechi (Legacy Fabric): putine moduri exista, se instaleaza ce se gaseste
    "legacy-fabric": ["legacy-fabric-api"],
    "forge": ["patcher", "embeddium", "canary", "radium", "ferrite-core", "modernfix", "starlight-forge",
              "entityculling", "immediatelyfast", "memoryleakfix", "saturn", "clumps",
              "ai-improvements", "fps-reducer", "smooth-boot-reloaded"],
}

# ---------------------------------------------------------------- Gratuit / Plus
SITE = "https://litelaunch-cell.github.io/LiteLaunch/"
# Plati Plus prin Polar (polar.sh): Polar e vanzatorul oficial (se ocupa de TVA) si genereaza cheia Plus.
# Se completeaza la build din variabilele de repository POLAR_ORG_ID si CHECKOUT_URL.
POLAR_ORG_ID = ""
CHECKOUT_URL = ""
PRICE = "14,99 € o singura data  ·  ai Plus pentru totdeauna"
# Actualizari automate: verifica ultimul release de pe GitHub la fiecare pornire.
REPO = "litelaunch-cell/LiteLaunch"
LANGS = ["en", "ro", "de", "es", "fr", "it", "pt", "pl", "ru", "tr"]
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


OFFICIAL_DIR = Path(os.environ.get("APPDATA") or Path.home()) / ".minecraft"


def export_to_official(vid, gdir, jvm, mc):
    """Pune profilul LiteLaunch in launcherul oficial Minecraft (contul se verifica acolo, prin Microsoft)."""
    import shutil
    src = MC_DIR / "versions" / vid
    dst = OFFICIAL_DIR / "versions" / vid
    if not dst.exists():
        dst.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / f"{vid}.json", dst / f"{vid}.json")
        if (src / f"{vid}.jar").exists():
            shutil.copy2(src / f"{vid}.jar", dst / f"{vid}.jar")
    pf = OFFICIAL_DIR / "launcher_profiles.json"
    data = json.loads(pf.read_text(encoding="utf-8"))
    now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
    data.setdefault("profiles", {})[f"litelaunch-{vid}"] = {
        "name": f"LiteLaunch {mc}", "type": "custom", "created": now, "lastUsed": now,
        "lastVersionId": vid, "gameDir": str(gdir), "icon": "Grass",
        "javaArgs": " ".join(a for a in jvm if not a.startswith("-Dfml.ignore"))}
    pf.write_text(json.dumps(data, indent=2), encoding="utf-8")


def check_update():
    """Intoarce {version, url} daca pe GitHub e o versiune mai noua decat cea instalata."""
    try:
        rel = http_json(f"https://api.github.com/repos/{REPO}/releases/latest")
        tag = rel.get("tag_name", "").lstrip("v")
        newer = ver_key(tag) and ver_key(VERSION) and ver_key(tag) > ver_key(VERSION)
        asset = next((a["browser_download_url"] for a in rel.get("assets", []) if a["name"] == "LiteLaunch-Setup.exe"), None)
        if newer and asset:
            return {"version": tag, "url": asset}
    except Exception:
        pass
    return None


def check_plus(cfg):
    """Verifica cheia Plus direct la Polar (endpoint public, fara cheie secreta in launcher)."""
    key = (cfg.get("plus_key") or "").strip()
    if not (POLAR_ORG_ID and key):
        return False
    try:
        req = urllib.request.Request("https://api.polar.sh/v1/customer-portal/license-keys/validate",
                                     data=json.dumps({"key": key, "organization_id": POLAR_ORG_ID}).encode(),
                                     headers={**UA, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.load(r).get("status") == "granted"
    except Exception:
        return False


PTYPES = {"mod": "mods", "resourcepack": "resourcepacks", "shader": "shaderpacks"}


def shader_loader(loader):
    return "optifine" if loader == "forge" else "iris"


def modrinth_search(query, loader, mc_version, ptype="mod"):
    facets = [[f"project_type:{ptype}"], [f"versions:{mc_version}"]]
    if ptype == "mod":
        facets.append([f"categories:{loader}"])
    elif ptype == "shader":
        facets.append([f"categories:{shader_loader(loader)}"])
    q = urllib.parse.urlencode({"query": query, "limit": 30, "index": "relevance", "facets": json.dumps(facets)})
    return http_json(f"https://api.modrinth.com/v2/search?{q}").get("hits", [])


def total_ram_mb():
    """RAM-ul total al calculatorului, in MB."""
    try:
        import psutil
        return int(psutil.virtual_memory().total // (1024 * 1024))
    except Exception:
        pass
    if platform.system() == "Windows":
        try:
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS(); m.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return int(m.ullTotalPhys // (1024 * 1024))
        except Exception:
            pass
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


_HW = None


def detect_hw():
    """Citeste procesorul, placa video si RAM-ul, apoi alege un nivel: low / mid / high."""
    global _HW
    if _HW:
        return _HW
    cores = os.cpu_count() or 2
    ram = total_ram_mb()
    cpu, gpus = platform.processor() or "", []
    if platform.system() == "Windows":
        try:
            ps = ("$c=(Get-CimInstance Win32_Processor | Select-Object -First 1).Name;"
                  "$g=(Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }) -join '|';"
                  "Write-Output \"$c`n$g\"")
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                                 timeout=15, creationflags=0x08000000).stdout.strip().splitlines()
            if out:
                cpu = out[0].strip() or cpu
            if len(out) > 1:
                gpus = [g.strip() for g in out[1].split("|") if g.strip()]
        except Exception:
            pass
    names = " ".join(gpus).lower()
    discrete = any(k in names for k in ("geforce", "rtx", "gtx", "quadro", "radeon rx", "radeon pro", "arc a", "arc b"))
    weak_igpu = any(k in names for k in ("hd graphics", "intel(r) hd", "uhd graphics 6", "gma")) and not discrete
    if ram <= 4608 or cores <= 2 or (weak_igpu and ram <= 8704):
        tier = "low"
    elif discrete and ram >= 7800 and cores >= 4:
        tier = "high"
    else:
        tier = "mid"
    gpu = next((g for g in gpus if any(k in g.lower() for k in ("geforce", "rtx", "gtx", "radeon", "arc"))), gpus[0] if gpus else "")
    _HW = {"cpu": cpu, "gpu": gpu, "ram": ram, "cores": cores, "tier": tier}
    return _HW


def vanilla_defaults(mc_version):
    """Valorile normale din Minecraft: le punem inapoi peste setarile slabe din versiunile vechi de LiteLaunch."""
    if is_old_version(mc_version):
        return {"renderDistance": "12", "fancyGraphics": "true", "ao": "2", "mipmapLevels": "4",
                "entityShadows": "true", "particles": "0", "renderClouds": "true", "bobView": "true", "maxFps": "120"}
    return {"renderDistance": "12", "simulationDistance": "12", "graphicsMode": "1", "ao": "true",
            "mipmapLevels": "4", "entityShadows": "true", "particles": "0", "renderClouds": '"true"',
            "bobView": "true", "biomeBlendRadius": "2", "entityDistanceScaling": "1.0", "maxFps": "120"}


def tuned_options(mc_version, tier):
    """Setari pentru PC-ul tau. Pe un PC bun nu atingem grafica deloc."""
    if tier == "high":
        return {**vanilla_defaults(mc_version), "enableVsync": "false"}
    if tier == "mid":
        old = is_old_version(mc_version)
        o = {**vanilla_defaults(mc_version), "renderDistance": "10", "enableVsync": "false", "maxFps": "260"}
        if not old:
            o["simulationDistance"] = "8"
        return o
    return low_end_options(mc_version)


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
    for f in (CFG_FILE, Path(str(CFG_FILE) + ".bak")):
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
    return {}


def save_cfg(cfg):
    """Scriere sigura: fisier temporar + inlocuire, plus o copie .bak (contul nu se mai pierde daca PC-ul se inchide brusc)."""
    HOME.mkdir(parents=True, exist_ok=True)
    data = json.dumps(cfg, indent=2)
    tmp = Path(str(CFG_FILE) + ".tmp")
    tmp.write_text(data, encoding="utf-8")
    os.replace(tmp, CFG_FILE)
    try:
        Path(str(CFG_FILE) + ".bak").write_text(data, encoding="utf-8")
    except Exception:
        pass

# ---------------------------------------------------------------- login Microsoft

class _AuthHandler(BaseHTTPRequestHandler):
    result = None

    def do_GET(self):
        if "code=" not in self.path and "error" not in self.path:
            self.send_response(204); self.end_headers(); return
        _AuthHandler.result = f"{REDIRECT_URI}{self.path}"
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write("<h2>Signed in. You can close this tab and go back to LiteLaunch.</h2>".encode())

    def log_message(self, *a):
        pass


def microsoft_login(client_id, log):
    url, state, verifier = mll.microsoft_account.get_secure_login_data(client_id, REDIRECT_URI)
    _AuthHandler.result = None
    srv = HTTPServer(("127.0.0.1", REDIRECT_PORT), _AuthHandler)
    srv.timeout = 1
    webbrowser.open(url)
    log("Opened the browser for Microsoft sign-in...")
    deadline = time.time() + 300
    while _AuthHandler.result is None and time.time() < deadline:
        srv.handle_request()
    srv.server_close()
    if not _AuthHandler.result:
        raise RuntimeError("Sign-in timed out (5 minutes).")
    q = urllib.parse.parse_qs(urllib.parse.urlparse(_AuthHandler.result).query)
    if "error" in q:
        raise RuntimeError("Microsoft: " + (q.get("error_description") or q["error"])[0])
    log("Signed in at Microsoft, checking your Minecraft account...")
    code = mll.microsoft_account.parse_auth_code_url(_AuthHandler.result, state)
    return mll.microsoft_account.complete_login(client_id, None, REDIRECT_URI, code, verifier)


def microsoft_refresh(client_id, refresh_token):
    return mll.microsoft_account.complete_refresh(client_id, None, REDIRECT_URI, refresh_token)

# ---------------------------------------------------------------- moduri (Modrinth)

def modrinth_install(slugs, loader, mc_version, mods_dir, log, loaders=None, deps=True):
    mods_dir.mkdir(parents=True, exist_ok=True)
    loaders = loaders or [loader]
    done, todo = set(), list(slugs)
    while todo:
        slug = todo.pop(0)
        if slug in done:
            continue
        done.add(slug)
        q = urllib.parse.urlencode({"loaders": json.dumps(loaders), "game_versions": json.dumps([mc_version])})
        try:
            versions = http_json(f"https://api.modrinth.com/v2/project/{slug}/version?{q}")
        except Exception:
            log(f"  - {slug}: not on Modrinth, skipped"); continue
        if not versions:
            log(f"  - {slug}: no build for {loader} {mc_version}, skipped"); continue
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
            log(f"  = {f['filename']} (already installed)")
        for d in v.get("dependencies", []) if deps else []:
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


def needs_legacy_fabric(mc_version):
    """Fabric normal merge de la 1.14; pentru 1.3 - 1.13.2 folosim Legacy Fabric."""
    k = ver_key(mc_version)
    return bool(k) and k[0] == 1 and len(k) > 1 and k[1] < 14


def install_legacy_fabric(mc_version, cb, log):
    log("Installing Legacy Fabric...")
    loaders = http_json(f"https://meta.legacyfabric.net/v2/versions/loader/{mc_version}")
    if not loaders:
        raise RuntimeError(f"No Legacy Fabric build for {mc_version}.")
    lv = loaders[0]["loader"]["version"]
    prof = http_json(f"https://meta.legacyfabric.net/v2/versions/loader/{mc_version}/{lv}/profile/json")
    vid = prof["id"]
    vdir = MC_DIR / "versions" / vid; vdir.mkdir(parents=True, exist_ok=True)
    (vdir / f"{vid}.json").write_text(json.dumps(prof), encoding="utf-8")
    mll.install.install_minecraft_version(vid, str(MC_DIR), callback=cb)
    return vid


def install_and_build(mc_version, loader, cb, log):
    """Instaleaza versiunea + loader-ul. Intoarce (id-ul versiunii, loader-ul folosit pentru moduri)."""
    log(f"Installing Minecraft {mc_version}...")
    mll.install.install_minecraft_version(mc_version, str(MC_DIR), callback=cb)
    java = java_for(mc_version)
    if loader == "fabric":
        if needs_legacy_fabric(mc_version):
            return install_legacy_fabric(mc_version, cb, log), "legacy-fabric"
        log("Installing Fabric...")
        lv = mll.fabric.get_latest_loader_version()
        mll.fabric.install_fabric(mc_version, str(MC_DIR), loader_version=lv, callback=cb, java=java)
        return f"fabric-loader-{lv}-{mc_version}", "fabric"
    if loader == "forge":
        try:
            fv = mll.forge.find_forge_version(mc_version)
            if not fv:
                raise RuntimeError(f"No Forge build for {mc_version}.")
            installed = mll.forge.forge_to_installed_version(fv)
            if not (MC_DIR / "versions" / installed).exists():
                log(f"Installing Forge {fv}...")
                mll.forge.install_forge_version(fv, str(MC_DIR), callback=cb, java=java)
            return installed, "forge"
        except Exception as e:
            if needs_legacy_fabric(mc_version):
                log(f"Forge {mc_version} can't be installed automatically ({e}). Using Legacy Fabric instead.")
                return install_legacy_fabric(mc_version, cb, log), "legacy-fabric"
            raise
    return mc_version, "vanilla"

# ---------------------------------------------------------------- interfata (HTML in fereastra launcherului)

def ui_path():
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    return base / "ui" / "index.html"


def open_path(d):
    d = Path(d); d.mkdir(parents=True, exist_ok=True)
    if platform.system() == "Windows":
        os.startfile(d)
    else:
        subprocess.Popen(["open" if platform.system() == "Darwin" else "xdg-open", str(d)])


class Api:
    """Metodele pe care interfata HTML le apeleaza prin window.pywebview.api."""

    def __init__(self):
        HOME.mkdir(parents=True, exist_ok=True)
        self._cfg = load_cfg()
        self._plus = False
        self._versions = []
        self._srv = None
        self._window = None
        self._busy = False
        self._last_prog = 0

    # ---- evenimente spre interfata
    def _emit(self, kind, data=None):
        if self._window:
            try:
                self._window.evaluate_js(f"window.LL&&LL.on({json.dumps(kind)},{json.dumps(data)})")
            except Exception:
                pass

    def _log(self, msg):
        self._emit("log", str(msg))

    def _cb(self):
        st = {"m": 1}

        def prog(v):
            now = time.time()
            if now - self._last_prog > 0.15 or v >= st["m"]:
                self._last_prog = now
                self._emit("progress", {"v": v, "m": st["m"]})
        return {"setStatus": lambda t: self._emit("status", t),
                "setMax": lambda m: st.__setitem__("m", max(1, m)),
                "setProgress": prog}

    def _bg(self, fn, *a):
        threading.Thread(target=fn, args=a, daemon=True).start()

    # ---- stare
    def get_state(self):
        self._plus = check_plus(self._cfg)
        sl = HOME / "setup_lang.txt"
        if sl.exists():
            try:
                code = sl.read_text(encoding="utf-8", errors="ignore").strip().lower()
                code = {"br": "pt"}.get(code, code)
                if code in LANGS:
                    self._cfg["lang"] = code; save_cfg(self._cfg)
                sl.unlink()
            except Exception:
                pass
        a = self._cfg.get("account")
        return {"app": APP, "version": VERSION, "account": a["name"] if a else None, "plus": self._plus,
                "lang": self._cfg.get("lang"), "first_run": not (self._cfg.get("lang") and a),
                "ram_total": total_ram_mb(), "cores": os.cpu_count() or 2, "hw": detect_hw(), "price": PRICE, "perks": PLUS_PERKS,
                "needs_client_id": not (CLIENT_ID or self._cfg.get("client_id")), "hosting": bool(HOSTING_URL),
                "langs": LANGS, "checkout": CHECKOUT_URL or (SITE + "#plus"),
                "cfg": {k: self._cfg.get(k) for k in ("version", "loader", "ram", "ram_auto", "perf_mods", "low_gfx",
                                                     "close_on_play", "plus_key")}}

    def set_lang(self, lang):
        if lang in LANGS:
            self._cfg["lang"] = lang; save_cfg(self._cfg)
        return True

    # ---- actualizari automate
    def check_update(self):
        if not getattr(sys, "frozen", False) or platform.system() != "Windows":
            return None
        self._upd = check_update()
        t = self._cfg.get("update_try") or {}
        if self._upd and t.get("version") == self._upd["version"] and time.time() - t.get("at", 0) < 6 * 3600:
            # am incercat deja aceasta versiune recent si tot ruleaza cea veche: nu mai intram in bucla
            self._log(f"Update to {self._upd['version']} did not finish. Download it from the website.")
            self._upd = None
        return self._upd

    def do_update(self):
        upd = getattr(self, "_upd", None)
        if not upd:
            return False

        def work():
            try:
                import tempfile
                tmp = Path(tempfile.gettempdir())
                dest = tmp / f"LiteLaunch-Setup-{upd['version']}.exe"
                req = urllib.request.Request(upd["url"], headers=UA)
                with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as f:
                    total = int(resp.headers.get("Content-Length") or 0); got = 0
                    while chunk := resp.read(131072):
                        f.write(chunk); got += len(chunk)
                        if total:
                            self._emit("update_progress", got / total)
                # tinem minte incercarea, ca sa nu intram in bucla daca instalarea esueaza
                self._cfg["update_try"] = {"version": upd["version"], "at": time.time()}
                save_cfg(self._cfg)
                # Un script separat asteapta inchiderea completa a launcherului (altfel .exe-ul e blocat),
                # instaleaza silentios, apoi porneste launcherul nou.
                installed = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "LiteLaunch" / "LiteLaunch.exe"
                pids = sorted({os.getpid(), os.getppid()})
                logf = HOME / "update.log"
                wait = "\r\n".join(
                    f':w{p}\r\ntasklist /FI "PID eq {p}" 2>nul | find "{p}" >nul && (ping -n 2 127.0.0.1 >nul & goto w{p})'
                    for p in pids)
                bat = tmp / "litelaunch-update.cmd"
                bat.write_text("@echo off\r\n"
                               f'echo %date% %time% start >> "{logf}"\r\n' + wait + "\r\n"
                               "ping -n 3 127.0.0.1 >nul\r\n"
                               f'"{dest}" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /NOCANCEL /CLOSEAPPLICATIONS /LOG="{tmp / "litelaunch-setup.log"}"\r\n'
                               f'echo %date% %time% setup exit %errorlevel% >> "{logf}"\r\n'
                               f'if exist "{installed}" (start "" "{installed}") else (start "" "{sys.executable}")\r\n'
                               'del "%~f0"\r\n', encoding="mbcs" if os.name == "nt" else "utf-8", errors="ignore")
                # procesul de update trebuie sa supravietuiasca inchiderii launcherului:
                # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW (+ iesire din job daca se poate)
                base = 0x00000008 | 0x00000200 | 0x08000000
                try:
                    subprocess.Popen(["cmd", "/c", str(bat)], creationflags=base | 0x01000000, close_fds=True)
                except OSError:
                    subprocess.Popen(["cmd", "/c", str(bat)], creationflags=base, close_fds=True)
                time.sleep(0.5)
                os._exit(0)
            except Exception as e:
                self._log(f"Update failed: {e}"); self._emit("update_failed", str(e))
        self._bg(work); return True

    def set_client_id(self, cid):
        self._cfg["client_id"] = (cid or "").strip(); save_cfg(self._cfg); return True

    def save(self, opts):
        self._cfg.update({k: v for k, v in (opts or {}).items()
                         if k in ("version", "loader", "ram", "ram_auto", "perf_mods", "low_gfx", "close_on_play")})
        save_cfg(self._cfg); return True

    # ---- cont
    def login(self):
        cid = CLIENT_ID or self._cfg.get("client_id")
        if not cid:
            return {"error": "client_id"}

        def work():
            try:
                acc = microsoft_login(cid, self._log)
                self._cfg["account"] = {"name": acc["name"], "id": acc["id"], "access_token": acc["access_token"],
                                       "refresh_token": acc.get("refresh_token")}
                save_cfg(self._cfg); self._emit("account", acc["name"])
            except Exception as e:
                name = type(e).__name__
                if name == "AccountNotOwnMinecraft":
                    msg = "This Microsoft account does not own Minecraft Java Edition."
                elif name in ("AzureAppNotPermitted", "InvalidAppId") or "403" in str(e):
                    msg = "Mojang has not activated LiteLaunch yet. Try again in a few hours."
                elif isinstance(e, OSError) and getattr(e, "winerror", None) == 10048:
                    msg = "Port 28562 is busy. Close other LiteLaunch windows and try again."
                else:
                    msg = f"{name}: {e}"
                self._log(f"Sign-in failed: {msg}")
                try:
                    with open(HOME / "litelaunch.log", "a", encoding="utf-8") as f:
                        import traceback; f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + "login\n" + traceback.format_exc() + "\n")
                except Exception:
                    pass
                self._emit("login_failed", msg)
        self._bg(work); return {"ok": True}

    def logout(self):
        self._cfg.pop("account", None); save_cfg(self._cfg); return True

    def _refresh(self):
        a, cid = self._cfg.get("account"), CLIENT_ID or self._cfg.get("client_id")
        if not (a and cid and a.get("refresh_token")):
            return False
        try:
            acc = microsoft_refresh(cid, a["refresh_token"])
            a.update(name=acc["name"], id=acc["id"], access_token=acc["access_token"],
                     refresh_token=acc.get("refresh_token", a["refresh_token"]))
            save_cfg(self._cfg); return True
        except Exception as e:
            self._log(f"Session expired, please sign in again ({e}).")
            return False

    # ---- versiuni
    def _load(self):
        if not self._versions:
            self._versions = mll.utils.get_version_list()

    def list_versions(self, show_all=False, snap=False):
        try:
            self._load()
        except Exception as e:
            return {"error": str(e)}
        types = ("release", "snapshot") if snap else ("release",)
        out = [{"id": v["id"], "pvp": is_pvp(v["id"])} for v in self._versions
               if v["type"] in types and not is_april_fools(v)]
        if not show_all:
            out = [v for v in out if v["pvp"]]
        return {"versions": out}

    def versions_overview(self):
        """Toate versiunile pentru pagina Versiuni: release, snapshot, April Fools + ce e instalat."""
        try:
            self._load()
        except Exception as e:
            return {"error": str(e)}
        inst = set()
        try:
            for d in INST_DIR.iterdir():
                if d.is_dir() and "-" in d.name:
                    inst.add(d.name.rsplit("-", 1)[0])
        except Exception:
            pass
        out = []
        for v in self._versions:
            af = is_april_fools(v)
            kind = "af" if af else ("snap" if v["type"] == "snapshot" else ("rel" if v["type"] == "release" else "old"))
            out.append({"id": v["id"], "kind": kind, "pvp": is_pvp(v["id"]), "date": str(v.get("releaseTime", ""))[:10],
                        "installed": v["id"] in inst})
        return {"versions": out, "current": self._cfg.get("version")}

    def april_fools(self):
        try:
            self._load()
        except Exception:
            return []
        return [{"id": v["id"], "year": str(v.get("releaseTime"))[:4]} for v in self._versions if is_april_fools(v)]

    def suggest(self, ver):
        return {"loader": "fabric", "ram": auto_ram_mb(ver),
                "full": self._plus or is_pvp(ver), "pvp": is_pvp(ver)}

    # ---- joc
    def play(self, o):
        if self._busy:
            return {"error": "busy"}
        if not self._cfg.get("account"):
            return {"error": "login"}
        self.save(o); self._busy = True
        self._bg(self._play, o); return {"ok": True}

    def _prepare(self, o):
        """Instaleaza tot ce trebuie pentru o versiune, fara sa porneasca jocul (nu cere cont)."""
        mc, loader = o["version"], o["loader"]
        gdir = INST_DIR / f"{mc}-{loader}"; gdir.mkdir(parents=True, exist_ok=True)
        vid, eff = install_and_build(mc, loader, self._cb(), self._log)
        if eff != "vanilla" and o.get("perf_mods", True):
            if self._plus or is_pvp(mc):
                self._emit("status", "Installing the performance pack...")
                modrinth_install(PERF_MODS.get(eff, []), eff, mc, gdir / "mods", self._log)
                if mc == "1.8.9" and loader == "forge":
                    self._log("Tip: for 1.8.9 you can add OptiFine (optifine.net) to the mods folder yourself.")
            else:
                self._log("This version starts plain. ★ Plus gives it the full performance pack.")
        marker = gdir / ".litelaunch-tuned"
        if o.get("low_gfx", True) and not marker.exists():
            hw = detect_hw()
            apply_options(gdir, tuned_options(mc, hw["tier"]))
            marker.write_text(hw["tier"], encoding="utf-8")
            label = {"low": "light settings for a weak PC", "mid": "balanced settings",
                     "high": "your graphics untouched"}[hw["tier"]]
            self._log(f"Your PC: {hw['gpu'] or 'GPU ?'} · {hw['ram'] // 1024} GB RAM · {hw['cores']} cores -> {label}")
        ram = int(o.get("ram") or auto_ram_mb(mc))
        return vid, gdir, ram

    def _play(self, o):
        try:
            mc = o["version"]
            if not self._refresh():
                raise RuntimeError("No valid session. Please sign in again.")
            vid, gdir, ram = self._prepare(o)
            a = self._cfg["account"]
            cmd = mll.command.get_minecraft_command(vid, str(MC_DIR), {
                "username": a["name"], "uuid": a["id"], "token": a["access_token"],
                "jvmArguments": jvm_args(ram, mc), "gameDirectory": str(gdir),
                "launcherName": APP, "launcherVersion": VERSION})
            self._log(f"RAM: {ram} MB · Java: {cmd[0]}")
            flags = 0x00008000 | 0x08000000 if platform.system() == "Windows" else 0
            subprocess.Popen(cmd, cwd=str(gdir), creationflags=flags)
            self._emit("launched", mc)
            if o.get("close_on_play") and self._window:
                time.sleep(1.5); self._window.destroy()
        except Exception as e:
            self._log(f"ERROR: {e}"); self._emit("failed", str(e))
        finally:
            self._busy = False

    # ---- doar instalare / profil in launcherul oficial
    def prepare_only(self, o, official=False):
        if self._busy:
            return {"error": "busy"}
        if official and not (OFFICIAL_DIR / "launcher_profiles.json").exists():
            return {"error": "no_official"}
        self.save(o); self._busy = True
        self._bg(self._prepare_job, o, official); return {"ok": True}

    def _prepare_job(self, o, official):
        try:
            vid, gdir, ram = self._prepare(o)
            if official:
                export_to_official(vid, gdir, jvm_args(ram, o["version"]), o["version"])
                self._emit("official_done", o["version"])
            else:
                self._emit("prepared", o["version"])
        except Exception as e:
            self._log(f"ERROR: {e}"); self._emit("failed", str(e))
        finally:
            self._busy = False

    # ---- moduri
    def search_mods(self, q, ver, loader, ptype="mod"):
        ptype = ptype if ptype in PTYPES else "mod"
        if loader == "vanilla" and ptype != "resourcepack":
            return {"error": "vanilla"}
        try:
            hits = modrinth_search(q or "", loader, ver, ptype)
            return {"hits": [{k: x.get(k) for k in ("slug", "title", "description", "downloads", "icon_url", "author")}
                             for x in hits]}
        except Exception as e:
            return {"error": str(e)}

    def install_mod(self, slug, title, ver, loader, ptype="mod"):
        ptype = ptype if ptype in PTYPES else "mod"
        inst = INST_DIR / f"{ver}-{loader}"

        def work():
            try:
                self._log(f"Installing {title}:")
                if ptype == "mod":
                    modrinth_install([slug], loader, ver, inst / "mods", self._log)
                elif ptype == "resourcepack":
                    modrinth_install([slug], loader, ver, inst / "resourcepacks", self._log, loaders=["minecraft"], deps=False)
                else:
                    sl = shader_loader(loader)
                    modrinth_install([slug], loader, ver, inst / "shaderpacks", self._log, loaders=[sl], deps=False)
                    if sl == "iris":
                        # shaderele pe Fabric au nevoie de Iris (+ Sodium)
                        modrinth_install(["iris", "sodium"], loader, ver, inst / "mods", self._log)
                    else:
                        self._log("Shaders on Forge 1.8.9-1.12.2 need OptiFine (optifine.net) in the mods folder.")
                self._emit("mod_installed", slug)
            except Exception as e:
                self._log(f"ERROR: {e}"); self._emit("mod_failed", slug)
        self._bg(work); return True

    # ---- server
    def server_start(self, o):
        if self._srv and self._srv.poll() is None:
            return {"error": "running"}
        if not o.get("eula"):
            return {"error": "eula"}
        self._bg(self._server, o); return {"ok": True}

    def _server(self, o):
        mc = o["version"]
        try:
            self._log(f"Preparing server {mc}...")
            mll.install.install_minecraft_version(mc, str(MC_DIR), callback=self._cb())
            data = json.loads((MC_DIR / "versions" / mc / f"{mc}.json").read_text(encoding="utf-8"))
            url = data.get("downloads", {}).get("server", {}).get("url")
            if not url:
                raise RuntimeError("This version has no official server.")
            d = SERVERS_DIR / mc; d.mkdir(parents=True, exist_ok=True)
            if not (d / "server.jar").exists():
                download(url, d / "server.jar")
            (d / "eula.txt").write_text("# acceptat in LiteLaunch\neula=true\n", encoding="utf-8")
            if not (d / "server.properties").exists():
                (d / "server.properties").write_text(
                    f"motd=Server LiteLaunch {mc}\nmax-players={int(o.get('players', 8))}\n"
                    "online-mode=true\nview-distance=6\nsimulation-distance=5\n", encoding="utf-8")
            ram = int(o.get("ram", 1024))
            flags = 0x08000000 if platform.system() == "Windows" else 0
            self._srv = subprocess.Popen([java_for(mc) or "java", f"-Xms{ram}M", f"-Xmx{ram}M", "-jar", "server.jar", "nogui"],
                                        cwd=str(d), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True, creationflags=flags)
            self._emit("server", {"on": True, "ip": f"{lan_ip()}:25565"})
            for line in self._srv.stdout:
                self._emit("server_log", line.rstrip())
        except Exception as e:
            self._log(f"Server ERROR: {e}")
        self._emit("server", {"on": False})

    def server_stop(self):
        if self._srv and self._srv.poll() is None:
            try:
                self._srv.stdin.write("stop\n"); self._srv.stdin.flush()
            except Exception:
                self._srv.terminate()
        return True

    # ---- diverse
    def open_folder(self, kind, ver=None, loader=None):
        if kind == "instance":
            open_path(INST_DIR / f"{ver}-{loader}")
        elif kind == "server":
            open_path(SERVERS_DIR / ver)
        else:
            open_path(HOME)
        return True

    def open_url(self, url):
        if str(url).startswith("https://"):
            webbrowser.open(url)
        return True

    def hosting(self):
        if HOSTING_URL:
            webbrowser.open(HOSTING_URL); return True
        return False

    def activate(self, key):
        self._cfg["plus_key"] = (key or "").strip(); save_cfg(self._cfg)
        if not POLAR_ORG_ID:
            return {"soon": True}
        self._plus = check_plus(self._cfg)
        return {"plus": self._plus}


def _log_crash(*exc):
    import traceback
    try:
        HOME.mkdir(parents=True, exist_ok=True)
        with open(HOME / "litelaunch.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("\n[%Y-%m-%d %H:%M:%S] ") + "".join(traceback.format_exception(*exc)))
    except Exception:
        pass


if __name__ == "__main__":
    sys.excepthook = _log_crash
    threading.excepthook = lambda a: _log_crash(a.exc_type, a.exc_value, a.exc_traceback)
    api = Api()
    win = webview.create_window(f"{APP} {VERSION}", url=str(ui_path()), js_api=api, width=1180, height=740,
                                min_size=(940, 620), background_color="#0f1512")
    api._window = win
    win.events.closing += lambda: api.server_stop()
    webview.start()
