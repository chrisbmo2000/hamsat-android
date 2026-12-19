import asyncio
import json
import math
import os
import socket
import ssl
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone

import flet as ft

try:
    import certifi
    SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except Exception:
    SSL_CTX = ssl._create_unverified_context()

# ==========================================
# ANDROID DNS-OVER-HTTPS (DoH) RESOLVER PATCH
# Fixes "[Errno 7] No address associated with hostname" on Android
# ==========================================
_DNS_CACHE = {}
_ORIG_GETADDRINFO = socket.getaddrinfo

def _doh_query_ip(hostname: str):
    if hostname in _DNS_CACHE:
        return _DNS_CACHE[hostname]
    parts = hostname.split(".")
    if len(parts) == 4 and all(p.isdigit() for p in parts):
        return hostname

    doh_endpoints = [
        ("1.1.1.1", f"/dns-query?name={hostname}&type=A"),
        ("8.8.8.8", f"/resolve?name={hostname}&type=A"),
        ("9.9.9.9", f"/dns-query?name={hostname}&type=A"),
    ]
    ctx = ssl._create_unverified_context()
    for dns_ip, path in doh_endpoints:
        try:
            raw_sock = socket.create_connection((dns_ip, 443), timeout=5)
            tls_sock = ctx.wrap_socket(raw_sock, server_hostname=dns_ip)
            req = (
                f"GET {path} HTTP/1.1\r\n"
                f"Host: {dns_ip}\r\n"
                f"Accept: application/dns-json\r\n"
                f"Connection: close\r\n\r\n"
            ).encode("ascii")
            tls_sock.sendall(req)
            chunks = []
            while True:
                data = tls_sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
            tls_sock.close()
            raw_resp = b"".join(chunks).decode("utf-8", errors="ignore")
            if "\r\n\r\n" in raw_resp:
                body = raw_resp.split("\r\n\r\n", 1)[1].strip()
                if not body.startswith("{"):
                    s_idx = body.find("{")
                    e_idx = body.rfind("}")
                    if s_idx != -1 and e_idx != -1:
                        body = body[s_idx : e_idx + 1]
                payload = json.loads(body)
                for ans in payload.get("Answer", []):
                    if ans.get("type") == 1 and ans.get("data"):
                        ip_addr = ans["data"].strip()
                        _DNS_CACHE[hostname] = ip_addr
                        return ip_addr
        except Exception:
            continue
    return None

def _android_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    try:
        return _ORIG_GETADDRINFO(host, port, family, type, proto, flags)
    except socket.gaierror:
        if isinstance(host, str):
            resolved_ip = _doh_query_ip(host)
            if resolved_ip:
                return _ORIG_GETADDRINFO(resolved_ip, port, socket.AF_INET, type, proto, flags)
        raise

socket.getaddrinfo = _android_getaddrinfo

try:
    from sgp4.api import Satrec, jday
    HAS_SGP4 = True
except ImportError:
    HAS_SGP4 = False

try:
    import flet_geolocator as fg
    HAS_GEO = True
except ImportError:
    HAS_GEO = False

# ==========================================
# FLET 1.x / 0.28+ COMPATIBILITY WRAPPERS
# ==========================================
def show_dialog(page: ft.Page, dlg):
    if hasattr(page, "show_dialog"):
        page.show_dialog(dlg)
    elif hasattr(page, "open"):
        page.open(dlg)
    else:
        if dlg not in page.overlay:
            page.overlay.append(dlg)
        dlg.open = True
        page.update()

def hide_dialog(page: ft.Page, dlg):
    if hasattr(page, "pop_dialog"):
        page.pop_dialog()
    elif hasattr(page, "close"):
        page.close(dlg)
    else:
        dlg.open = False
        page.update()

def show_toast(page: ft.Page, msg: str):
    sb = ft.SnackBar(ft.Text(msg))
    if hasattr(page, "show_dialog"):
        page.show_dialog(sb)
    elif hasattr(page, "open"):
        page.open(sb)
    else:
        if sb not in page.overlay:
            page.overlay.append(sb)
        sb.open = True
        page.update()

def make_button(text, on_click=None, bgcolor=None, color=None, height=36):
    if hasattr(ft, "ElevatedButton"):
        return ft.ElevatedButton(
            text=text,
            on_click=on_click,
            bgcolor=bgcolor,
            color=color,
            height=height,
            style=ft.ButtonStyle(padding=ft.padding.symmetric(horizontal=10, vertical=0)),
        )
    return ft.Button(
        text,
        on_click=on_click,
        bgcolor=bgcolor,
        color=color,
        height=height,
    )

def pad_sym(h=0, v=0):
    if hasattr(ft, "padding") and hasattr(ft.padding, "symmetric"):
        return ft.padding.symmetric(horizontal=h, vertical=v)
    return ft.Padding(left=h, top=v, right=h, bottom=v)

def pad_all(val=0):
    if hasattr(ft, "padding") and hasattr(ft.padding, "all"):
        return ft.padding.all(val)
    return ft.Padding(left=val, top=val, right=val, bottom=val)

def border_all(width=1, color="#334155"):
    if hasattr(ft, "border") and hasattr(ft.border, "all"):
        return ft.border.all(width, color)
    return ft.Border(
        top=ft.BorderSide(width, color),
        bottom=ft.BorderSide(width, color),
        left=ft.BorderSide(width, color),
        right=ft.BorderSide(width, color),
    )

def fetch_url_text(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Linux; Android 14) HamSatMobile/1.0",
            "Accept": "*/*",
        },
    )
    try:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=SSL_CTX),
        )
        with opener.open(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except Exception:
        fallback_opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=ssl._create_unverified_context()),
        )
        with fallback_opener.open(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="ignore")

# ==========================================
# CONSTANTS & DEFAULT SATELLITE CATALOG
# ==========================================
CONFIG_FILE = "hamsat_mobile_cfg.json"
QSO_LOG_FILE = "hamsat_qso_log.json"

DEFAULT_SATS = [
    {"name": "ISS (ZARYA)", "norad": 25544, "up": 145.990, "dn": 437.800, "tone": "67.0", "mode": "FM Voice", "enabled": True},
    {"name": "ISS APRS", "norad": 25544, "up": 145.825, "dn": 145.825, "tone": "None", "mode": "Packet 1200", "enabled": True},
    {"name": "SO-50", "norad": 27607, "up": 145.850, "dn": 436.795, "tone": "67.0", "mode": "FM Voice", "enabled": True},
    {"name": "AO-91", "norad": 43017, "up": 435.250, "dn": 145.960, "tone": "67.0", "mode": "FM Voice", "enabled": True},
    {"name": "PO-101", "norad": 43678, "up": 437.500, "dn": 145.900, "tone": "141.3", "mode": "FM Voice", "enabled": True},
    {"name": "AO-123", "norad": 61781, "up": 145.850, "dn": 435.400, "tone": "67.0", "mode": "FM Voice", "enabled": True},
    {"name": "SO-131", "norad": 66905, "up": 145.875, "dn": 436.600, "tone": "67.0", "mode": "FM Voice", "enabled": True},
    {"name": "TEVEL-1", "norad": 50988, "up": 145.970, "dn": 436.400, "tone": "None", "mode": "FM Voice", "enabled": True},
    {"name": "TEVEL-2", "norad": 50989, "up": 145.970, "dn": 436.400, "tone": "None", "mode": "FM Voice", "enabled": True},
    {"name": "CAS-3H", "norad": 40908, "up": 144.350, "dn": 437.200, "tone": "None", "mode": "CW/Telemetry", "enabled": False},
    {"name": "RS95S", "norad": 67291, "up": 145.880, "dn": 435.525, "tone": "67.0", "mode": "FM Voice", "enabled": False},
]

FALLBACK_TLES = {
    25544: (
        "1 25544U 98067A   26350.50000000  .00016717  00000-0  30125-3 0  9991",
        "2 25544  51.6400 200.0000 0005000 100.0000 260.0000 15.50000000500000",
    ),
    27607: (
        "1 27607U 02058C   26350.50000000  .00000210  00000-0  31000-4 0  9992",
        "2 27607  64.5500 120.0000 0080000 220.0000 140.0000 14.76000000200000",
    ),
    43017: (
        "1 43017U 17073E   26350.50000000  .00001500  00000-0  12000-3 0  9993",
        "2 43017  97.6500  45.0000 0240000 180.0000 180.0000 14.82000000400000",
    ),
}

C_SPEED = 299792.458
R_EARTH = 6378.137
F_EARTH = 1.0 / 298.257223563

# ==========================================
# ASTRODYNAMICS & GRID MATH
# ==========================================
def grid_to_latlon(grid: str):
    g = grid.strip().upper()
    if len(g) < 4:
        return 39.02, -91.96
    lon = (ord(g[0]) - ord("A")) * 20.0 - 180.0
    lat = (ord(g[1]) - ord("A")) * 10.0 - 90.0
    lon += int(g[2]) * 2.0
    lat += int(g[3]) * 1.0
    if len(g) >= 6:
        lon += (ord(g[4]) - ord("A") + 0.5) * (2.0 / 24.0)
        lat += (ord(g[5]) - ord("A") + 0.5) * (1.0 / 24.0)
    else:
        lon += 1.0
        lat += 0.5
    return lat, lon

def latlon_to_grid(lat: float, lon: float) -> str:
    lon_adj = lon + 180.0
    lat_adj = lat + 90.0
    f1 = chr(int(lon_adj // 20) + ord("A"))
    f2 = chr(int(lat_adj // 10) + ord("A"))
    rem_lon = lon_adj % 20
    rem_lat = lat_adj % 10
    s1 = str(int(rem_lon // 2))
    s2 = str(int(rem_lat // 1))
    rem_lon2 = rem_lon % 2
    rem_lat2 = rem_lat % 1
    sub1 = chr(int(rem_lon2 / (2.0 / 24.0)) + ord("a"))
    sub2 = chr(int(rem_lat2 / (1.0 / 24.0)) + ord("a"))
    return f"{f1}{f2}{s1}{s2}{sub1}{sub2}"

def gst_from_jd(jd: float) -> float:
    t = (jd - 2451545.0) / 36525.0
    gmst = (
        280.46061837
        + 360.98564736629 * (jd - 2451545.0)
        + 0.000387933 * t * t
        - (t * t * t) / 38710000.0
    )
    return math.radians(gmst % 360.0)

def observer_ecef(lat_deg: float, lon_deg: float, alt_km: float = 0.25):
    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)
    e2 = 2 * F_EARTH - F_EARTH * F_EARTH
    n = R_EARTH / math.sqrt(1.0 - e2 * math.sin(lat) ** 2)
    x = (n + alt_km) * math.cos(lat) * math.cos(lon)
    y = (n + alt_km) * math.cos(lat) * math.sin(lon)
    z = (n * (1.0 - e2) + alt_km) * math.sin(lat)
    return (x, y, z)

def sat_look_angles(satrec, dt_utc: datetime, obs_lat: float, obs_lon: float):
    jd, fr = jday(
        dt_utc.year, dt_utc.month, dt_utc.day,
        dt_utc.hour, dt_utc.minute, dt_utc.second + dt_utc.microsecond / 1e6
    )
    e, r_teme, v_teme = satrec.sgp4(jd, fr)
    if e != 0:
        return None
    theta = gst_from_jd(jd + fr)
    cos_t = math.cos(theta)
    sin_t = math.sin(theta)
    omega_e = 7.2921150e-5

    rx = cos_t * r_teme[0] + sin_t * r_teme[1]
    ry = -sin_t * r_teme[0] + cos_t * r_teme[1]
    rz = r_teme[2]

    vx = cos_t * v_teme[0] + sin_t * v_teme[1] + omega_e * ry
    vy = -sin_t * v_teme[0] + cos_t * v_teme[1] - omega_e * rx
    vz = v_teme[2]

    ox, oy, oz = observer_ecef(obs_lat, obs_lon)
    dx, dy, dz = rx - ox, ry - oy, rz - oz
    rng = math.sqrt(dx * dx + dy * dy + dz * dz)

    lat = math.radians(obs_lat)
    lon = math.radians(obs_lon)
    slat, clat = math.sin(lat), math.cos(lat)
    slon, clon = math.sin(lon), math.cos(lon)

    south = slat * clon * dx + slat * slon * dy - clat * dz
    east = -slon * dx + clon * dy
    up = clat * clon * dx + clat * slon * dy + slat * dz

    el = math.degrees(math.asin(max(-1.0, min(1.0, up / rng))))
    az = (math.degrees(math.atan2(east, -south)) + 360.0) % 360.0
    range_rate = (dx * vx + dy * vy + dz * vz) / rng
    return {"az": az, "el": el, "range": rng, "rr": range_rate}

def predict_passes(satrec, start_utc: datetime, obs_lat: float, obs_lon: float, hours=12, min_el=5.0):
    passes = []
    step = timedelta(seconds=20)
    end_utc = start_utc + timedelta(hours=hours)
    t = start_utc
    in_pass = False
    aos = None
    max_el = 0.0
    max_az = 0.0
    tca = None
    track = []

    while t <= end_utc:
        look = sat_look_angles(satrec, t, obs_lat, obs_lon)
        if look and look["el"] > 0:
            if not in_pass:
                in_pass = True
                aos = t
                max_el = look["el"]
                max_az = look["az"]
                tca = t
                track = [(look["az"], look["el"])]
            else:
                if look["el"] > max_el:
                    max_el = look["el"]
                    max_az = look["az"]
                    tca = t
                if len(track) < 60:
                    track.append((look["az"], look["el"]))
        else:
            if in_pass:
                if max_el >= min_el:
                    passes.append({
                        "aos": aos,
                        "tca": tca,
                        "los": t,
                        "max_el": max_el,
                        "max_az": max_az,
                        "track": track,
                    })
                in_pass = False
        t += step
    return passes

def calc_doppler(up_mhz: float, dn_mhz: float, range_rate_kms: float):
    dn_shift = dn_mhz * (1.0 - range_rate_kms / C_SPEED) if dn_mhz > 0 else 0.0
    up_shift = up_mhz * (1.0 + range_rate_kms / C_SPEED) if up_mhz > 0 else 0.0
    return up_shift, dn_shift

# ==========================================
# MAIN APPLICATION
# ==========================================
def main(page: ft.Page):
    page.title = "HamSat Mobile"
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = "#0b0f19"
    page.padding = 0

    state = {
        "callsign": "WSNS675",
        "grid": "EM49aa",
        "lat": 39.02,
        "lon": -91.96,
        "min_el": 5.0,
        "cat_ip": "192.168.1.100",
        "cat_port": 4532,
        "cat_enabled": False,
        "sats": json.loads(json.dumps(DEFAULT_SATS)),
        "tles": {},
        "satobjs": {},
        "passes": [],
        "selected_sat_idx": 0,
        "kp": "--",
        "sfi": "--",
        "sky": "--",
        "net_diag": "Starting...",
        "tle_status": "Loading TLEs...",
        "last_tle_fetch": 0.0,
        "last_wx_fetch": 0.0,
        "qsos": [],
    }

    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r") as f:
                saved = json.load(f)
                for k in ["callsign", "grid", "lat", "lon", "min_el", "cat_ip", "cat_port", "cat_enabled", "sats"]:
                    if k in saved:
                        state[k] = saved[k]
        except Exception:
            pass

    if os.path.exists(QSO_LOG_FILE):
        try:
            with open(QSO_LOG_FILE, "r") as f:
                state["qsos"] = json.load(f)
        except Exception:
            pass

    def save_config():
        try:
            with open(CONFIG_FILE, "w") as f:
                json.dump({
                    "callsign": state["callsign"],
                    "grid": state["grid"],
                    "lat": state["lat"],
                    "lon": state["lon"],
                    "min_el": state["min_el"],
                    "cat_ip": state["cat_ip"],
                    "cat_port": state["cat_port"],
                    "cat_enabled": state["cat_enabled"],
                    "sats": state["sats"],
                }, f, indent=2)
        except Exception:
            pass

    def rebuild_satobjs():
        if not HAS_SGP4:
            return
        objs = {}
        for s in state["sats"]:
            norad = int(s["norad"])
            if norad in state["tles"]:
                l1, l2 = state["tles"][norad]
                try:
                    objs[norad] = Satrec.twoline2rv(l1, l2)
                except Exception:
                    pass
        state["satobjs"] = objs

    def fetch_single_norad_tle(norad: int):
        try:
            u = f"https://celestrak.org/NORAD/elements/gp.php?CATNR={norad}&FORMAT=tle"
            raw = fetch_url_text(u, timeout=10)
            lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
            for i in range(len(lines) - 2):
                if lines[i + 1].startswith("1 ") and lines[i + 2].startswith("2 "):
                    state["tles"][norad] = (lines[i + 1], lines[i + 2])
                    rebuild_satobjs()
                    recompute_passes()
                    return True
        except Exception:
            pass
        return False

    def fetch_tles():
        state["tle_status"] = "Fetching CelesTrak..."
        urls = [
            "https://celestrak.org/NORAD/elements/gp.php?GROUP=amateur&FORMAT=tle",
            "https://celestrak.org/NORAD/elements/gp.php?GROUP=stations&FORMAT=tle",
        ]
        found = {}
        last_err = ""
        for u in urls:
            try:
                raw = fetch_url_text(u, timeout=12)
                lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
                for i in range(len(lines) - 2):
                    if lines[i + 1].startswith("1 ") and lines[i + 2].startswith("2 "):
                        try:
                            norad = int(lines[i + 1][2:7].strip())
                            found[norad] = (lines[i + 1], lines[i + 2])
                        except ValueError:
                            pass
            except Exception as ex:
                reason = getattr(ex, "reason", ex)
                last_err = f"{type(ex).__name__}: {str(reason)[:45]}"

        for s in state["sats"]:
            n = int(s["norad"])
            if n not in found and n not in state["tles"]:
                try:
                    u_cat = f"https://celestrak.org/NORAD/elements/gp.php?CATNR={n}&FORMAT=tle"
                    raw_c = fetch_url_text(u_cat, timeout=8)
                    lines_c = [ln.strip() for ln in raw_c.splitlines() if ln.strip()]
                    for i in range(len(lines_c) - 2):
                        if lines_c[i + 1].startswith("1 ") and lines_c[i + 2].startswith("2 "):
                            found[n] = (lines_c[i + 1], lines_c[i + 2])
                except Exception:
                    pass

        if found:
            state["tles"].update(found)
            state["tle_status"] = f"TLE Live ({len(found)} sats)"
            state["last_tle_fetch"] = time.time()
        else:
            if not state["tles"]:
                state["tles"].update(FALLBACK_TLES)
            state["tle_status"] = f"TLE Cached ({last_err or 'No data'})"
        rebuild_satobjs()
        recompute_passes()

    def fetch_weather():
        errs = []
        try:
            raw_kp = fetch_url_text("https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json", timeout=10)
            data = json.loads(raw_kp)
            if isinstance(data, list) and len(data) > 1:
                latest_row = data[-1]
                kp_val = float(latest_row[1]) if isinstance(latest_row, list) else float(latest_row)
                state["kp"] = f"{kp_val:.1f}"
        except Exception as ex:
            reason = getattr(ex, "reason", ex)
            errs.append(f"Kp:{str(reason)[:22]}")

        try:
            raw_sfi = fetch_url_text("https://services.swpc.noaa.gov/products/summary/10cm-flux.json", timeout=10)
            data = json.loads(raw_sfi)
            if isinstance(data, dict) and "Flux" in data:
                state["sfi"] = str(data["Flux"])
        except Exception as ex:
            reason = getattr(ex, "reason", ex)
            errs.append(f"SFI:{str(reason)[:22]}")

        try:
            url = (
                f"https://api.open-meteo.com/v1/forecast?"
                f"latitude={state['lat']:.3f}&longitude={state['lon']:.3f}&current=cloud_cover"
            )
            raw_wx = fetch_url_text(url, timeout=10)
            data = json.loads(raw_wx)
            cc = data.get("current", {}).get("cloud_cover", None)
            if cc is not None:
                state["sky"] = f"{cc}% Cloud"
        except Exception as ex:
            reason = getattr(ex, "reason", ex)
            errs.append(f"Sky:{str(reason)[:22]}")

        state["net_diag"] = "OK" if not errs else " | ".join(errs[:1])
        state["last_wx_fetch"] = time.time()

    def recompute_passes():
        if not HAS_SGP4:
            return
        now_utc = datetime.now(timezone.utc)
        all_p = []
        for idx, s in enumerate(state["sats"]):
            if not s.get("enabled", True):
                continue
            norad = int(s["norad"])
            satobj = state["satobjs"].get(norad)
            if not satobj:
                continue
            plist = predict_passes(satobj, now_utc, state["lat"], state["lon"], hours=12, min_el=state["min_el"])
            for p in plist:
                p["sat_idx"] = idx
                p["name"] = s["name"]
                p["mode"] = s["mode"]
                p["up"] = s["up"]
                p["dn"] = s["dn"]
                p["tone"] = s["tone"]
                all_p.append(p)
        all_p.sort(key=lambda x: x["aos"])
        state["passes"] = all_p[:15]

    def send_cat_freq(dn_mhz: float, up_mhz: float):
        if not state["cat_enabled"] or dn_mhz <= 0:
            return
        try:
            with socket.create_connection((state["cat_ip"], int(state["cat_port"])), timeout=0.6) as sock:
                cmd_dn = f"F {int(dn_mhz * 1_000_000)}\n".encode()
                sock.sendall(cmd_dn)
                if up_mhz > 0:
                    cmd_up = f"I {int(up_mhz * 1_000_000)}\n".encode()
                    sock.sendall(cmd_up)
        except Exception:
            pass

    # ==========================================
    # UI CONTROLS
    # ==========================================
    hdr_station = ft.Text(
        f"{state['callsign']} | {state['grid']}",
        size=16,
        weight=ft.FontWeight.BOLD,
        color="#38bdf8",
    )
    hdr_wx = ft.Text(
        f"Kp: {state['kp']} | SFI: {state['sfi']} | Sky: {state['sky']}",
        size=11,
        color="#94a3b8",
    )
    hdr_tle = ft.Text(state["tle_status"], size=10, color="#64748b")

    RADAR_SIZE = 250
    radar_stack = ft.Stack(width=RADAR_SIZE, height=RADAR_SIZE)
    radar_status_txt = ft.Text("Waiting for orbital data...", size=11, color="#cbd5e1", text_align=ft.TextAlign.CENTER)

    def build_dropdown_options():
        return [ft.dropdown.Option(str(i), s["name"]) for i, s in enumerate(state["sats"])]

    sat_dropdown = ft.Dropdown(
        label="Active Satellite",
        expand=True,
        text_size=13,
        content_padding=pad_sym(10, 4),
        options=build_dropdown_options(),
        value="0",
    )
    doppler_dn_txt = ft.Text("DN: ---.--- MHz", size=17, weight=ft.FontWeight.BOLD, color="#4ade80")
    doppler_up_txt = ft.Text("UP: ---.--- MHz", size=14, weight=ft.FontWeight.W_600, color="#fbbf24")
    doppler_meta_txt = ft.Text("Tone: -- | Az: --° | El: --°", size=11, color="#94a3b8")

    pass_list_col = ft.Column(spacing=6)

    def build_radar_graphics(active_sats_now, next_pass):
        cx = RADAR_SIZE / 2.0
        cy = RADAR_SIZE / 2.0
        max_r = (RADAR_SIZE / 2.0) - 18

        controls = []
        for el_ring in [0, 30, 60]:
            r = max_r * (1.0 - el_ring / 90.0)
            controls.append(
                ft.Container(
                    width=r * 2,
                    height=r * 2,
                    left=cx - r,
                    top=cy - r,
                    border_radius=r,
                    border=border_all(1, "#334155"),
                )
            )

        controls.append(ft.Container(width=max_r * 2, height=1, left=cx - max_r, top=cy, bgcolor="#1e293b"))
        controls.append(ft.Container(width=1, height=max_r * 2, left=cx, top=cy - max_r, bgcolor="#1e293b"))

        for lbl, lx, ly in [
            ("N", cx - 4, cy - max_r - 15),
            ("S", cx - 4, cy + max_r + 2),
            ("E", cx + max_r + 4, cy - 7),
            ("W", cx - max_r - 14, cy - 7),
        ]:
            controls.append(ft.Text(lbl, left=lx, top=ly, size=10, weight=ft.FontWeight.BOLD, color="#64748b"))

        if next_pass and "track" in next_pass:
            pts = next_pass["track"]
            for i in range(0, len(pts), 2):
                az, el = pts[i]
                r = max_r * (1.0 - el / 90.0)
                rad = math.radians(az)
                px = cx + r * math.sin(rad)
                py = cy - r * math.cos(rad)
                controls.append(ft.Container(width=3, height=3, left=px - 1.5, top=py - 1.5, border_radius=2, bgcolor="#38bdf8"))

        colors = ["#ef4444", "#22c55e", "#f59e0b", "#a855f7"]
        for idx, item in enumerate(active_sats_now):
            az, el, name = item["az"], item["el"], item["name"]
            r = max_r * (1.0 - max(0.0, el) / 90.0)
            rad = math.radians(az)
            px = cx + r * math.sin(rad)
            py = cy - r * math.cos(rad)
            col = colors[idx % len(colors)]
            controls.append(
                ft.Container(
                    width=10,
                    height=10,
                    left=px - 5,
                    top=py - 5,
                    border_radius=5,
                    bgcolor=col,
                    border=border_all(1, "#ffffff"),
                )
            )
            controls.append(ft.Text(name, left=px + 7, top=py - 7, size=10, weight=ft.FontWeight.BOLD, color=col))

        radar_stack.controls = controls

    def on_sat_change(e):
        try:
            state["selected_sat_idx"] = int(sat_dropdown.value)
        except Exception:
            pass
        refresh_ui()

    sat_dropdown.on_change = on_sat_change

    # ==========================================
    # + ADD / MANAGE SATELLITES DIALOG
    # ==========================================
    def open_add_sat_dialog(e):
        tf_name = ft.TextField(label="Satellite Name (e.g. AO-73)", capitalization=ft.TextCapitalization.CHARACTERS)
        tf_norad = ft.TextField(label="NORAD ID (e.g. 39444)", keyboard_type=ft.KeyboardType.NUMBER)
        tf_dn = ft.TextField(label="Downlink MHz (e.g. 145.935)", value="145.800", keyboard_type=ft.KeyboardType.NUMBER)
        tf_up = ft.TextField(label="Uplink MHz (0 for RX Only)", value="0.000", keyboard_type=ft.KeyboardType.NUMBER)
        tf_tone = ft.TextField(label="PL Tone (e.g. 67.0 or None)", value="None")
        tf_mode = ft.TextField(label="Mode (e.g. FM Voice, CW, APRS)", value="FM Voice")
        lookup_status = ft.Text("", size=11, color="#38bdf8")

        sat_toggle_col = ft.Column(spacing=4)

        def rebuild_sat_toggles():
            rows = []
            for i, s in enumerate(state["sats"]):
                def make_toggle(idx):
                    def _on_chk(ev):
                        state["sats"][idx]["enabled"] = ev.control.value
                        save_config()
                        recompute_passes()
                        refresh_ui()
                    return _on_chk

                def make_delete(idx):
                    def _on_del(ev):
                        if len(state["sats"]) > 1:
                            state["sats"].pop(idx)
                            if state["selected_sat_idx"] >= len(state["sats"]):
                                state["selected_sat_idx"] = 0
                            sat_dropdown.options = build_dropdown_options()
                            sat_dropdown.value = str(state["selected_sat_idx"])
                            save_config()
                            recompute_passes()
                            rebuild_sat_toggles()
                            refresh_ui()
                    return _on_del

                rows.append(
                    ft.Row(
                        [
                            ft.Checkbox(
                                label=f"{s['name']} ({s['norad']})",
                                value=s.get("enabled", True),
                                on_change=make_toggle(i),
                                expand=True,
                            ),
                            ft.TextButton("Del", on_click=make_delete(i)),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    )
                )
            sat_toggle_col.controls = rows

        rebuild_sat_toggles()

        def lookup_norad_click(ev):
            if not tf_norad.value or not tf_norad.value.strip().isdigit():
                lookup_status.value = "Enter a valid numeric NORAD ID first."
                lookup_status.color = "#f87171"
                page.update()
                return
            norad_id = int(tf_norad.value.strip())
            lookup_status.value = f"Looking up NORAD {norad_id} on CelesTrak..."
            lookup_status.color = "#38bdf8"
            page.update()

            def _do_lookup():
                try:
                    u = f"https://celestrak.org/NORAD/elements/gp.php?CATNR={norad_id}&FORMAT=tle"
                    raw = fetch_url_text(u, timeout=10)
                    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
                    if len(lines) >= 3 and lines[1].startswith("1 ") and lines[2].startswith("2 "):
                        sat_name = lines[0].strip()
                        if not tf_name.value:
                            tf_name.value = sat_name
                        state["tles"][norad_id] = (lines[1], lines[2])
                        lookup_status.value = f"Found: {sat_name} (TLE Ready)"
                        lookup_status.color = "#4ade80"
                    else:
                        lookup_status.value = f"NORAD {norad_id} not found on CelesTrak."
                        lookup_status.color = "#f87171"
                except Exception as ex:
                    reason = getattr(ex, "reason", ex)
                    lookup_status.value = f"Lookup error: {str(reason)[:45]}"
                    lookup_status.color = "#f87171"
                page.update()

            threading.Thread(target=_do_lookup, daemon=True).start()

        def add_sat_click(ev):
            if not tf_norad.value or not tf_norad.value.strip().isdigit():
                lookup_status.value = "Valid numeric NORAD ID is required."
                lookup_status.color = "#f87171"
                page.update()
                return
            norad_id = int(tf_norad.value.strip())
            name = (tf_name.value or f"SAT-{norad_id}").strip().upper()
            try:
                dn = float(tf_dn.value.strip())
            except Exception:
                dn = 145.800
            try:
                up = float(tf_up.value.strip())
            except Exception:
                up = 0.0
            tone = (tf_tone.value or "None").strip()
            mode = (tf_mode.value or "FM Voice").strip()

            new_sat = {
                "name": name,
                "norad": norad_id,
                "up": up,
                "dn": dn,
                "tone": tone,
                "mode": mode,
                "enabled": True,
            }
            state["sats"].append(new_sat)
            new_idx = len(state["sats"]) - 1
            state["selected_sat_idx"] = new_idx
            sat_dropdown.options = build_dropdown_options()
            sat_dropdown.value = str(new_idx)
            save_config()

            hide_dialog(page, dlg)
            show_toast(page, f"Added {name} (NORAD {norad_id})!")

            def _fetch_new():
                if norad_id not in state["tles"]:
                    fetch_single_norad_tle(norad_id)
                else:
                    rebuild_satobjs()
                    recompute_passes()
                refresh_ui()

            threading.Thread(target=_fetch_new, daemon=True).start()

        dlg = ft.AlertDialog(
            title=ft.Text("Add / Manage Satellites"),
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ft.Container(tf_norad, expand=True),
                            make_button("Lookup", on_click=lookup_norad_click, bgcolor="#0284c7", color="#ffffff", height=40),
                        ],
                        spacing=8,
                    ),
                    lookup_status,
                    tf_name,
                    ft.Row(
                        [
                            ft.Container(tf_dn, expand=True),
                            ft.Container(tf_up, expand=True),
                        ],
                        spacing=8,
                    ),
                    ft.Row(
                        [
                            ft.Container(tf_tone, expand=True),
                            ft.Container(tf_mode, expand=True),
                        ],
                        spacing=8,
                    ),
                    ft.Divider(),
                    ft.Text("Active Satellite Roster", weight=ft.FontWeight.BOLD, size=13, color="#38bdf8"),
                    sat_toggle_col,
                ],
                tight=True,
                scroll=ft.ScrollMode.AUTO,
                spacing=8,
            ),
            actions=[
                ft.TextButton("Close", on_click=lambda ev: hide_dialog(page, dlg)),
                make_button("Add Satellite", on_click=add_sat_click, bgcolor="#16a34a", color="#ffffff"),
            ],
        )
        show_dialog(page, dlg)

    def open_qso_dialog(e):
        s = state["sats"][state["selected_sat_idx"]]
        their_call = ft.TextField(label="Worked Callsign", autofocus=True, capitalization=ft.TextCapitalization.CHARACTERS)
        their_grid = ft.TextField(label="Their Grid (e.g. FN31)", capitalization=ft.TextCapitalization.CHARACTERS)
        rst_sent = ft.TextField(label="RST Sent", value="59", width=110)
        rst_rcvd = ft.TextField(label="RST Rcvd", value="59", width=110)

        def save_qso(ev):
            if not their_call.value:
                return
            entry = {
                "utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                "sat": s["name"],
                "mode": s["mode"],
                "my_call": state["callsign"],
                "my_grid": state["grid"],
                "their_call": their_call.value.strip().upper(),
                "their_grid": their_grid.value.strip().upper(),
                "rst_s": rst_sent.value.strip(),
                "rst_r": rst_rcvd.value.strip(),
            }
            state["qsos"].insert(0, entry)
            try:
                with open(QSO_LOG_FILE, "w") as f:
                    json.dump(state["qsos"], f, indent=2)
            except Exception:
                pass
            hide_dialog(page, dlg)
            show_toast(page, f"Logged QSO with {entry['their_call']} on {s['name']}!")

        dlg = ft.AlertDialog(
            title=ft.Text(f"Log QSO - {s['name']}"),
            content=ft.Column([
                their_call,
                their_grid,
                ft.Row([rst_sent, rst_rcvd], spacing=10),
            ], tight=True),
            actions=[
                ft.TextButton("Cancel", on_click=lambda ev: hide_dialog(page, dlg)),
                make_button("Save QSO", on_click=save_qso, bgcolor="#16a34a", color="#ffffff"),
            ],
        )
        show_dialog(page, dlg)

    def open_settings_dialog(e):
        tf_call = ft.TextField(label="Callsign", value=state["callsign"])
        tf_grid = ft.TextField(label="Maidenhead Grid", value=state["grid"])
        tf_minel = ft.TextField(label="Min Pass Elevation (°)", value=str(state["min_el"]))
        sw_cat = ft.Switch(label="Enable Rigctld CAT Doppler", value=state["cat_enabled"])
        tf_ip = ft.TextField(label="Rigctld Host IP", value=state["cat_ip"])
        tf_port = ft.TextField(label="Rigctld Port", value=str(state["cat_port"]))

        async def on_gps_click(ev):
            if HAS_GEO:
                try:
                    geo = fg.Geolocator()
                    pos = await geo.get_current_position()
                    if pos:
                        lat, lon = pos.latitude, pos.longitude
                        g = latlon_to_grid(lat, lon)
                        tf_grid.value = g
                        state["lat"], state["lon"], state["grid"] = lat, lon, g
                        page.update()
                        return
                except Exception:
                    pass

            def _ip_geo():
                try:
                    raw_ip = fetch_url_text("https://ipwho.is/", timeout=6)
                    d = json.loads(raw_ip)
                    if d.get("success"):
                        lat, lon = float(d["latitude"]), float(d["longitude"])
                        g = latlon_to_grid(lat, lon)
                        tf_grid.value = g
                        state["lat"], state["lon"], state["grid"] = lat, lon, g
                        page.update()
                except Exception:
                    pass

            threading.Thread(target=_ip_geo, daemon=True).start()

        def save_settings(ev):
            state["callsign"] = tf_call.value.strip().upper() or "WSNS675"
            g = tf_grid.value.strip()
            if len(g) >= 4:
                state["grid"] = g
                state["lat"], state["lon"] = grid_to_latlon(g)
            try:
                state["min_el"] = float(tf_minel.value)
            except ValueError:
                pass
            state["cat_enabled"] = sw_cat.value
            state["cat_ip"] = tf_ip.value.strip() or "192.168.1.100"
            try:
                state["cat_port"] = int(tf_port.value)
            except ValueError:
                pass
            save_config()
            recompute_passes()
            hide_dialog(page, dlg)
            refresh_ui()

        dlg = ft.AlertDialog(
            title=ft.Text("Station & Rig Settings"),
            content=ft.Column([
                tf_call,
                ft.Row([
                    ft.Container(tf_grid, expand=True),
                    make_button("GPS", on_click=on_gps_click, bgcolor="#0284c7", color="#ffffff"),
                ], spacing=8),
                tf_minel,
                ft.Divider(),
                sw_cat,
                tf_ip,
                tf_port,
            ], tight=True, scroll=ft.ScrollMode.AUTO),
            actions=[
                ft.TextButton("Cancel", on_click=lambda ev: hide_dialog(page, dlg)),
                make_button("Save", on_click=save_settings, bgcolor="#0284c7", color="#ffffff"),
            ],
        )
        show_dialog(page, dlg)

    def open_logbook_dialog(e):
        if not state["qsos"]:
            items = [ft.Text("No QSOs logged yet.", color="#94a3b8")]
        else:
            items = []
            for q in state["qsos"][:30]:
                items.append(
                    ft.Container(
                        padding=pad_all(8),
                        border_radius=6,
                        bgcolor="#1e293b",
                        content=ft.Column([
                            ft.Text(f"{q['their_call']} ({q.get('their_grid','')}) - {q['sat']}", weight=ft.FontWeight.BOLD, size=13),
                            ft.Text(f"{q['utc']} UTC | {q['mode']} | {q['rst_s']}/{q['rst_r']}", size=11, color="#94a3b8"),
                        ], spacing=2),
                    )
                )
        dlg = ft.AlertDialog(
            title=ft.Text(f"QSO Logbook ({len(state['qsos'])})"),
            content=ft.Column(items, tight=True, scroll=ft.ScrollMode.AUTO, spacing=6),
            actions=[ft.TextButton("Close", on_click=lambda ev: hide_dialog(page, dlg))],
        )
        show_dialog(page, dlg)

    def refresh_ui():
        now_utc = datetime.now(timezone.utc)
        now_local = datetime.now()

        hdr_station.value = f"{state['callsign']} | {state['grid']} ({state['lat']:.2f}, {state['lon']:.2f})"
        hdr_wx.value = f"Kp: {state['kp']} | SFI: {state['sfi']} | Sky: {state['sky']}"
        diag_suffix = f" | {state['net_diag']}" if state["net_diag"] not in ("OK", "Starting...") else ""
        hdr_tle.value = f"{state['tle_status']}{diag_suffix} | {now_local.strftime('%I:%M:%S %p')}"

        active_now = []
        if HAS_SGP4:
            for s in state["sats"]:
                if not s.get("enabled", True):
                    continue
                obj = state["satobjs"].get(int(s["norad"]))
                if obj:
                    lk = sat_look_angles(obj, now_utc, state["lat"], state["lon"])
                    if lk and lk["el"] > 0:
                        active_now.append({"name": s["name"], "az": lk["az"], "el": lk["el"], "rr": lk["rr"], "sat": s})

        next_p = state["passes"][0] if state["passes"] else None
        build_radar_graphics(active_now, next_p)

        if active_now:
            names = ", ".join([f"{a['name']} ({a['el']:.0f}°)" for a in active_now])
            radar_status_txt.value = f"OVERHEAD NOW: {names}"
            radar_status_txt.color = "#4ade80"
        elif next_p:
            diff = int((next_p["aos"] - now_utc).total_seconds())
            if diff > 0:
                mins, secs = divmod(diff, 60)
                hrs, mins = divmod(mins, 60)
                t_str = f"{hrs}h {mins}m {secs}s" if hrs else f"{mins}m {secs}s"
                radar_status_txt.value = f"Next AOS: {next_p['name']} in {t_str} (Max {next_p['max_el']:.0f}°)"
            else:
                radar_status_txt.value = f"Pass Active: {next_p['name']}"
            radar_status_txt.color = "#38bdf8"
        else:
            radar_status_txt.value = "No upcoming passes in 12h window"
            radar_status_txt.color = "#94a3b8"

        sel_sat = state["sats"][state["selected_sat_idx"]]
        sel_obj = state["satobjs"].get(int(sel_sat["norad"])) if HAS_SGP4 else None
        if sel_obj:
            lk = sat_look_angles(sel_obj, now_utc, state["lat"], state["lon"])
            if lk:
                up_d, dn_d = calc_doppler(sel_sat["up"], sel_sat["dn"], lk["rr"])
                doppler_dn_txt.value = f"DN: {dn_d:.4f} MHz" if dn_d > 0 else "DN: N/A"
                doppler_up_txt.value = f"UP: {up_d:.4f} MHz" if up_d > 0 else "UP: RX Only"
                doppler_meta_txt.value = f"Tone: {sel_sat['tone']} | Az: {lk['az']:.0f}° | El: {lk['el']:.1f}° | {sel_sat['mode']}"
                if lk["el"] > 0:
                    send_cat_freq(dn_d, up_d)
        else:
            doppler_dn_txt.value = f"DN: {sel_sat['dn']:.4f} MHz"
            doppler_up_txt.value = f"UP: {sel_sat['up']:.4f} MHz"
            doppler_meta_txt.value = f"Tone: {sel_sat['tone']} | Waiting for TLE..."

        pass_rows = []
        for p in state["passes"][:8]:
            aos_loc = p["aos"].astimezone().strftime("%I:%M %p")
            los_loc = p["los"].astimezone().strftime("%I:%M %p")
            dur = int((p["los"] - p["aos"]).total_seconds() // 60)
            is_active = p["aos"] <= now_utc <= p["los"]
            bg = "#14532d" if is_active else "#1e293b"
            bdr = "#22c55e" if is_active else "#334155"

            def make_select_handler(s_idx):
                def _h(ev):
                    state["selected_sat_idx"] = s_idx
                    sat_dropdown.value = str(s_idx)
                    refresh_ui()
                return _h

            pass_rows.append(
                ft.Container(
                    padding=pad_sym(10, 8),
                    border_radius=8,
                    bgcolor=bg,
                    border=border_all(1, bdr),
                    on_click=make_select_handler(p["sat_idx"]),
                    content=ft.Row(
                        [
                            ft.Column(
                                [
                                    ft.Text(p["name"], weight=ft.FontWeight.BOLD, size=14, color="#f8fafc"),
                                    ft.Text(f"{aos_loc} - {los_loc} ({dur}m) | {p['mode']}", size=11, color="#cbd5e1"),
                                ],
                                spacing=2,
                                expand=True,
                            ),
                            ft.Column(
                                [
                                    ft.Text(f"Max {p['max_el']:.0f}°", weight=ft.FontWeight.BOLD, size=13, color="#38bdf8"),
                                    ft.Text(f"Az {p['max_az']:.0f}°", size=11, color="#94a3b8"),
                                ],
                                horizontal_alignment=ft.CrossAxisAlignment.END,
                                spacing=2,
                            ),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                )
            )
        if not pass_rows:
            pass_rows.append(ft.Text("Computing satellite passes...", color="#94a3b8", size=12))
        pass_list_col.controls = pass_rows
        page.update()

    def manual_refresh(e):
        def _run():
            state["tle_status"] = "Refreshing..."
            refresh_ui()
            fetch_tles()
            fetch_weather()
            refresh_ui()
        threading.Thread(target=_run, daemon=True).start()

    # ==========================================
    # BUILD MAIN PAGE LAYOUT (FULL WIDTH SAFEAREA)
    # ==========================================
    header_card = ft.Container(
        padding=pad_all(12),
        bgcolor="#101522",
        border=border_all(1, "#1e293b"),
        border_radius=10,
        content=ft.Column(
            [
                ft.Row(
                    [
                        ft.Column([hdr_station, hdr_wx, hdr_tle], spacing=2, expand=True),
                        ft.Row(
                            [
                                make_button("Log", on_click=open_logbook_dialog, bgcolor="#334155", color="#f8fafc", height=34),
                                make_button("Setup", on_click=open_settings_dialog, bgcolor="#0284c7", color="#ffffff", height=34),
                            ],
                            spacing=6,
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                )
            ],
            spacing=4,
        ),
    )

    radar_card = ft.Container(
        padding=pad_all(12),
        bgcolor="#101522",
        border=border_all(1, "#1e293b"),
        border_radius=10,
        content=ft.Column(
            [
                ft.Row([radar_stack], alignment=ft.MainAxisAlignment.CENTER),
                radar_status_txt,
            ],
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            spacing=8,
        ),
    )

    doppler_card = ft.Container(
        padding=pad_all(12),
        bgcolor="#101522",
        border=border_all(1, "#1e293b"),
        border_radius=10,
        content=ft.Column(
            [
                ft.Row(
                    [
                        sat_dropdown,
                        make_button("+ Sat", on_click=open_add_sat_dialog, bgcolor="#0284c7", color="#ffffff", height=40),
                        make_button("Log QSO", on_click=open_qso_dialog, bgcolor="#16a34a", color="#ffffff", height=40),
                    ],
                    spacing=6,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                doppler_dn_txt,
                doppler_up_txt,
                doppler_meta_txt,
            ],
            spacing=6,
        ),
    )

    passes_card = ft.Container(
        padding=pad_all(12),
        bgcolor="#101522",
        border=border_all(1, "#1e293b"),
        border_radius=10,
        content=ft.Column(
            [
                ft.Row(
                    [
                        ft.Text("Upcoming Passes (Next 12h)", weight=ft.FontWeight.BOLD, size=14, color="#f8fafc", expand=True),
                        make_button("Refresh", on_click=manual_refresh, bgcolor="#334155", color="#f8fafc", height=30),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                ),
                pass_list_col,
            ],
            spacing=8,
        ),
    )

    main_scroll_col = ft.Column(
        [
            header_card,
            radar_card,
            doppler_card,
            passes_card,
        ],
        spacing=10,
        scroll=ft.ScrollMode.AUTO,
        expand=True,
    )

    page.add(
        ft.SafeArea(
            content=ft.Container(
                content=main_scroll_col,
                padding=pad_all(10),
                expand=True,
            ),
            expand=True,
        )
    )

    # Render fallback TLE passes immediately on startup before background fetch runs
    state["tles"].update(FALLBACK_TLES)
    rebuild_satobjs()
    recompute_passes()
    refresh_ui()

    def bg_worker():
        fetch_tles()
        fetch_weather()
        refresh_ui()

        while True:
            time.sleep(2.0)
            now = time.time()
            if now - state["last_tle_fetch"] > 21600:
                fetch_tles()
            if now - state["last_wx_fetch"] > 900:
                fetch_weather()
            try:
                refresh_ui()
            except Exception:
                pass

    threading.Thread(target=bg_worker, daemon=True).start()

if __name__ == "__main__":
    if hasattr(ft, "run"):
        ft.run(main)
    else:
        ft.app(target=main)
