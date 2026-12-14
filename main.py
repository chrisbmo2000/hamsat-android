import asyncio
import json
import math
import os
import re
import ssl
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone

import flet as ft
import flet.canvas as cv
from sgp4.api import Satrec, jday

try:
    import flet_geolocator as ftg
    HAS_GEOLOCATOR = True
except Exception:
    ftg = None
    HAS_GEOLOCATOR = False


def get_storage_dir():
    for env_key in ("FLET_APP_STORAGE_DATA", "ANDROID_DATA"):
        val = os.environ.get(env_key)
        if val and os.path.isdir(val):
            return val
    return os.path.dirname(os.path.abspath(__file__))


BASE_DIR = get_storage_dir()
STATION_FILE = os.path.join(BASE_DIR, "hamsat_native_station.json")
TLE_CACHE_FILE = os.path.join(BASE_DIR, "hamsat_native_tle.json")
ADIF_FILE = os.path.join(BASE_DIR, "hamsat_native_log.adi")

DEFAULT_STATION = {
    "callsign": "WSNS675",
    "lat": 38.5767,
    "lon": -92.1735,
    "alt": 210.0,
    "min_el": 10.0,
}

SATELLITES = [
    {"name": "ISS (ZARYA)", "norad": 25544, "down_mhz": 145.800, "up_mhz": 145.990, "mode": "FM Voice / APRS"},
    {"name": "SO-50", "norad": 27607, "down_mhz": 436.795, "up_mhz": 145.850, "mode": "FM Tone 67.0Hz"},
    {"name": "AO-91", "norad": 43017, "down_mhz": 145.960, "up_mhz": 435.250, "mode": "FM Tone 67.0Hz"},
    {"name": "AO-92", "norad": 43137, "down_mhz": 145.880, "up_mhz": 435.350, "mode": "FM Tone 67.0Hz"},
    {"name": "PO-101 (DIWATA-2)", "norad": 43678, "down_mhz": 145.900, "up_mhz": 437.500, "mode": "FM Tone 141.3Hz"},
    {"name": "LILACSAT-2", "norad": 40908, "down_mhz": 437.200, "up_mhz": 144.350, "mode": "FM / Telemetry"},
    {"name": "AO-7", "norad": 7530, "down_mhz": 145.950, "up_mhz": 432.150, "mode": "Linear SSB/CW"},
    {"name": "FO-29", "norad": 24278, "down_mhz": 435.850, "up_mhz": 145.950, "mode": "Linear SSB/CW"},
    {"name": "METEOR M2-3", "norad": 57166, "down_mhz": 137.900, "up_mhz": 0.0, "mode": "LRPT Weather"},
    {"name": "METEOR M2-4", "norad": 59051, "down_mhz": 137.900, "up_mhz": 0.0, "mode": "LRPT Weather"},
    {"name": "HUBBLE (HST)", "norad": 20580, "down_mhz": 0.0, "up_mhz": 0.0, "mode": "Visual Only"},
]

TLE_SOURCES = [
    "https://www.amsat.org/tle/current/nasabare.txt",
    "https://celestrak.org/NORAD/elements/gp.php?GROUP=amateur&FORMAT=tle",
    "https://celestrak.org/NORAD/elements/gp.php?GROUP=stations&FORMAT=tle",
    "https://celestrak.org/NORAD/elements/gp.php?GROUP=weather&FORMAT=tle",
    "https://celestrak.org/NORAD/elements/gp.php?GROUP=visual&FORMAT=tle",
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) HamSatNative/1.1"
}


def http_get_text(url, timeout=10):
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except Exception:
        ctx = ssl._create_unverified_context()
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.read().decode("utf-8", errors="ignore")


def border_all(width, color):
    if hasattr(ft, "Border") and hasattr(ft.Border, "all"):
        return ft.Border.all(width, color)
    return ft.border.all(width, color)


def border_bottom(width, color):
    if hasattr(ft, "Border") and hasattr(ft, "BorderSide"):
        return ft.Border(bottom=ft.BorderSide(width, color))
    return ft.border.only(bottom=ft.border.BorderSide(width, color))


def pad_sym(horizontal=0, vertical=0):
    if hasattr(ft, "Padding") and hasattr(ft.Padding, "symmetric"):
        return ft.Padding.symmetric(horizontal=horizontal, vertical=vertical)
    return ft.padding.symmetric(horizontal=horizontal, vertical=vertical)


def pad_only(left=0, top=0, right=0, bottom=0):
    if hasattr(ft, "Padding") and hasattr(ft.Padding, "only"):
        return ft.Padding.only(left=left, top=top, right=right, bottom=bottom)
    return ft.padding.only(left=left, top=top, right=right, bottom=bottom)


def open_dialog_compat(page, dlg):
    if hasattr(page, "show_dialog"):
        page.show_dialog(dlg)
    else:
        page.dialog = dlg
        dlg.open = True
        page.update()


def close_dialog_compat(page, dlg=None):
    if hasattr(page, "pop_dialog"):
        page.pop_dialog()
    elif dlg is not None:
        dlg.open = False
        page.update()


def latlon_to_grid(lat, lon):
    lon_adj = lon + 180.0
    lat_adj = lat + 90.0
    f1 = chr(ord("A") + int(lon_adj // 20))
    f2 = chr(ord("A") + int(lat_adj // 10))
    s1 = str(int((lon_adj % 20) // 2))
    s2 = str(int((lat_adj % 10) // 1))
    sub1 = chr(ord("a") + int(((lon_adj % 2) / 2.0) * 24))
    sub2 = chr(ord("a") + int(((lat_adj % 1) / 1.0) * 24))
    return f"{f1}{f2}{s1}{s2}{sub1}{sub2}"


def load_station():
    if os.path.exists(STATION_FILE):
        try:
            with open(STATION_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                merged = dict(DEFAULT_STATION)
                merged.update(data)
                return merged
        except Exception:
            pass
    return dict(DEFAULT_STATION)


def save_station(st):
    with open(STATION_FILE, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=2)


def parse_tle_text(raw, tle_map):
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    i = 0
    while i < len(lines) - 1:
        if lines[i].startswith("1 ") and lines[i + 1].startswith("2 "):
            l1, l2 = lines[i], lines[i + 1]
            try:
                norad = int(l1[2:7].strip())
                tle_map[str(norad)] = {"l1": l1, "l2": l2}
            except ValueError:
                pass
            i += 2
        elif i < len(lines) - 2 and lines[i + 1].startswith("1 ") and lines[i + 2].startswith("2 "):
            l1, l2 = lines[i + 1], lines[i + 2]
            try:
                norad = int(l1[2:7].strip())
                tle_map[str(norad)] = {"l1": l1, "l2": l2}
            except ValueError:
                pass
            i += 3
        else:
            i += 1


def fetch_tles(force=False):
    if not force and os.path.exists(TLE_CACHE_FILE):
        try:
            with open(TLE_CACHE_FILE, "r", encoding="utf-8") as f:
                cached = json.load(f)
                if time.time() - cached.get("ts", 0) < 21600 and cached.get("tles"):
                    return cached["tles"]
        except Exception:
            pass

    tle_map = {}
    for url in TLE_SOURCES:
        try:
            raw = http_get_text(url, timeout=8)
            parse_tle_text(raw, tle_map)
        except Exception:
            continue

    if tle_map:
        try:
            with open(TLE_CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump({"ts": time.time(), "tles": tle_map}, f)
        except Exception:
            pass
        return tle_map

    if os.path.exists(TLE_CACHE_FILE):
        try:
            with open(TLE_CACHE_FILE, "r", encoding="utf-8") as f:
                return json.load(f).get("tles", {})
        except Exception:
            pass
    return {}


def observer_ecf(lat_deg, lon_deg, alt_m):
    a = 6378.137
    f = 1.0 / 298.257223563
    e2 = f * (2.0 - f)
    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)
    alt_km = alt_m / 1000.0
    sin_lat = math.sin(lat)
    cos_lat = math.cos(lat)
    n = a / math.sqrt(1.0 - e2 * sin_lat * sin_lat)
    x = (n + alt_km) * cos_lat * math.cos(lon)
    y = (n + alt_km) * cos_lat * math.sin(lon)
    z = (n * (1.0 - e2) + alt_km) * sin_lat
    return x, y, z


def gmst_rad(jd_ut1):
    tut1 = (jd_ut1 - 2451545.0) / 36525.0
    gmst_sec = (
        67310.54841
        + (876600.0 * 3600.0 + 8640184.812866) * tut1
        + 0.093104 * tut1 * tut1
        - 6.2e-6 * tut1 * tut1 * tut1
    )
    return math.radians((gmst_sec / 240.0) % 360.0)


def compute_look_angles(satrec, dt_utc, lat_deg, lon_deg, alt_m):
    jd, fr = jday(
        dt_utc.year, dt_utc.month, dt_utc.day,
        dt_utc.hour, dt_utc.minute, dt_utc.second + dt_utc.microsecond / 1e6,
    )
    err, r_teme, v_teme = satrec.sgp4(jd, fr)
    if err != 0:
        return None

    theta = gmst_rad(jd + fr)
    cos_t = math.cos(theta)
    sin_t = math.sin(theta)
    omega_e = 7.2921151467e-5

    rx = cos_t * r_teme[0] + sin_t * r_teme[1]
    ry = -sin_t * r_teme[0] + cos_t * r_teme[1]
    rz = r_teme[2]

    vx = cos_t * v_teme[0] + sin_t * v_teme[1] + omega_e * ry
    vy = -sin_t * v_teme[0] + cos_t * v_teme[1] - omega_e * rx
    vz = v_teme[2]

    ox, oy, oz = observer_ecf(lat_deg, lon_deg, alt_m)
    dx, dy, dz = rx - ox, ry - oy, rz - oz

    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)
    sin_lat, cos_lat = math.sin(lat), math.cos(lat)
    sin_lon, cos_lon = math.sin(lon), math.cos(lon)

    south = sin_lat * cos_lon * dx + sin_lat * sin_lon * dy - cos_lat * dz
    east = -sin_lon * dx + cos_lon * dy
    up = cos_lat * cos_lon * dx + cos_lat * sin_lon * dy + sin_lat * dz

    rng = math.sqrt(south * south + east * east + up * up)
    if rng == 0:
        return None
    el = math.degrees(math.asin(max(-1.0, min(1.0, up / rng))))
    az = (math.degrees(math.atan2(east, -south)) + 360.0) % 360.0

    los_x, los_y, los_z = dx / rng, dy / rng, dz / rng
    range_rate = vx * los_x + vy * los_y + vz * los_z

    return {"az": az, "el": el, "range_km": rng, "range_rate_kms": range_rate}


def doppler_freqs(down_mhz, up_mhz, range_rate_kms):
    c_kms = 299792.458
    factor = range_rate_kms / c_kms
    rx = down_mhz * (1.0 - factor) if down_mhz > 0 else 0.0
    tx = up_mhz * (1.0 + factor) if up_mhz > 0 else 0.0
    return rx, tx


def predict_next_pass(satrec, start_utc, lat_deg, lon_deg, alt_m, min_el=10.0):
    step = timedelta(seconds=30)
    end_utc = start_utc + timedelta(hours=18)
    t = start_utc
    in_pass = False
    aos = None
    max_el = -90.0
    aos_az = 0.0
    los_az = 0.0
    track = []

    while t <= end_utc:
        look = compute_look_angles(satrec, t, lat_deg, lon_deg, alt_m)
        if look:
            el = look["el"]
            if el >= 0:
                if not in_pass:
                    in_pass = True
                    aos = t
                    aos_az = look["az"]
                    max_el = el
                    track = []
                if el > max_el:
                    max_el = el
                los_az = look["az"]
                if len(track) < 120:
                    track.append([round(look["az"], 1), round(el, 1)])
            else:
                if in_pass:
                    if max_el >= min_el:
                        return {
                            "aos": aos,
                            "los": t,
                            "max_el": round(max_el, 1),
                            "aos_az": round(aos_az, 0),
                            "los_az": round(los_az, 0),
                            "track": track,
                        }
                    in_pass = False
                    aos = None
                    max_el = -90.0
                    track = []
        t += step
    return None


def main(page: ft.Page):
    page.title = "HamSat Native"
    page.bgcolor = "#0b1220"
    page.theme_mode = ft.ThemeMode.DARK
    page.padding = 0
    page.scroll = ft.ScrollMode.AUTO

    # Configure edge-to-edge / safe-area status bar clearance on Android & iOS
    try:
        if hasattr(page, "window") and hasattr(page.window, "title_bar_hidden"):
            page.window.title_bar_hidden = False
    except Exception:
        pass

    state = {
        "station": load_station(),
        "tles": {},
        "satrecs": {},
        "passes": {},
        "selected": "ISS (ZARYA)",
        "weather": {"kp": "--", "sfi": "--", "sky": "--", "temp": "--"},
        "last_tle_sync": 0,
        "last_wx_sync": 0,
    }

    geolocator = None
    if HAS_GEOLOCATOR:
        try:
            geolocator = ftg.Geolocator(
                configuration=ftg.GeolocatorConfiguration(
                    accuracy=ftg.GeolocatorPositionAccuracy.HIGH
                )
            )
            if hasattr(page, "overlay"):
                page.overlay.append(geolocator)
            elif hasattr(page, "services"):
                page.services.append(geolocator)
        except Exception:
            geolocator = None

    def show_snack(msg, bg="#1e3a8a"):
        sb = ft.SnackBar(content=ft.Text(msg, color="#ffffff"), bgcolor=bg)
        if hasattr(page, "show_dialog"):
            page.show_dialog(sb)
        else:
            page.snack_bar = sb
            sb.open = True
            page.update()

    # Header controls
    station_sub = ft.Text("", size=11, color="#94a3b8")
    wx_kp = ft.Text("Kp: --", size=11, weight=ft.FontWeight.BOLD, color="#38bdf8")
    wx_sfi = ft.Text("SFI: --", size=11, weight=ft.FontWeight.BOLD, color="#38bdf8")
    wx_sky = ft.Text("Sky: --", size=11, weight=ft.FontWeight.BOLD, color="#38bdf8")
    wx_temp = ft.Text("Temp: --", size=11, weight=ft.FontWeight.BOLD, color="#38bdf8")

    # Selected sat controls
    sel_title = ft.Text("ISS (ZARYA)", size=16, weight=ft.FontWeight.BOLD, color="#f8fafc")
    sel_mode = ft.Text("FM Voice / APRS", size=11, color="#94a3b8")
    sel_status = ft.Text("BELOW HORIZON", size=11, weight=ft.FontWeight.BOLD, color="#94a3b8")
    val_az_el = ft.Text("-- / --", size=13, weight=ft.FontWeight.BOLD, color="#f8fafc")
    val_next = ft.Text("--", size=13, weight=ft.FontWeight.BOLD, color="#f8fafc")
    val_rx = ft.Text("---.---", size=13, weight=ft.FontWeight.BOLD, color="#34d399")
    val_tx = ft.Text("---.---", size=13, weight=ft.FontWeight.BOLD, color="#fbbf24")
    val_sub = ft.Text("Next AOS: --", size=11, color="#94a3b8")

    # Radar canvas
    radar_size = 250
    radar_canvas = cv.Canvas(width=radar_size, height=radar_size, shapes=[])

    # Satellite list container
    sat_list_col = ft.Column(spacing=6)

    def refresh_station_label():
        st = state["station"]
        grid = latlon_to_grid(st["lat"], st["lon"])
        station_sub.value = f"{st['callsign']} | {grid} ({st['lat']:.3f}, {st['lon']:.3f})"

    refresh_station_label()

    def build_radar_shapes(track, cur_az, cur_el):
        cx = radar_size / 2.0
        cy = radar_size / 2.0
        r_max = (radar_size / 2.0) - 22.0
        shapes = [
            cv.Circle(cx, cy, r_max, paint=ft.Paint(color="#070d19", style=ft.PaintingStyle.FILL)),
            cv.Circle(cx, cy, r_max, paint=ft.Paint(color="#334155", stroke_width=1.5, style=ft.PaintingStyle.STROKE)),
            cv.Circle(cx, cy, r_max * 2.0 / 3.0, paint=ft.Paint(color="#1e293b", stroke_width=1, style=ft.PaintingStyle.STROKE)),
            cv.Circle(cx, cy, r_max / 3.0, paint=ft.Paint(color="#1e293b", stroke_width=1, style=ft.PaintingStyle.STROKE)),
            cv.Line(cx, cy - r_max, cx, cy + r_max, paint=ft.Paint(color="#1e293b", stroke_width=1)),
            cv.Line(cx - r_max, cy, cx + r_max, cy, paint=ft.Paint(color="#1e293b", stroke_width=1)),
            cv.Text(cx - 5, 4, "N", style=ft.TextStyle(color="#94a3b8", size=11, weight=ft.FontWeight.BOLD)),
            cv.Text(cx - 4, radar_size - 17, "S", style=ft.TextStyle(color="#94a3b8", size=11, weight=ft.FontWeight.BOLD)),
            cv.Text(radar_size - 14, cy - 7, "E", style=ft.TextStyle(color="#94a3b8", size=11, weight=ft.FontWeight.BOLD)),
            cv.Text(4, cy - 7, "W", style=ft.TextStyle(color="#94a3b8", size=11, weight=ft.FontWeight.BOLD)),
        ]

        if track and len(track) > 1:
            pts = []
            for az, el in track:
                rad = math.radians(az)
                rr = ((90.0 - max(0.0, el)) / 90.0) * r_max
                pts.append(ft.Offset(cx + rr * math.sin(rad), cy - rr * math.cos(rad)))
            for idx in range(len(pts) - 1):
                shapes.append(
                    cv.Line(
                        pts[idx].x, pts[idx].y,
                        pts[idx + 1].x, pts[idx + 1].y,
                        paint=ft.Paint(color="#38bdf8", stroke_width=2.5),
                    )
                )
            shapes.append(cv.Circle(pts[0].x, pts[0].y, 4, paint=ft.Paint(color="#34d399", style=ft.PaintingStyle.FILL)))
            shapes.append(cv.Circle(pts[-1].x, pts[-1].y, 4, paint=ft.Paint(color="#f87171", style=ft.PaintingStyle.FILL)))

        if cur_el is not None and cur_el >= 0:
            rad = math.radians(cur_az)
            rr = ((90.0 - cur_el) / 90.0) * r_max
            sx = cx + rr * math.sin(rad)
            sy = cy - rr * math.cos(rad)
            shapes.append(cv.Circle(sx, sy, 8, paint=ft.Paint(color="#33fbbf24", style=ft.PaintingStyle.FILL)))
            shapes.append(cv.Circle(sx, sy, 5, paint=ft.Paint(color="#fbbf24", style=ft.PaintingStyle.FILL)))

        return shapes

    radar_canvas.shapes = build_radar_shapes([], None, None)

    def fetch_noaa_kp():
        try:
            raw = http_get_text("https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json", timeout=8)
            data = json.loads(raw)
            if isinstance(data, list) and len(data) >= 2:
                last = data[-1]
                if isinstance(last, dict):
                    for k in ("Kp", "kp", "estimated_kp", "kp_index"):
                        if k in last and last[k] is not None:
                            return f"{float(last[k]):.1f}"
                elif isinstance(last, (list, tuple)) and len(last) >= 2:
                    return f"{float(last[1]):.1f}"
        except Exception:
            pass
        return None

    def fetch_noaa_sfi():
        try:
            raw = http_get_text("https://services.swpc.noaa.gov/products/summary/10cm-flux.json", timeout=8)
            data = json.loads(raw)
            if isinstance(data, dict):
                for k, v in data.items():
                    if k.lower() in ("flux", "f107", "sfi", "solar_flux") and v is not None:
                        return str(int(round(float(v))))
            elif isinstance(data, list) and data:
                last = data[-1]
                if isinstance(last, dict):
                    for k, v in last.items():
                        if k.lower() in ("flux", "f107", "sfi", "solar_flux") and v is not None:
                            return str(int(round(float(v))))
        except Exception:
            pass

        try:
            raw = http_get_text("https://services.swpc.noaa.gov/products/10cm-flux-30-day.json", timeout=8)
            data = json.loads(raw)
            if isinstance(data, list) and len(data) >= 2:
                last = data[-1]
                if isinstance(last, dict):
                    for k, v in last.items():
                        if k.lower() in ("flux", "f107", "sfi") and v is not None:
                            return str(int(round(float(v))))
                elif isinstance(last, (list, tuple)) and len(last) >= 2:
                    return str(int(round(float(last[1]))))
        except Exception:
            pass

        try:
            raw = http_get_text("https://services.swpc.noaa.gov/text/daily-solar-indices.txt", timeout=8)
            for line in reversed(raw.splitlines()):
                line = line.strip()
                if not line or line.startswith("#") or line.startswith(":"):
                    continue
                parts = line.split()
                if len(parts) >= 4 and parts[0].isdigit() and parts[3].isdigit():
                    return parts[3]
        except Exception:
            pass
        return None

    def fetch_hamqsl_backup():
        for url in ("https://www.hamqsl.com/solarxml.php", "http://www.hamqsl.com/solarxml.php"):
            try:
                xml = http_get_text(url, timeout=8)
                kp_m = re.search(r"<kindex>\s*([^<]+?)\s*</kindex>", xml, re.IGNORECASE)
                sfi_m = re.search(r"<solarflux>\s*([^<]+?)\s*</solarflux>", xml, re.IGNORECASE)
                kp_v = f"{float(kp_m.group(1)):.1f}" if kp_m else None
                sfi_v = str(int(round(float(sfi_m.group(1))))) if sfi_m else None
                if kp_v or sfi_v:
                    return kp_v, sfi_v
            except Exception:
                continue
        return None, None

    def update_weather():
        kp_val = fetch_noaa_kp()
        sfi_val = fetch_noaa_sfi()
        if kp_val is None or sfi_val is None:
            hq_kp, hq_sfi = fetch_hamqsl_backup()
            if kp_val is None and hq_kp:
                kp_val = hq_kp
            if sfi_val is None and hq_sfi:
                sfi_val = hq_sfi
        if kp_val:
            state["weather"]["kp"] = kp_val
        if sfi_val:
            state["weather"]["sfi"] = sfi_val

        try:
            st = state["station"]
            url = (
                f"https://api.open-meteo.com/v1/forecast?latitude={st['lat']}&longitude={st['lon']}"
                "&current=temperature_2m,cloud_cover&temperature_unit=fahrenheit"
            )
            raw = http_get_text(url, timeout=8)
            cur = json.loads(raw).get("current", {})
            if "cloud_cover" in cur:
                state["weather"]["sky"] = f"{cur['cloud_cover']}%"
            if "temperature_2m" in cur:
                state["weather"]["temp"] = f"{round(cur['temperature_2m'])}F"
        except Exception:
            pass

    def sync_data(force_tle=False):
        tles = fetch_tles(force=force_tle)
        if tles:
            state["tles"] = tles
            satrecs = {}
            for sat in SATELLITES:
                entry = tles.get(str(sat["norad"]))
                if entry:
                    try:
                        satrecs[sat["name"]] = Satrec.twoline2rv(entry["l1"], entry["l2"])
                    except Exception:
                        pass
            state["satrecs"] = satrecs

        now_utc = datetime.now(timezone.utc)
        st = state["station"]
        passes = {}
        for sat in SATELLITES:
            sr = state["satrecs"].get(sat["name"])
            if sr:
                passes[sat["name"]] = predict_next_pass(sr, now_utc, st["lat"], st["lon"], st["alt"], st["min_el"])
        state["passes"] = passes
        update_weather()

    def select_sat(name):
        state["selected"] = name
        refresh_ui()

    def refresh_ui():
        now_utc = datetime.now(timezone.utc)
        now_local = datetime.now()
        st = state["station"]

        wx_kp.value = f"Kp: {state['weather']['kp']}"
        wx_sfi.value = f"SFI: {state['weather']['sfi']}"
        wx_sky.value = f"Sky: {state['weather']['sky']}"
        wx_temp.value = f"Temp: {state['weather']['temp']}"

        rows = []
        selected_sat = next((s for s in SATELLITES if s["name"] == state["selected"]), SATELLITES[0])

        for sat in SATELLITES:
            sr = state["satrecs"].get(sat["name"])
            look = compute_look_angles(sr, now_utc, st["lat"], st["lon"], st["alt"]) if sr else None
            nxt = state["passes"].get(sat["name"])
            active = look is not None and look["el"] >= 0

            if active:
                badge_txt = f"ACTIVE {look['el']:.0f}°"
                badge_bg = "#065f46"
                badge_fg = "#34d399"
            elif nxt:
                mins = max(0, int((nxt["aos"] - now_utc).total_seconds() // 60))
                badge_txt = f"in {mins}m ({nxt['max_el']:.0f}°)"
                badge_bg = "#1e293b"
                badge_fg = "#94a3b8"
            else:
                badge_txt = "No pass"
                badge_bg = "#1e293b"
                badge_fg = "#64748b"

            is_sel = sat["name"] == state["selected"]
            card = ft.Container(
                bgcolor="#162238" if is_sel else "#111a2e",
                border=border_all(1.5, "#38bdf8" if is_sel else "#1e293b"),
                border_radius=10,
                padding=pad_sym(horizontal=12, vertical=10),
                on_click=lambda e, n=sat["name"]: select_sat(n),
                content=ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    controls=[
                        ft.Column(
                            spacing=2,
                            controls=[
                                ft.Text(sat["name"], size=13, weight=ft.FontWeight.BOLD, color="#f8fafc"),
                                ft.Text(sat["mode"], size=11, color="#94a3b8"),
                            ],
                        ),
                        ft.Container(
                            bgcolor=badge_bg,
                            border_radius=12,
                            padding=pad_sym(horizontal=8, vertical=4),
                            content=ft.Text(badge_txt, size=11, weight=ft.FontWeight.BOLD, color=badge_fg),
                        ),
                    ],
                ),
            )
            rows.append(card)

            if is_sel:
                sel_title.value = sat["name"]
                sel_mode.value = f"{sat['mode']} | NORAD {sat['norad']}"
                if active and look:
                    rx, tx = doppler_freqs(sat["down_mhz"], sat["up_mhz"], look["range_rate_kms"])
                    sel_status.value = f"ACTIVE PASS • {look['range_km']:.0f} km"
                    sel_status.color = "#34d399"
                    val_az_el.value = f"{look['az']:.1f}° / {look['el']:.1f}°"
                    val_next.value = "IN VIEW"
                    val_rx.value = f"{rx:.3f} MHz" if rx > 0 else "Visual"
                    val_tx.value = f"{tx:.3f} MHz" if tx > 0 else "Rx Only"
                else:
                    sel_status.value = "BELOW HORIZON"
                    sel_status.color = "#94a3b8"
                    val_az_el.value = f"{look['az']:.0f}° / {look['el']:.0f}°" if look else "-- / --"
                    val_rx.value = f"{sat['down_mhz']:.3f} MHz" if sat["down_mhz"] > 0 else "Visual"
                    val_tx.value = f"{sat['up_mhz']:.3f} MHz" if sat["up_mhz"] > 0 else "Rx Only"
                    if nxt:
                        mins = max(0, int((nxt["aos"] - now_utc).total_seconds() // 60))
                        val_next.value = f"in {mins}m ({nxt['max_el']:.0f}°)"
                    else:
                        val_next.value = "None 18h"

                if nxt:
                    aos_loc = nxt["aos"].astimezone(now_local.tzinfo).strftime("%H:%M:%S")
                    los_loc = nxt["los"].astimezone(now_local.tzinfo).strftime("%H:%M:%S")
                    val_sub.value = f"AOS {aos_loc} ({nxt['aos_az']:.0f}°) → LOS {los_loc} ({nxt['los_az']:.0f}°)"
                else:
                    val_sub.value = "No pass above min elevation in next 18h"

                track = nxt["track"] if nxt else []
                cur_az = look["az"] if active and look else None
                cur_el = look["el"] if active and look else None
                radar_canvas.shapes = build_radar_shapes(track, cur_az, cur_el)

        sat_list_col.controls = rows
        page.update()

    async def on_gps_click(e):
        show_snack("Acquiring GPS fix...", "#1e3a8a")
        lat, lon, alt = None, None, None

        if geolocator is not None:
            try:
                if hasattr(geolocator, "request_permission"):
                    await geolocator.request_permission()
                pos = await geolocator.get_current_position()
                if pos is not None:
                    lat = float(pos.latitude)
                    lon = float(pos.longitude)
                    if getattr(pos, "altitude", None) is not None:
                        alt = float(pos.altitude)
            except Exception:
                lat, lon = None, None

        if lat is None or lon is None:
            try:
                raw = await asyncio.to_thread(http_get_text, "https://ipapi.co/json/", 6)
                geo = json.loads(raw)
                if "latitude" in geo and "longitude" in geo:
                    lat = float(geo["latitude"])
                    lon = float(geo["longitude"])
            except Exception:
                pass

        if lat is not None and lon is not None:
            state["station"]["lat"] = round(lat, 5)
            state["station"]["lon"] = round(lon, 5)
            if alt is not None:
                state["station"]["alt"] = round(alt, 1)
            save_station(state["station"])
            refresh_station_label()
            grid = latlon_to_grid(lat, lon)
            show_snack(f"GPS updated: {grid} ({lat:.4f}, {lon:.4f})", "#065f46")
            await asyncio.to_thread(sync_data, False)
            refresh_ui()
        else:
            show_snack("GPS unavailable — check Location permissions", "#991b1b")

    def open_settings(e):
        st = state["station"]
        tf_call = ft.TextField(label="Callsign", value=st["callsign"])
        tf_lat = ft.TextField(label="Latitude", value=str(st["lat"]))
        tf_lon = ft.TextField(label="Longitude", value=str(st["lon"]))
        tf_el = ft.TextField(label="Min Elevation (deg)", value=str(st["min_el"]))

        def save_clicked(ev):
            try:
                st["callsign"] = tf_call.value.strip().upper() or "N0CALL"
                st["lat"] = float(tf_lat.value)
                st["lon"] = float(tf_lon.value)
                st["min_el"] = float(tf_el.value)
                save_station(st)
                refresh_station_label()
                close_dialog_compat(page, dlg)
                show_snack("Station saved — recalculating passes...", "#065f46")
                threading.Thread(target=lambda: (sync_data(False), refresh_ui()), daemon=True).start()
            except ValueError:
                show_snack("Invalid latitude, longitude, or elevation", "#991b1b")

        def force_sync_clicked(ev):
            close_dialog_compat(page, dlg)
            show_snack("Syncing TLEs & Weather...", "#1e3a8a")
            threading.Thread(target=lambda: (sync_data(True), refresh_ui()), daemon=True).start()

        dlg = ft.AlertDialog(
            title=ft.Text("Station Settings"),
            content=ft.Column(tight=True, spacing=10, controls=[tf_call, tf_lat, tf_lon, tf_el]),
            actions=[
                ft.TextButton("Sync TLEs", on_click=force_sync_clicked),
                ft.TextButton("Cancel", on_click=lambda ev: close_dialog_compat(page, dlg)),
                ft.Button("Save", on_click=save_clicked),
            ],
        )
        open_dialog_compat(page, dlg)

    def open_log_qso(e):
        tf_call = ft.TextField(label="Worked Callsign (e.g. W1AW)", autofocus=True)
        tf_grid = ft.TextField(label="Their Grid (optional)")
        tf_rst = ft.TextField(label="RST Sent / Rcvd", value="59 / 59")

        def save_qso(ev):
            call = tf_call.value.strip().upper()
            if not call:
                show_snack("Enter a callsign to log", "#991b1b")
                return
            now = datetime.now(timezone.utc)
            st = state["station"]
            my_grid = latlon_to_grid(st["lat"], st["lon"])
            sat_name = state["selected"]
            their_grid = tf_grid.value.strip().upper()
            rst_parts = tf_rst.value.split("/")
            rst_s = rst_parts[0].strip() if rst_parts else "59"
            rst_r = rst_parts[1].strip() if len(rst_parts) > 1 else "59"

            rec = (
                f"<CALL:{len(call)}>{call} "
                f"<QSO_DATE:8>{now.strftime('%Y%m%d')} "
                f"<TIME_ON:6>{now.strftime('%H%M%S')} "
                f"<SAT_NAME:{len(sat_name)}>{sat_name} "
                f"<PROP_MODE:3>SAT "
                f"<MY_GRIDSQUARE:6>{my_grid} "
                f"<RST_SENT:{len(rst_s)}>{rst_s} "
                f"<RST_RCVD:{len(rst_r)}>{rst_r} "
            )
            if their_grid:
                rec += f"<GRIDSQUARE:{len(their_grid)}>{their_grid} "
            rec += "<EOR>\n"

            with open(ADIF_FILE, "a", encoding="utf-8") as f:
                f.write(rec)
            close_dialog_compat(page, dlg)
            show_snack(f"Logged {call} on {sat_name} ({my_grid})", "#065f46")

        dlg = ft.AlertDialog(
            title=ft.Text(f"Log QSO • {state['selected']}"),
            content=ft.Column(tight=True, spacing=10, controls=[tf_call, tf_grid, tf_rst]),
            actions=[
                ft.TextButton("Cancel", on_click=lambda ev: close_dialog_compat(page, dlg)),
                ft.Button("Save ADIF", on_click=save_qso),
            ],
        )
        open_dialog_compat(page, dlg)

    def open_view_logs(e):
        if os.path.exists(ADIF_FILE):
            with open(ADIF_FILE, "r", encoding="utf-8") as f:
                lines = [ln.strip() for ln in f.readlines() if ln.strip()]
            text = "

".join(reversed(lines[-25:])) if lines else "No QSOs logged yet."
        else:
            text = "No QSOs logged yet."

        dlg = ft.AlertDialog(
            title=ft.Text("ADIF QSO Log"),
            content=ft.Container(
                width=320,
                height=260,
                content=ft.Column(scroll=ft.ScrollMode.AUTO, controls=[ft.Text(text, size=11)]),
            ),
            actions=[ft.TextButton("Close", on_click=lambda ev: close_dialog_compat(page, dlg))],
        )
        open_dialog_compat(page, dlg)

    # Top bar wrapped in SafeArea + generous top padding so Android status bar never overlaps it
    header_bar = ft.Container(
        bgcolor="#0f172a",
        border=border_bottom(1, "#1e293b"),
        padding=pad_only(left=14, top=36, right=14, bottom=10),
        content=ft.Row(
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            controls=[
                ft.Column(
                    spacing=2,
                    controls=[
                        ft.Text("HamSat Native", size=17, weight=ft.FontWeight.BOLD, color="#38bdf8"),
                        station_sub,
                    ],
                ),
                ft.Row(
                    spacing=2,
                    controls=[
                        ft.TextButton("GPS", on_click=on_gps_click),
                        ft.TextButton("Logs", on_click=open_view_logs),
                        ft.TextButton("Set", on_click=open_settings),
                    ],
                ),
            ],
        ),
    )

    # Space weather & local sky bar
    wx_bar = ft.Container(
        bgcolor="#111a2e",
        border=border_all(1, "#1e293b"),
        border_radius=10,
        padding=pad_sym(horizontal=10, vertical=8),
        content=ft.Row(
            alignment=ft.MainAxisAlignment.SPACE_AROUND,
            controls=[wx_kp, wx_sfi, wx_sky, wx_temp],
        ),
    )

    # Selected sat card
    selected_card = ft.Container(
        bgcolor="#111a2e",
        border=border_all(1, "#1e293b"),
        border_radius=12,
        padding=14,
        content=ft.Column(
            spacing=10,
            controls=[
                ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    controls=[
                        ft.Column(spacing=2, controls=[sel_title, sel_mode]),
                        sel_status,
                    ],
                ),
                ft.Row(
                    controls=[
                        ft.Container(
                            expand=True,
                            bgcolor="#0b1220",
                            border_radius=8,
                            padding=8,
                            content=ft.Column(
                                spacing=2,
                                controls=[ft.Text("AZ / EL", size=10, color="#94a3b8"), val_az_el],
                            ),
                        ),
                        ft.Container(
                            expand=True,
                            bgcolor="#0b1220",
                            border_radius=8,
                            padding=8,
                            content=ft.Column(
                                spacing=2,
                                controls=[ft.Text("NEXT PASS", size=10, color="#94a3b8"), val_next],
                            ),
                        ),
                    ],
                ),
                ft.Row(
                    controls=[
                        ft.Container(
                            expand=True,
                            bgcolor="#0b1220",
                            border_radius=8,
                            padding=8,
                            content=ft.Column(
                                spacing=2,
                                controls=[ft.Text("DOWNLINK (RX)", size=10, color="#94a3b8"), val_rx],
                            ),
                        ),
                        ft.Container(
                            expand=True,
                            bgcolor="#0b1220",
                            border_radius=8,
                            padding=8,
                            content=ft.Column(
                                spacing=2,
                                controls=[ft.Text("UPLINK (TX)", size=10, color="#94a3b8"), val_tx],
                            ),
                        ),
                    ],
                ),
                val_sub,
                ft.Container(alignment=ft.Alignment.CENTER, content=radar_canvas),
                ft.Container(
                    alignment=ft.Alignment.CENTER,
                    content=ft.Button("Log QSO (ADIF)", on_click=open_log_qso),
                ),
            ],
        ),
    )

    body_col = ft.Container(
        padding=12,
        content=ft.Column(
            spacing=10,
            controls=[
                wx_bar,
                selected_card,
                ft.Text("SATELLITES (TAP TO SELECT)", size=11, weight=ft.FontWeight.BOLD, color="#94a3b8"),
                sat_list_col,
            ],
        ),
    )

    main_layout = ft.Column(spacing=0, controls=[header_bar, body_col])

    # Wrap in ft.SafeArea so Android status bar and camera cutout are always respected
    if hasattr(ft, "SafeArea"):
        page.add(ft.SafeArea(content=main_layout, top=True, bottom=True))
    else:
        page.add(main_layout)

    async def background_loop():
        await asyncio.to_thread(sync_data, False)
        state["last_tle_sync"] = time.time()
        state["last_wx_sync"] = time.time()
        refresh_ui()
        while True:
            await asyncio.sleep(1.0)
            now = time.time()
            if now - state["last_wx_sync"] > 900:
                await asyncio.to_thread(sync_data, False)
                state["last_wx_sync"] = now
            refresh_ui()

    page.run_task(background_loop)


if __name__ == "__main__":
    if hasattr(ft, "run"):
        ft.run(main)
    else:
        ft.app(target=main)
