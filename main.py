#!/usr/bin/env python3
"""
HamSatNative-v6.py - 100% Native Standalone Mobile & Desktop App (Flet 1.0+ Compatible)
Includes One-Tap Native GPS (flet-geolocator) + IP/Fallback Location for Desktop

Run on Windows/Linux/Mac:
  python HamSatNative-v6.py

Build as a standalone Android APK:
  Update build_apk.ps1 to copy HamSatNative-v6.py -> src\main.py
"""

import flet as ft
import flet.canvas as cv
import urllib.request
import ssl
import json
import math
import time
import os
import re
import threading
from datetime import datetime, timezone
from sgp4.api import Satrec, jday

# Optional native Geolocator (flet-geolocator)
try:
    import flet_geolocator as ftg
    HAS_FTG = True
except ImportError:
    ftg = getattr(ft, "Geolocator", None)
    HAS_FTG = ftg is not None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TLE_FILE = os.path.join(BASE_DIR, "hamsat_native_tle.json")
STATION_FILE = os.path.join(BASE_DIR, "hamsat_native_station.json")
LOG_FILE = os.path.join(BASE_DIR, "hamsat_native_log.adi")

DEFAULT_STATION = {
    "callsign": "WSNS675",
    "lat": 38.9517,
    "lon": -92.3341,
    "alt_m": 230.0,
    "min_el": 10.0
}

SATELLITES = [
    {"name": "ISS (ZARYA)", "norad": 25544, "dn": 145.800, "up": 145.990, "tone": "67.0", "mode": "FM Voice / SSTV", "cat": "FM"},
    {"name": "ISS APRS",    "norad": 25544, "dn": 145.825, "up": 145.825, "tone": "None", "mode": "1200bd Packet", "cat": "DATA"},
    {"name": "SO-50",       "norad": 27607, "dn": 436.795, "up": 145.850, "tone": "67.0", "mode": "FM Voice (74.4 arm)", "cat": "FM"},
    {"name": "AO-91",       "norad": 43017, "dn": 145.960, "up": 435.250, "tone": "67.0", "mode": "FM Voice", "cat": "FM"},
    {"name": "AO-123",      "norad": 61781, "dn": 435.400, "up": 145.850, "tone": "67.0", "mode": "FM Voice", "cat": "FM"},
    {"name": "SO-131",      "norad": 62391, "dn": 436.500, "up": 145.880, "tone": "67.0", "mode": "FM Voice", "cat": "FM"},
    {"name": "PO-101",      "norad": 43678, "dn": 145.900, "up": 437.500, "tone": "141.3", "mode": "FM Voice", "cat": "FM"},
    {"name": "CAS-3H",      "norad": 40908, "dn": 437.200, "up": 145.875, "tone": "None", "mode": "FM / CW", "cat": "FM"},
    {"name": "RS-44",       "norad": 44909, "dn": 435.640, "up": 145.965, "tone": "None", "mode": "Linear SSB", "cat": "LINEAR"},
    {"name": "AO-73",       "norad": 39444, "dn": 145.935, "up": 435.150, "tone": "None", "mode": "Linear SSB", "cat": "LINEAR"},
    {"name": "METEOR-M2 3", "norad": 57166, "dn": 137.900, "up": 0.0,     "tone": "None", "mode": "LRPT WX Image", "cat": "WX"},
    {"name": "METEOR-M2 4", "norad": 59051, "dn": 137.900, "up": 0.0,     "tone": "None", "mode": "LRPT WX Image", "cat": "WX"},
    {"name": "HUBBLE (HST)","norad": 20580, "dn": 0.0,     "up": 0.0,     "tone": "None", "mode": "Visual Only", "cat": "VIS"}
]

tle_cache = {}
satrec_cache = {}
wx_cache = {"kp": "--", "sfi": "--", "clouds": "--", "temp": "--"}
state_lock = threading.Lock()


def border_all(width, color):
    if hasattr(ft, "Border") and hasattr(ft.Border, "all"):
        return ft.Border.all(width, color)
    return ft.border.all(width, color)


def border_bottom(width, color):
    if hasattr(ft, "Border") and hasattr(ft.Border, "only"):
        return ft.Border.only(bottom=ft.BorderSide(width, color))
    return ft.border.only(bottom=ft.BorderSide(width, color))


def pad_sym(horizontal=0, vertical=0):
    if hasattr(ft, "Padding") and hasattr(ft.Padding, "symmetric"):
        return ft.Padding.symmetric(horizontal=horizontal, vertical=vertical)
    return ft.padding.symmetric(horizontal=horizontal, vertical=vertical)


def load_station():
    if os.path.exists(STATION_FILE):
        try:
            with open(STATION_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                merged = DEFAULT_STATION.copy()
                merged.update(data)
                return merged
        except Exception:
            pass
    return DEFAULT_STATION.copy()


def save_station(data):
    try:
        with open(STATION_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass


station = load_station()


def latlon_to_grid(lat, lon):
    lon += 180.0
    lat += 90.0
    f1 = chr(ord('A') + int(lon // 20))
    f2 = chr(ord('A') + int(lat // 10))
    s1 = str(int((lon % 20) // 2))
    s2 = str(int(lat % 10))
    sub1 = chr(ord('a') + int((lon - int(lon // 2) * 2) * 12))
    sub2 = chr(ord('a') + int((lat - int(lat)) * 24))
    return f"{f1}{f2}{s1}{s2}{sub1}{sub2}"


def fetch_url_text(url, timeout=10):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) HamSatNative/1.0",
            "Accept": "application/json, text/xml, text/plain, */*"
        }
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except ssl.SSLError:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.read().decode("utf-8", errors="ignore")


def parse_tle_block(text):
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    parsed = {}
    i = 0
    while i < len(lines) - 1:
        if lines[i].startswith("1 ") and lines[i+1].startswith("2 "):
            l1, l2 = lines[i], lines[i+1]
            try:
                norad = int(l1[2:7].strip())
                parsed[norad] = (l1, l2)
            except ValueError:
                pass
            i += 2
        else:
            i += 1
    return parsed


def update_tles():
    sources = [
        "https://www.amsat.org/tle/current/nasabare.txt",
        "https://celestrak.org/NORAD/elements/gp.php?GROUP=amateur&FORMAT=tle",
        "https://celestrak.org/NORAD/elements/gp.php?GROUP=weather&FORMAT=tle",
        "https://celestrak.org/NORAD/elements/gp.php?CATNR=20580&FORMAT=tle"
    ]
    new_tles = {}
    for url in sources:
        try:
            txt = fetch_url_text(url, timeout=10)
            new_tles.update(parse_tle_block(txt))
        except Exception:
            pass

    if new_tles:
        with state_lock:
            for norad, (l1, l2) in new_tles.items():
                tle_cache[str(norad)] = [l1, l2]
                try:
                    satrec_cache[norad] = Satrec.twoline2rv(l1, l2)
                except Exception:
                    pass
        try:
            with open(TLE_FILE, "w", encoding="utf-8") as f:
                json.dump({"updated": time.time(), "tles": tle_cache}, f)
        except Exception:
            pass
    return len(new_tles)


def load_cached_tles():
    if os.path.exists(TLE_FILE):
        try:
            with open(TLE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                tles = data.get("tles", {})
                with state_lock:
                    for k, (l1, l2) in tles.items():
                        tle_cache[k] = [l1, l2]
                        try:
                            satrec_cache[int(k)] = Satrec.twoline2rv(l1, l2)
                        except Exception:
                            pass
        except Exception:
            pass


def update_weather():
    kp_val = wx_cache["kp"]
    sfi_val = wx_cache["sfi"]
    cloud_val = wx_cache["clouds"]
    temp_val = wx_cache["temp"]

    try:
        kp_json = json.loads(fetch_url_text("https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json", 10))
        if isinstance(kp_json, list) and len(kp_json) > 1:
            last = kp_json[-1]
            if isinstance(last, dict):
                raw_kp = last.get("Kp") or last.get("kp") or last.get("kp_index")
                if raw_kp is not None:
                    kp_val = f"{float(raw_kp):.1f}".rstrip("0").rstrip(".")
            elif isinstance(last, list) and len(last) > 1:
                kp_val = f"{float(last[1]):.1f}".rstrip("0").rstrip(".")
    except Exception:
        pass

    try:
        sfi_json = json.loads(fetch_url_text("https://services.swpc.noaa.gov/products/summary/10cm-flux.json", 10))
        if isinstance(sfi_json, dict):
            for k, v in sfi_json.items():
                if k.lower() in ("flux", "f107", "sfi", "solar_flux") and v not in (None, ""):
                    sfi_val = str(v).strip()
                    break
    except Exception:
        pass

    if sfi_val == "--":
        try:
            flux30 = json.loads(fetch_url_text("https://services.swpc.noaa.gov/products/10cm-flux-30-day.json", 10))
            if isinstance(flux30, list) and len(flux30) > 1:
                last = flux30[-1]
                if isinstance(last, dict):
                    for k, v in last.items():
                        if k.lower() in ("flux", "f107", "sfi") and v not in (None, ""):
                            sfi_val = str(v).strip()
                            break
                elif isinstance(last, list) and len(last) > 1:
                    sfi_val = str(last[1]).strip()
        except Exception:
            pass

    if sfi_val == "--":
        try:
            dsd_txt = fetch_url_text("https://services.swpc.noaa.gov/text/daily-solar-indices.txt", 10)
            for line in reversed(dsd_txt.splitlines()):
                line = line.strip()
                if line and line[0].isdigit():
                    parts = line.split()
                    if len(parts) >= 4 and parts[3].isdigit():
                        sfi_val = parts[3]
                        break
        except Exception:
            pass

    if kp_val == "--" or sfi_val == "--":
        for h_url in ("http://www.hamqsl.com/solarxml.php", "https://www.hamqsl.com/solarxml.php"):
            try:
                xml_txt = fetch_url_text(h_url, 10)
                if kp_val == "--":
                    m_kp = re.search(r"<kindex>\s*([^<]+)\s*</kindex>", xml_txt, re.IGNORECASE)
                    if m_kp and m_kp.group(1).strip():
                        kp_val = m_kp.group(1).strip()
                if sfi_val == "--":
                    m_sf = re.search(r"<solarflux>\s*([^<]+)\s*</solarflux>", xml_txt, re.IGNORECASE)
                    if m_sf and m_sf.group(1).strip():
                        sfi_val = m_sf.group(1).strip()
                if kp_val != "--" and sfi_val != "--":
                    break
            except Exception:
                pass

    try:
        lat, lon = station["lat"], station["lon"]
        w_url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m,cloud_cover&temperature_unit=fahrenheit"
        w_json = json.loads(fetch_url_text(w_url, 10))
        curr = w_json.get("current", {})
        if "cloud_cover" in curr:
            cloud_val = f"{curr['cloud_cover']}%"
        if "temperature_2m" in curr:
            temp_val = f"{round(curr['temperature_2m'])}°F"
    except Exception:
        pass

    with state_lock:
        wx_cache["kp"] = kp_val
        wx_cache["sfi"] = sfi_val
        wx_cache["clouds"] = cloud_val
        wx_cache["temp"] = temp_val


def compute_az_el_range(sat, dt_utc, obs_lat, obs_lon, obs_alt_m):
    jd, fr = jday(dt_utc.year, dt_utc.month, dt_utc.day, dt_utc.hour, dt_utc.minute, dt_utc.second + dt_utc.microsecond / 1e6)
    e, r, v = sat.sgp4(jd, fr)
    if e != 0:
        return None

    d = (jd - 2451545.0) + fr
    gmst = (280.46061837 + 360.98564736629 * d) % 360.0
    theta = math.radians(gmst)
    cos_t, sin_t = math.cos(theta), math.sin(theta)

    x_ecf = cos_t * r[0] + sin_t * r[1]
    y_ecf = -sin_t * r[0] + cos_t * r[1]
    z_ecf = r[2]

    vx_ecf = cos_t * v[0] + sin_t * v[1] + 7.292115e-5 * y_ecf
    vy_ecf = -sin_t * v[0] + cos_t * v[1] - 7.292115e-5 * x_ecf
    vz_ecf = v[2]

    a = 6378.137
    f = 1.0 / 298.257223563
    e2 = f * (2.0 - f)
    lat_r = math.radians(obs_lat)
    lon_r = math.radians(obs_lon)
    sin_lat, cos_lat = math.sin(lat_r), math.cos(lat_r)
    sin_lon, cos_lon = math.sin(lon_r), math.cos(lon_r)
    N = a / math.sqrt(1.0 - e2 * sin_lat * sin_lat)
    alt_km = obs_alt_m / 1000.0

    ox = (N + alt_km) * cos_lat * cos_lon
    oy = (N + alt_km) * cos_lat * sin_lon
    oz = (N * (1.0 - e2) + alt_km) * sin_lat

    dx, dy, dz = x_ecf - ox, y_ecf - oy, z_ecf - oz

    south = sin_lat * cos_lon * dx + sin_lat * sin_lon * dy - cos_lat * dz
    east  = -sin_lon * dx + cos_lon * dy
    up    = cos_lat * cos_lon * dx + cos_lat * sin_lon * dy + sin_lat * dz

    rng = math.sqrt(south*south + east*east + up*up)
    el = math.degrees(math.asin(max(-1.0, min(1.0, up / rng))))
    az = (math.degrees(math.atan2(east, -south)) + 360.0) % 360.0

    rr = (dx * vx_ecf + dy * vy_ecf + dz * vz_ecf) / rng
    return az, el, rng, rr


def predict_next_pass(sat, now_ts, obs_lat, obs_lon, obs_alt_m, min_el):
    step = 20
    in_pass = False
    aos_ts = None
    max_el = -90.0
    track = []

    for offset in range(0, 86400, step):
        t = now_ts + offset
        dt = datetime.fromtimestamp(t, tz=timezone.utc)
        res = compute_az_el_range(sat, dt, obs_lat, obs_lon, obs_alt_m)
        if not res:
            continue
        az, el, rng, rr = res
        if el > 0:
            if not in_pass:
                in_pass = True
                aos_ts = t
                max_el = el
                track = [[round(az, 1), round(el, 1)]]
            else:
                if el > max_el:
                    max_el = el
                if offset % 40 == 0:
                    track.append([round(az, 1), round(el, 1)])
        else:
            if in_pass:
                if max_el >= min_el:
                    return {
                        "aos": aos_ts,
                        "los": t,
                        "max_el": round(max_el, 1),
                        "track": track
                    }
                in_pass = False
                aos_ts = None
                max_el = -90.0
                track = []
    return None


def compute_all_satellites():
    now_ts = time.time()
    dt_now = datetime.fromtimestamp(now_ts, tz=timezone.utc)
    obs_lat = station["lat"]
    obs_lon = station["lon"]
    obs_alt = station["alt_m"]
    min_el = station["min_el"]
    c_kms = 299792.458

    results = []
    with state_lock:
        for s in SATELLITES:
            norad = s["norad"]
            sat = satrec_cache.get(norad)
            if not sat:
                continue
            pos = compute_az_el_range(sat, dt_now, obs_lat, obs_lon, obs_alt)
            if not pos:
                continue
            az, el, rng, rr = pos

            dn_base = s["dn"]
            up_base = s["up"]
            dn_dop = round(dn_base * (1.0 - rr / c_kms), 4) if dn_base > 0 else 0.0
            up_dop = round(up_base * (1.0 + rr / c_kms), 4) if up_base > 0 else 0.0

            nxt = predict_next_pass(sat, now_ts, obs_lat, obs_lon, obs_alt, min_el)
            results.append({
                "name": s["name"],
                "norad": norad,
                "cat": s["cat"],
                "mode": s["mode"],
                "tone": s["tone"],
                "az": round(az, 1),
                "el": round(el, 1),
                "range_km": round(rng),
                "dn_base": dn_base,
                "up_base": up_base,
                "dn_dop": dn_dop,
                "up_dop": up_dop,
                "active": el > 0,
                "next_pass": nxt
            })

    results.sort(key=lambda x: (
        0 if x["active"] else 1,
        -x["el"] if x["active"] else (x["next_pass"]["aos"] if x["next_pass"] else 9999999999)
    ))
    return now_ts, results


def fmt_countdown(sec):
    if sec <= 0:
        return "NOW"
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    if h > 0:
        return f"{h}h {m}m"
    return f"{m:02d}:{s:02d}"


def make_btn(label, on_click, primary=False):
    if hasattr(ft, "Button"):
        return ft.Button(
            content=label,
            on_click=on_click,
            bgcolor="#0284c7" if primary else "#1e293b",
            color="#ffffff" if primary else "#e2e8f0",
        )
    return ft.ElevatedButton(
        text=label,
        on_click=on_click,
        bgcolor="#0284c7" if primary else "#1e293b",
        color="#ffffff" if primary else "#e2e8f0",
    )


def show_dialog(page, dlg):
    if hasattr(page, "show_dialog"):
        page.show_dialog(dlg)
    elif hasattr(page, "open"):
        page.open(dlg)
    else:
        page.dialog = dlg
        dlg.open = True
        page.update()


def close_dialog(page, dlg):
    if hasattr(page, "pop_dialog"):
        page.pop_dialog()
    elif hasattr(page, "close"):
        page.close(dlg)
    else:
        dlg.open = False
        page.update()


def show_snack(page, msg):
    sb = ft.SnackBar(content=ft.Text(msg))
    if hasattr(page, "show_dialog"):
        page.show_dialog(sb)
    elif hasattr(page, "open"):
        page.open(sb)
    else:
        page.snack_bar = sb
        sb.open = True
        page.update()


def main(page: ft.Page):
    page.title = "HamSat Native"
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = "#0b101b"
    page.padding = 0
    page.window.width = 430
    page.window.height = 860

    app_state = {
        "selected": "ISS (ZARYA)",
        "filter": "ALL",
        "running": True
    }

    # Header Controls
    hdr_call = ft.Text(f"HAMSAT // {station['callsign']}", size=16, weight=ft.FontWeight.BOLD, color="#38bdf8")
    hdr_qth = ft.Text(
        f"Grid: {latlon_to_grid(station['lat'], station['lon'])} ({station['lat']:.2f}, {station['lon']:.2f})",
        size=11, color="#94a3b8"
    )

    def apply_new_qth(lat, lon, alt=230.0, source_label="GPS"):
        station["lat"] = round(float(lat), 5)
        station["lon"] = round(float(lon), 5)
        station["alt_m"] = float(alt or 230.0)
        save_station(station)
        grid = latlon_to_grid(station["lat"], station["lon"])
        hdr_qth.value = f"Grid: {grid} ({station['lat']:.2f}, {station['lon']:.2f})"
        threading.Thread(target=update_weather, daemon=True).start()
        show_snack(page, f"{source_label} Updated: Grid {grid} ({station['lat']:.3f}, {station['lon']:.3f})")
        page.update()

    # Initialize Native Geolocator Service (flet-geolocator)
    geo_service = None
    if HAS_FTG:
        try:
            geo_cls = getattr(ftg, "Geolocator", ftg)
            geo_service = geo_cls()
            if hasattr(page, "services") and isinstance(page.services, list):
                page.services.append(geo_service)
            elif hasattr(page, "overlay"):
                page.overlay.append(geo_service)
        except Exception:
            geo_service = None

    async def on_gps_click(e):
        show_snack(page, "Acquiring satellite GPS fix...")
        # 1. Try native Android/iOS Geolocator first
        if geo_service is not None:
            try:
                if hasattr(geo_service, "request_permission"):
                    await geo_service.request_permission()
                pos = await geo_service.get_current_position()
                if pos and getattr(pos, "latitude", None) is not None:
                    apply_new_qth(
                        pos.latitude,
                        pos.longitude,
                        getattr(pos, "altitude", 230.0),
                        source_label="GPS Fix"
                    )
                    return
            except Exception:
                pass

        # 2. Desktop / Fallback IP Geolocation if running on Windows without GPS hardware
        try:
            ip_txt = fetch_url_text("http://ip-api.com/json/?fields=status,lat,lon,city,regionName", 6)
            ip_data = json.loads(ip_txt)
            if ip_data.get("status") == "success":
                loc_name = f"{ip_data.get('city', 'Net')}, {ip_data.get('regionName', '')}".strip(", ")
                apply_new_qth(ip_data["lat"], ip_data["lon"], 230.0, source_label=f"Net QTH ({loc_name})")
                return
        except Exception:
            pass

        show_snack(page, "GPS unavailable. Check Android Location permissions or enter coords in Settings.")

    # Weather Bar Controls
    wx_kp = ft.Text("--", weight=ft.FontWeight.BOLD, color="#38bdf8", size=12)
    wx_sfi = ft.Text("--", weight=ft.FontWeight.BOLD, color="#38bdf8", size=12)
    wx_sky = ft.Text("--", weight=ft.FontWeight.BOLD, color="#38bdf8", size=12)
    wx_tmp = ft.Text("--", weight=ft.FontWeight.BOLD, color="#38bdf8", size=12)

    # Radar Canvas
    radar_canvas = cv.Canvas(width=280, height=280, shapes=[])

    # Selected Satellite Banner Controls
    sel_name = ft.Text("Syncing Satellites...", size=15, weight=ft.FontWeight.BOLD, color="#e2e8f0")
    sel_sub = ft.Text("Fetching orbital TLE data...", size=11, color="#94a3b8")
    sel_rx = ft.Text("---.---- MHz", size=16, weight=ft.FontWeight.BOLD, font_family="monospace", color="#22c55e")
    sel_tx = ft.Text("---.---- MHz", size=16, weight=ft.FontWeight.BOLD, font_family="monospace", color="#f59e0b")

    sat_list_col = ft.Column(spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)

    # --- Dialogs ---
    qso_call_in = ft.TextField(label="Worked Callsign", capitalization=ft.TextCapitalization.CHARACTERS)
    qso_grid_in = ft.TextField(label="Their Grid Square", capitalization=ft.TextCapitalization.CHARACTERS)
    qso_note_in = ft.TextField(label="Signal Report / Notes", value="59 / 59 FM Sat")

    def save_qso(e):
        call = (qso_call_in.value or "").strip().upper()
        if not call:
            return
        grid = (qso_grid_in.value or "").strip().upper()
        note = (qso_note_in.value or "").strip()
        sat_name = app_state["selected"]
        freq_txt = sel_rx.value.split(" ")[0]
        if "---" in freq_txt or "VISUAL" in freq_txt:
            freq_txt = "0.0000"

        now = datetime.now(timezone.utc)
        adif_line = (
            f"<CALL:{len(call)}>{call} "
            f"<QSO_DATE:8>{now.strftime('%Y%m%d')} <TIME_ON:6>{now.strftime('%H%M%S')} "
            f"<SAT_NAME:{len(sat_name)}>{sat_name} <PROP_MODE:3>SAT "
            f"<FREQ:{len(freq_txt)}>{freq_txt} <GRIDSQUARE:{len(grid)}>{grid} "
            f"<STATION_CALLSIGN:{len(station['callsign'])}>{station['callsign']} "
            f"<MY_GRIDSQUARE:6>{latlon_to_grid(station['lat'], station['lon'])} "
            f"<COMMENT:{len(note)}>{note} <EOR>\n"
        )
        write_hdr = not os.path.exists(LOG_FILE)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            if write_hdr:
                f.write("HamSatNative ADIF Export\n<EOH>\n")
            f.write(adif_line)

        qso_call_in.value = ""
        close_dialog(page, qso_dialog)
        show_snack(page, f"Saved QSO with {call} to ADIF log!")

    qso_dialog = ft.AlertDialog(
        title=ft.Text("Log Satellite QSO"),
        content=ft.Column([qso_call_in, qso_grid_in, qso_note_in], tight=True, width=320),
        actions=[
            ft.TextButton("Cancel", on_click=lambda e: close_dialog(page, qso_dialog)),
            make_btn("Save ADIF", save_qso, primary=True),
        ],
    )

    # Settings Dialog
    set_call_in = ft.TextField(label="Your Callsign", value=station["callsign"])
    set_lat_in = ft.TextField(label="Latitude", value=str(station["lat"]))
    set_lon_in = ft.TextField(label="Longitude", value=str(station["lon"]))
    set_el_in = ft.TextField(label="Min Pass Elevation (deg)", value=str(station["min_el"]))

    def save_settings(e):
        try:
            station["callsign"] = (set_call_in.value or "WSNS675").strip().upper()
            station["lat"] = float(set_lat_in.value)
            station["lon"] = float(set_lon_in.value)
            station["min_el"] = float(set_el_in.value)
            save_station(station)
            hdr_call.value = f"HAMSAT // {station['callsign']}"
            hdr_qth.value = f"Grid: {latlon_to_grid(station['lat'], station['lon'])} ({station['lat']:.2f}, {station['lon']:.2f})"
            threading.Thread(target=update_weather, daemon=True).start()
        except ValueError:
            pass
        close_dialog(page, settings_dialog)

    def sync_tle_click(e):
        close_dialog(page, settings_dialog)
        show_snack(page, "Syncing TLEs & Space Weather...")
        threading.Thread(target=update_tles, daemon=True).start()
        threading.Thread(target=update_weather, daemon=True).start()

    settings_dialog = ft.AlertDialog(
        title=ft.Text("Station Settings"),
        content=ft.Column([
            set_call_in, set_lat_in, set_lon_in, set_el_in,
            ft.OutlinedButton("Force TLE & Weather Sync", on_click=sync_tle_click)
        ], tight=True, width=320),
        actions=[
            ft.TextButton("Cancel", on_click=lambda e: close_dialog(page, settings_dialog)),
            make_btn("Save", save_settings, primary=True),
        ],
    )

    def open_settings(e):
        set_call_in.value = station["callsign"]
        set_lat_in.value = str(station["lat"])
        set_lon_in.value = str(station["lon"])
        set_el_in.value = str(station["min_el"])
        show_dialog(page, settings_dialog)

    # Logs Dialog
    logs_col = ft.Column(scroll=ft.ScrollMode.AUTO, height=280, width=320)
    logs_dialog = ft.AlertDialog(
        title=ft.Text("ADIF QSO Logs"),
        content=logs_col,
        actions=[ft.TextButton("Close", on_click=lambda e: close_dialog(page, logs_dialog))]
    )

    def open_logs(e):
        logs_col.controls.clear()
        if os.path.exists(LOG_FILE):
            with open(LOG_FILE, "r", encoding="utf-8") as f:
                lines = [l.strip() for l in f if "<CALL:" in l]
            if lines:
                for line in reversed(lines):
                    logs_col.controls.append(
                        ft.Container(
                            content=ft.Text(line, size=11, font_family="monospace"),
                            bgcolor="#0b101b", padding=8, border_radius=6
                        )
                    )
            else:
                logs_col.controls.append(ft.Text("No QSOs logged yet.", color="#94a3b8"))
        else:
            logs_col.controls.append(ft.Text("No QSOs logged yet.", color="#94a3b8"))
        show_dialog(page, logs_dialog)

    def draw_radar(sat):
        w, h = 280, 280
        cx, cy = w / 2, h / 2
        R = w * 0.41

        grid_paint = ft.Paint(color="#1e293b", stroke_width=1.5, style=ft.PaintingStyle.STROKE)
        shapes = [
            cv.Circle(cx, cy, R, paint=ft.Paint(color="#0f172a", style=ft.PaintingStyle.FILL)),
            cv.Circle(cx, cy, R, paint=grid_paint),
            cv.Circle(cx, cy, R * (2/3), paint=grid_paint),
            cv.Circle(cx, cy, R * (1/3), paint=grid_paint),
            cv.Line(cx - R, cy, cx + R, cy, paint=grid_paint),
            cv.Line(cx, cy - R, cx, cy + R, paint=grid_paint),
            cv.Text(cx - 5, cy - R - 18, "N", style=ft.TextStyle(color="#64748b", size=12, weight=ft.FontWeight.BOLD)),
            cv.Text(cx - 4, cy + R + 4, "S", style=ft.TextStyle(color="#64748b", size=12, weight=ft.FontWeight.BOLD)),
            cv.Text(cx - R - 16, cy - 7, "W", style=ft.TextStyle(color="#64748b", size=12, weight=ft.FontWeight.BOLD)),
            cv.Text(cx + R + 6, cy - 7, "E", style=ft.TextStyle(color="#64748b", size=12, weight=ft.FontWeight.BOLD)),
        ]

        def to_xy(az, el):
            r = R * (1.0 - max(0.0, el) / 90.0)
            rad = math.radians(az - 90.0)
            return cx + r * math.cos(rad), cy + r * math.sin(rad)

        if sat and sat["next_pass"] and len(sat["next_pass"]["track"]) > 1:
            pts = [to_xy(p[0], p[1]) for p in sat["next_pass"]["track"]]
            track_color = "#22c55e" if sat["active"] else "#38bdf8"
            shapes.append(
                cv.Path(
                    [cv.Path.MoveTo(pts[0][0], pts[0][1])] + [cv.Path.LineTo(p[0], p[1]) for p in pts[1:]],
                    paint=ft.Paint(color=track_color, stroke_width=2.5, style=ft.PaintingStyle.STROKE)
                )
            )
            shapes.append(cv.Circle(pts[0][0], pts[0][1], 4, paint=ft.Paint(color="#38bdf8")))

        if sat and sat["el"] > 0:
            sx, sy = to_xy(sat["az"], sat["el"])
            shapes.append(cv.Circle(sx, sy, 7, paint=ft.Paint(color="#22c55e")))
            shapes.append(cv.Circle(sx, sy, 7, paint=ft.Paint(color="#ffffff", stroke_width=2, style=ft.PaintingStyle.STROKE)))

        radar_canvas.shapes = shapes

    # Filter Chips
    filter_row = ft.Row(scroll=ft.ScrollMode.AUTO, spacing=6)

    def make_chip(label, code):
        def on_tap(e):
            app_state["filter"] = code
            for c in filter_row.controls:
                c.bgcolor = "#38bdf8" if c.data == code else "#131c2e"
                c.content.color = "#090e17" if c.data == code else "#94a3b8"
            page.update()

        return ft.Container(
            data=code,
            content=ft.Text(label, size=12, weight=ft.FontWeight.BOLD, color="#090e17" if code == "ALL" else "#94a3b8"),
            bgcolor="#38bdf8" if code == "ALL" else "#131c2e",
            border=border_all(1, "#23314d"),
            border_radius=20,
            padding=pad_sym(horizontal=12, vertical=5),
            on_click=on_tap
        )

    for lbl, cd in [("All", "ALL"), ("FM Voice", "FM"), ("Linear", "LINEAR"), ("Weather", "WX"), ("APRS", "DATA"), ("Visual", "VIS")]:
        filter_row.controls.append(make_chip(lbl, cd))

    # Build Layout
    page.add(
        # Header with One-Tap GPS Button
        ft.Container(
            bgcolor="#0f172a",
            padding=pad_sym(horizontal=12, vertical=10),
            border=border_bottom(1, "#23314d"),
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Column([hdr_call, hdr_qth], spacing=2, expand=True),
                    ft.Row([
                        make_btn("GPS", on_gps_click, primary=True),
                        ft.OutlinedButton("Logs", on_click=open_logs),
                        ft.OutlinedButton("Set", on_click=open_settings),
                    ], spacing=4)
                ]
            )
        ),
        # Weather Bar
        ft.Container(
            bgcolor="#111827",
            padding=pad_sym(horizontal=10, vertical=6),
            border=border_bottom(1, "#23314d"),
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_AROUND,
                controls=[
                    ft.Row([ft.Text("Kp:", size=12, color="#94a3b8"), wx_kp], spacing=4),
                    ft.Row([ft.Text("SFI:", size=12, color="#94a3b8"), wx_sfi], spacing=4),
                    ft.Row([ft.Text("Sky:", size=12, color="#94a3b8"), wx_sky], spacing=4),
                    ft.Row([ft.Text("Temp:", size=12, color="#94a3b8"), wx_tmp], spacing=4),
                ]
            )
        ),
        # Radar + Selected Satellite Panel
        ft.Container(
            padding=pad_sym(horizontal=12, vertical=8),
            content=ft.Column(
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=8,
                controls=[
                    radar_canvas,
                    ft.Container(
                        bgcolor="#131c2e",
                        border=border_all(1, "#23314d"),
                        border_radius=10,
                        padding=10,
                        content=ft.Column([
                            ft.Row(
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                controls=[
                                    ft.Column([sel_name, sel_sub], spacing=2, expand=True),
                                    make_btn("+ Log QSO", lambda e: show_dialog(page, qso_dialog), primary=True)
                                ]
                            ),
                            ft.Row([
                                ft.Container(
                                    expand=True, bgcolor="#0b1120", padding=8, border_radius=8,
                                    border=border_all(1, "#1e293b"),
                                    content=ft.Column([
                                        ft.Text("RX DOWNLINK", size=10, color="#94a3b8"),
                                        sel_rx
                                    ], spacing=2)
                                ),
                                ft.Container(
                                    expand=True, bgcolor="#0b1120", padding=8, border_radius=8,
                                    border=border_all(1, "#1e293b"),
                                    content=ft.Column([
                                        ft.Text("TX UPLINK", size=10, color="#94a3b8"),
                                        sel_tx
                                    ], spacing=2)
                                ),
                            ], spacing=8)
                        ], spacing=8)
                    ),
                    filter_row
                ]
            )
        ),
        # Satellite List
        ft.Container(
            padding=pad_sym(horizontal=12),
            expand=True,
            content=sat_list_col
        )
    )

    def ui_loop():
        load_cached_tles()
        threading.Thread(target=update_tles, daemon=True).start()
        threading.Thread(target=update_weather, daemon=True).start()
        last_wx = time.time()

        while app_state["running"]:
            if time.time() - last_wx > 1800:
                last_wx = time.time()
                threading.Thread(target=update_weather, daemon=True).start()

            with state_lock:
                wx_kp.value = wx_cache["kp"]
                wx_sfi.value = wx_cache["sfi"]
                wx_sky.value = wx_cache["clouds"]
                wx_tmp.value = wx_cache["temp"]

            now_ts, sats = compute_all_satellites()
            if sats:
                sel_sat = next((s for s in sats if s["name"] == app_state["selected"]), sats[0])
                app_state["selected"] = sel_sat["name"]

                sel_name.value = f"{sel_sat['name']} ({sel_sat['mode']})"
                if sel_sat["active"]:
                    sel_sub.value = f"LIVE: Az {sel_sat['az']}° | El {sel_sat['el']}° | Range {sel_sat['range_km']} km"
                elif sel_sat["next_pass"]:
                    t_aos = datetime.fromtimestamp(sel_sat["next_pass"]["aos"]).strftime("%I:%M %p")
                    sel_sub.value = f"Next AOS: {t_aos} (Max El {sel_sat['next_pass']['max_el']}°)"
                else:
                    sel_sub.value = "Below Horizon"

                sel_rx.value = f"{sel_sat['dn_dop']:.4f} MHz" if sel_sat["dn_base"] > 0 else "VISUAL / NO RX"
                tone_s = f" [{sel_sat['tone']}]" if sel_sat["tone"] != "None" else ""
                sel_tx.value = f"{sel_sat['up_dop']:.4f} MHz{tone_s}" if sel_sat["up_base"] > 0 else "RX ONLY"

                draw_radar(sel_sat)

                cards = []
                for s in sats:
                    if app_state["filter"] != "ALL" and s["cat"] != app_state["filter"]:
                        continue

                    is_sel = (s["name"] == sel_sat["name"])
                    if s["active"]:
                        right_ctrl = ft.Column([
                            ft.Container(
                                content=ft.Text("AOS LIVE", size=10, weight=ft.FontWeight.BOLD, color="#052e16"),
                                bgcolor="#22c55e", padding=pad_sym(horizontal=6, vertical=2), border_radius=4
                            ),
                            ft.Text(f"Az {s['az']}° | El {s['el']}°", size=11, color="#94a3b8")
                        ], horizontal_alignment=ft.CrossAxisAlignment.END, spacing=2)
                    elif s["next_pass"]:
                        diff = s["next_pass"]["aos"] - now_ts
                        t_str = datetime.fromtimestamp(s["next_pass"]["aos"]).strftime("%I:%M %p")
                        right_ctrl = ft.Column([
                            ft.Text(f"T-{fmt_countdown(diff)}", size=13, weight=ft.FontWeight.BOLD, font_family="monospace", color="#38bdf8"),
                            ft.Text(f"{t_str} | Max {s['next_pass']['max_el']}°", size=11, color="#94a3b8")
                        ], horizontal_alignment=ft.CrossAxisAlignment.END, spacing=2)
                    else:
                        right_ctrl = ft.Text(f"No pass >{station['min_el']}°", size=11, color="#94a3b8")

                    freq_hint = f"RX {s['dn_dop']:.3f}" if s["dn_base"] > 0 else s["mode"]

                    def make_card_click(name):
                        return lambda e: app_state.update({"selected": name})

                    cards.append(
                        ft.Container(
                            bgcolor="#112224" if s["active"] else "#131c2e",
                            border=border_all(2 if is_sel else 1, "#38bdf8" if is_sel else "#23314d"),
                            border_radius=10,
                            padding=10,
                            on_click=make_card_click(s["name"]),
                            content=ft.Row(
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                controls=[
                                    ft.Column([
                                        ft.Text(s["name"], size=14, weight=ft.FontWeight.BOLD, color="#e2e8f0"),
                                        ft.Text(f"{s['mode']} • {freq_hint}", size=11, color="#94a3b8")
                                    ], spacing=2),
                                    right_ctrl
                                ]
                            )
                        )
                    )
                sat_list_col.controls = cards

            try:
                page.update()
            except Exception:
                break
            time.sleep(1.0)

    threading.Thread(target=ui_loop, daemon=True).start()


if __name__ == "__main__":
    if hasattr(ft, "run"):
        ft.run(main)
    else:
        ft.app(target=main)
