import datetime
import json
import math
import os
import re
import ssl
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
import flet as ft
import flet.canvas as cv
from sgp4.api import Satrec, jday

try:
    import flet_geolocator as ftg
    HAS_GEOLOCATOR = True
except Exception:
    ftg = None
    HAS_GEOLOCATOR = False

APP_DIR = os.path.dirname(os.path.abspath(__file__))
STATION_FILE = os.path.join(APP_DIR, "hamsat_native_station.json")
TLE_CACHE_FILE = os.path.join(APP_DIR, "hamsat_native_tle.json")
ADIF_LOG_FILE = os.path.join(APP_DIR, "hamsat_native_log.adi")

DEFAULT_STATION = {
    "callsign": "WSNS675",
    "lat": 38.5767,
    "lon": -92.1735,
    "alt": 220.0,
    "min_el": 5.0,
}

SATELLITES = [
    {"name": "ISS (ZARYA)", "norad": 25544, "down_mhz": 145.800, "up_mhz": 145.990, "mode": "FM / APRS", "tone": "67.0 Hz"},
    {"name": "SO-50", "norad": 27607, "down_mhz": 436.795, "up_mhz": 145.850, "mode": "FM", "tone": "67.0 Hz"},
    {"name": "AO-91", "norad": 43017, "down_mhz": 145.960, "up_mhz": 435.250, "mode": "FM", "tone": "67.0 Hz"},
    {"name": "IO-117 (GREENCUBE)", "norad": 53106, "down_mhz": 435.310, "up_mhz": 435.310, "mode": "Digipeater", "tone": "None"},
    {"name": "MESAT1", "norad": 60209, "down_mhz": 435.800, "up_mhz": 145.910, "mode": "Linear", "tone": "None"},
    {"name": "SONATE-2", "norad": 59112, "down_mhz": 145.825, "up_mhz": 145.825, "mode": "APRS", "tone": "None"},
    {"name": "RS-44", "norad": 44909, "down_mhz": 435.640, "up_mhz": 145.965, "mode": "Linear", "tone": "None"},
    {"name": "JO-97", "norad": 43803, "down_mhz": 145.865, "up_mhz": 435.110, "mode": "Linear", "tone": "None"},
    {"name": "PO-101 (DIWATA-2)", "norad": 43678, "down_mhz": 145.900, "up_mhz": 437.500, "mode": "FM", "tone": "141.3 Hz"},
]

TLE_SOURCES = [
    "https://celestrak.org/NORAD/elements/gp.php?GROUP=amateur&FORMAT=tle",
    "https://celestrak.org/NORAD/elements/gp.php?GROUP=stations&FORMAT=tle",
]

C_LIGHT = 299792.458


def border_all(w, color):
    if hasattr(ft, "Border") and hasattr(ft.Border, "all"):
        return ft.Border.all(w, color)
    return ft.border.all(w, color)


def pad_sym(horizontal=0, vertical=0):
    if hasattr(ft, "Padding") and hasattr(ft.Padding, "symmetric"):
        return ft.Padding.symmetric(horizontal=horizontal, vertical=vertical)
    return ft.padding.symmetric(horizontal=horizontal, vertical=vertical)


def pad_only(left=0, top=0, right=0, bottom=0):
    if hasattr(ft, "Padding") and hasattr(ft.Padding, "only"):
        return ft.Padding.only(left=left, top=top, right=right, bottom=bottom)
    return ft.padding.only(left=left, top=top, right=right, bottom=bottom)


def load_json(path, fallback):
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return dict(fallback) if isinstance(fallback, dict) else fallback


def save_json(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass


def fetch_text(url, timeout=10):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 HamSatNative/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except Exception:
        ctx = ssl._create_unverified_context()
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.read().decode("utf-8", errors="ignore")


def latlon_to_grid(lat, lon):
    lon_adj = lon + 180.0
    lat_adj = lat + 90.0
    f1 = chr(ord("A") + int(lon_adj // 20))
    f2 = chr(ord("A") + int(lat_adj // 10))
    s1 = str(int((lon_adj % 20) // 2))
    s2 = str(int(lat_adj % 10))
    sub1 = chr(ord("a") + int(((lon_adj % 2) / 2.0) * 24))
    sub2 = chr(ord("a") + int((lat_adj % 1) * 24))
    return f"{f1}{f2}{s1}{s2}{sub1}{sub2}"


def parse_tle_text(raw):
    raw_lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    out = {}
    i = 0
    while i + 2 < len(raw_lines):
        if raw_lines[i + 1].startswith("1 ") and raw_lines[i + 2].startswith("2 "):
            name = raw_lines[i]
            l1 = raw_lines[i + 1]
            l2 = raw_lines[i + 2]
            try:
                norad = int(l1[2:7].strip())
                out[str(norad)] = {"name": name, "l1": l1, "l2": l2}
            except Exception:
                pass
            i += 3
        else:
            i += 1
    return out


def sat_az_el_range(satrec, dt_utc, lat_deg, lon_deg, alt_m):
    jd, fr = jday(
        dt_utc.year, dt_utc.month, dt_utc.day,
        dt_utc.hour, dt_utc.minute, dt_utc.second + dt_utc.microsecond * 1e-6
    )
    err, r_teme, v_teme = satrec.sgp4(jd, fr)
    if err != 0:
        return None

    t_ut1 = (jd - 2451545.0 + fr) / 36525.0
    gmst_sec = (
        67310.54841
        + (876600.0 * 3600.0 + 8640184.812866) * t_ut1
        + 0.093104 * (t_ut1 ** 2)
        - 6.2e-6 * (t_ut1 ** 3)
    )
    gmst = ((gmst_sec % 86400.0) / 86400.0) * 2.0 * math.pi
    cos_g = math.cos(gmst)
    sin_g = math.sin(gmst)

    x_ecef = cos_g * r_teme[0] + sin_g * r_teme[1]
    y_ecef = -sin_g * r_teme[0] + cos_g * r_teme[1]
    z_ecef = r_teme[2]

    omega_e = 7.2921150e-5
    vx_ecef = cos_g * v_teme[0] + sin_g * v_teme[1] + omega_e * y_ecef
    vy_ecef = -sin_g * v_teme[0] + cos_g * v_teme[1] - omega_e * x_ecef
    vz_ecef = v_teme[2]

    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)
    a = 6378.137
    f = 1.0 / 298.257223563
    e2 = f * (2.0 - f)
    sin_lat = math.sin(lat)
    cos_lat = math.cos(lat)
    sin_lon = math.sin(lon)
    cos_lon = math.cos(lon)
    n_val = a / math.sqrt(1.0 - e2 * sin_lat * sin_lat)
    h_km = alt_m / 1000.0

    ox = (n_val + h_km) * cos_lat * cos_lon
    oy = (n_val + h_km) * cos_lat * sin_lon
    oz = (n_val * (1.0 - e2) + h_km) * sin_lat

    dx = x_ecef - ox
    dy = y_ecef - oy
    dz = z_ecef - oz

    south = sin_lat * cos_lon * dx + sin_lat * sin_lon * dy - cos_lat * dz
    east = -sin_lon * dx + cos_lon * dy
    up = cos_lat * cos_lon * dx + cos_lat * sin_lon * dy + sin_lat * dz

    rng = math.sqrt(south * south + east * east + up * up)
    if rng <= 0.0:
        return None
    el = math.degrees(math.asin(max(-1.0, min(1.0, up / rng))))
    az = (math.degrees(math.atan2(east, -south)) + 360.0) % 360.0

    rr = (dx * vx_ecef + dy * vy_ecef + dz * vz_ecef) / rng
    return az, el, rng, rr


def predict_passes(satrec, start_utc, lat, lon, alt, min_el=5.0, hours=12):
    passes = []
    step = datetime.timedelta(seconds=20)
    end_utc = start_utc + datetime.timedelta(hours=hours)
    t = start_utc
    in_pass = False
    cur = None

    while t <= end_utc:
        res = sat_az_el_range(satrec, t, lat, lon, alt)
        if res is not None:
            az, el, rng, rr = res
            if el > 0.0:
                if not in_pass:
                    in_pass = True
                    cur = {
                        "aos": t,
                        "los": t,
                        "max_el": el,
                        "aos_az": az,
                        "los_az": az,
                        "track": [(az, el)],
                    }
                else:
                    cur["los"] = t
                    cur["los_az"] = az
                    if el > cur["max_el"]:
                        cur["max_el"] = el
                    if len(cur["track"]) < 120:
                        cur["track"].append((az, el))
            else:
                if in_pass:
                    if cur["max_el"] >= min_el:
                        passes.append(cur)
                    in_pass = False
                    cur = None
        t += step

    if in_pass and cur and cur["max_el"] >= min_el:
        passes.append(cur)
    return passes


def fmt_local_time(dt_utc):
    local_dt = dt_utc.replace(tzinfo=datetime.timezone.utc).astimezone()
    hr = local_dt.hour % 12
    if hr == 0:
        hr = 12
    ampm = "AM" if local_dt.hour < 12 else "PM"
    tz_raw = local_dt.tzname() or ""
    if "Central Standard" in tz_raw:
        tz = "CST"
    elif "Central Daylight" in tz_raw:
        tz = "CDT"
    else:
        tz = tz_raw[:4]
    return f"{hr}:{local_dt.minute:02d} {ampm} {tz}".strip()


def main(page: ft.Page):
    page.title = "HamSat Native"
    page.bgcolor = "#0b1220"
    page.theme_mode = ft.ThemeMode.DARK
    page.padding = 0

    station = load_json(STATION_FILE, DEFAULT_STATION)
    tle_db = load_json(TLE_CACHE_FILE, {})
    satrecs = {}
    selected_idx = [0]
    pass_cache = {}
    weather_state = {"kp": "--", "sfi": "--", "cloud": "--", "temp": "--"}
    status_msg = ["Ready"]

    geolocator = None
    if HAS_GEOLOCATOR:
        try:
            geolocator = ftg.Geolocator()
            page.overlay.append(geolocator)
        except Exception:
            geolocator = None

    def rebuild_satrecs():
        satrecs.clear()
        for sat in SATELLITES:
            rec = tle_db.get(str(sat["norad"]))
            if rec and "l1" in rec and "l2" in rec:
                try:
                    satrecs[sat["norad"]] = Satrec.twoline2rv(rec["l1"], rec["l2"])
                except Exception:
                    pass

    rebuild_satrecs()

    title_txt = ft.Text("HamSat Native", size=20, weight=ft.FontWeight.BOLD, color="#38bdf8")
    qth_txt = ft.Text(
        f"{station['callsign']} | {latlon_to_grid(station['lat'], station['lon'])}",
        size=12,
        color="#94a3b8",
    )
    status_txt = ft.Text("Syncing TLEs...", size=11, color="#cbd5e1")

    kp_txt = ft.Text("Kp: --", size=12, weight=ft.FontWeight.BOLD, color="#facc15")
    sfi_txt = ft.Text("SFI: --", size=12, weight=ft.FontWeight.BOLD, color="#38bdf8")
    sky_txt = ft.Text("Sky: --", size=12, color="#e2e8f0")
    tmp_txt = ft.Text("Temp: --", size=12, color="#e2e8f0")

    sat_dropdown = ft.Dropdown(
        label="Satellite",
        value="0",
        options=[ft.dropdown.Option(key=str(i), text=f"{s['name']} ({s['mode']})") for i, s in enumerate(SATELLITES)],
        border_color="#334155",
        focused_border_color="#38bdf8",
        text_size=14,
        expand=True,
    )

    radar_canvas = cv.Canvas(width=280, height=280)

    az_val = ft.Text("--.- deg", size=15, weight=ft.FontWeight.BOLD, color="#f8fafc")
    el_val = ft.Text("--.- deg", size=15, weight=ft.FontWeight.BOLD, color="#38bdf8")
    rng_val = ft.Text("---- km", size=15, weight=ft.FontWeight.BOLD, color="#f8fafc")
    rx_val = ft.Text("---.--- MHz", size=15, weight=ft.FontWeight.BOLD, color="#4ade80")
    tx_val = ft.Text("---.--- MHz", size=15, weight=ft.FontWeight.BOLD, color="#fb923c")
    tone_val = ft.Text("Tone: --", size=12, color="#94a3b8")

    pass_list_col = ft.Column(spacing=6, scroll=ft.ScrollMode.AUTO, height=190)

    def show_snack(msg):
        try:
            page.snack_bar = ft.SnackBar(ft.Text(msg))
            page.snack_bar.open = True
            page.update()
        except Exception:
            pass

    def draw_radar(track, cur_pos):
        shapes = []
        cx, cy, r_max = 140.0, 140.0, 122.0
        bg_paint = ft.Paint(color="#0f172a", style=ft.PaintingStyle.FILL)
        ring_paint = ft.Paint(color="#1e293b", stroke_width=1.2, style=ft.PaintingStyle.STROKE)
        axis_paint = ft.Paint(color="#334155", stroke_width=1.0, style=ft.PaintingStyle.STROKE)

        shapes.append(cv.Circle(cx, cy, r_max, paint=bg_paint))
        for el_ring in (0, 30, 60):
            rr = r_max * (90.0 - el_ring) / 90.0
            shapes.append(cv.Circle(cx, cy, rr, paint=ring_paint))

        shapes.append(cv.Line(cx - r_max, cy, cx + r_max, cy, paint=axis_paint))
        shapes.append(cv.Line(cx, cy - r_max, cx, cy + r_max, paint=axis_paint))

        lbl_style = ft.TextStyle(size=11, color="#64748b", weight=ft.FontWeight.BOLD)
        shapes.append(cv.Text(cx - 5, cy - r_max + 2, "N", style=lbl_style))
        shapes.append(cv.Text(cx - 4, cy + r_max - 16, "S", style=lbl_style))
        shapes.append(cv.Text(cx + r_max - 14, cy - 7, "E", style=lbl_style))
        shapes.append(cv.Text(cx - r_max + 4, cy - 7, "W", style=lbl_style))

        if track and len(track) > 1:
            path_paint = ft.Paint(color="#38bdf8", stroke_width=2.2, style=ft.PaintingStyle.STROKE)
            pts = []
            for az, el in track:
                rr = r_max * max(0.0, 90.0 - el) / 90.0
                ang = math.radians(az)
                pts.append((cx + rr * math.sin(ang), cy - rr * math.cos(ang)))
            for j in range(len(pts) - 1):
                shapes.append(cv.Line(pts[j][0], pts[j][1], pts[j + 1][0], pts[j + 1][1], paint=path_paint))

        if cur_pos is not None:
            az, el = cur_pos
            if el >= 0.0:
                rr = r_max * max(0.0, 90.0 - el) / 90.0
                ang = math.radians(az)
                sx = cx + rr * math.sin(ang)
                sy = cy - rr * math.cos(ang)
                shapes.append(cv.Circle(sx, sy, 7, paint=ft.Paint(color="#4ade80", style=ft.PaintingStyle.FILL)))
                shapes.append(cv.Circle(sx, sy, 11, paint=ft.Paint(color="#4ade80", stroke_width=1.5, style=ft.PaintingStyle.STROKE)))

        radar_canvas.shapes = shapes

    def update_weather():
        kp_val = None
        sfi_val = None

        try:
            raw_kp = fetch_text("https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json", timeout=8)
            data_kp = json.loads(raw_kp)
            if isinstance(data_kp, list) and len(data_kp) > 1:
                last = data_kp[-1]
                if isinstance(last, dict):
                    for k in ("Kp", "kp", "kp_index"):
                        if k in last and last[k] is not None:
                            kp_val = f"{float(last[k]):.1f}"
                            break
                elif isinstance(last, list) and len(last) >= 2:
                    kp_val = f"{float(last[1]):.1f}"
        except Exception:
            pass

        for sfi_url in (
            "https://services.swpc.noaa.gov/products/summary/10cm-flux.json",
            "https://services.swpc.noaa.gov/json/f107_cm_flux.json",
        ):
            if sfi_val is not None:
                break
            try:
                raw_sfi = fetch_text(sfi_url, timeout=8)
                data_sfi = json.loads(raw_sfi)
                item = data_sfi[-1] if isinstance(data_sfi, list) and data_sfi else data_sfi
                if isinstance(item, dict):
                    for k, v in item.items():
                        if k.lower() in ("flux", "f107", "sfi", "solar_flux") and v is not None:
                            sfi_val = str(int(round(float(v))))
                            break
            except Exception:
                pass

        if kp_val is None or sfi_val is None:
            for ham_url in ("https://www.hamqsl.com/solarxml.php", "http://www.hamqsl.com/solarxml.php"):
                try:
                    xml_txt = fetch_text(ham_url, timeout=8)
                    root = ET.fromstring(xml_txt)
                    if kp_val is None:
                        el_k = root.find(".//kindex")
                        if el_k is not None and el_k.text:
                            kp_val = f"{float(el_k.text.strip()):.1f}"
                    if sfi_val is None:
                        el_s = root.find(".//solarflux")
                        if el_s is not None and el_s.text:
                            sfi_val = str(int(round(float(el_s.text.strip()))))
                    if kp_val is not None and sfi_val is not None:
                        break
                except Exception:
                    pass

        if kp_val is not None:
            weather_state["kp"] = kp_val
        if sfi_val is not None:
            weather_state["sfi"] = sfi_val

        try:
            om_url = (
                f"https://api.open-meteo.com/v1/forecast?latitude={station['lat']}"
                f"&longitude={station['lon']}&current=temperature_2m,cloud_cover&temperature_unit=fahrenheit"
            )
            om_data = json.loads(fetch_text(om_url, timeout=8))
            cur = om_data.get("current", {})
            if "cloud_cover" in cur:
                weather_state["cloud"] = f"{int(cur['cloud_cover'])}%"
            if "temperature_2m" in cur:
                weather_state["temp"] = f"{int(round(cur['temperature_2m']))}F"
        except Exception:
            pass

    def sync_tles(force=False):
        status_msg[0] = "Updating TLEs..."
        merged = {}
        for src in TLE_SOURCES:
            try:
                txt = fetch_text(src, timeout=10)
                merged.update(parse_tle_text(txt))
            except Exception:
                pass
        if merged:
            tle_db.update(merged)
            save_json(TLE_CACHE_FILE, tle_db)
            rebuild_satrecs()
            pass_cache.clear()
            status_msg[0] = f"TLEs OK ({len(satrecs)}/{len(SATELLITES)})"
        else:
            status_msg[0] = f"Cached TLEs ({len(satrecs)}/{len(SATELLITES)})"
        update_weather()

    def refresh_passes_for_selected():
        sat = SATELLITES[selected_idx[0]]
        norad = sat["norad"]
        srec = satrecs.get(norad)
        now_utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        if srec is None:
            pass_cache[norad] = {}
            return
        cached = pass_cache.get(norad)
        if cached and (now_utc - cached["ts"]).total_seconds() < 300:
            return
        plist = predict_passes(srec, now_utc, station["lat"], station["lon"], station["alt"], station["min_el"], hours=12)
        pass_cache[norad] = {"ts": now_utc, "passes": plist}

    def on_sat_change(e):
        try:
            selected_idx[0] = int(sat_dropdown.value)
        except Exception:
            selected_idx[0] = 0
        refresh_passes_for_selected()

    sat_dropdown.on_change = on_sat_change

    async def on_gps_click(e):
        status_txt.value = "Acquiring GPS..."
        page.update()
        if geolocator is not None:
            try:
                await geolocator.request_permission()
                pos = await geolocator.get_current_position()
                if pos is not None:
                    station["lat"] = round(float(pos.latitude), 5)
                    station["lon"] = round(float(pos.longitude), 5)
                    if getattr(pos, "altitude", None):
                        station["alt"] = round(float(pos.altitude), 1)
                    save_json(STATION_FILE, station)
                    pass_cache.clear()
                    grid = latlon_to_grid(station["lat"], station["lon"])
                    qth_txt.value = f"{station['callsign']} | {grid}"
                    status_txt.value = f"GPS Locked: {grid}"
                    threading.Thread(target=update_weather, daemon=True).start()
                    show_snack(f"QTH updated to {grid}")
                    return
            except Exception:
                pass

        try:
            ip_data = json.loads(fetch_text("http://ip-api.com/json/", timeout=6))
            if ip_data.get("status") == "success":
                station["lat"] = round(float(ip_data["lat"]), 5)
                station["lon"] = round(float(ip_data["lon"]), 5)
                save_json(STATION_FILE, station)
                pass_cache.clear()
                grid = latlon_to_grid(station["lat"], station["lon"])
                qth_txt.value = f"{station['callsign']} | {grid}"
                status_txt.value = f"IP QTH: {grid}"
                threading.Thread(target=update_weather, daemon=True).start()
                show_snack(f"QTH updated via IP to {grid}")
                return
        except Exception:
            pass
        status_txt.value = "GPS unavailable"
        show_snack("Could not get GPS position")

    def open_log_qso(e):
        sat = SATELLITES[selected_idx[0]]
        their_call = ft.TextField(label="Their Callsign", autofocus=True, text_size=14)
        their_grid = ft.TextField(label="Their Grid (optional)", text_size=14)
        rst_sent = ft.TextField(label="RST Sent", value="59", width=110, text_size=14)
        rst_rcvd = ft.TextField(label="RST Rcvd", value="59", width=110, text_size=14)

        def save_qso(ev):
            call = (their_call.value or "").strip().upper()
            if not call:
                return
            now_utc = datetime.datetime.now(datetime.timezone.utc)
            my_grid = latlon_to_grid(station["lat"], station["lon"])
            sat_clean = re.sub(r"\s*\(.*?\)", "", sat["name"]).strip()
            freq_str = f"{sat['down_mhz']:.3f}"
            st_call = station['callsign']
            rec = (
                f"<CALL:{len(call)}>{call}"
                f"<QSO_DATE:8>{now_utc.strftime('%Y%m%d')}"
                f"<TIME_ON:6>{now_utc.strftime('%H%M%S')}"
                f"<SAT_NAME:{len(sat_clean)}>{sat_clean}"
                "<PROP_MODE:3>SAT"
                f"<FREQ:{len(freq_str)}>{freq_str}"
                f"<RST_SENT:{len(rst_sent.value)}>{rst_sent.value}"
                f"<RST_RCVD:{len(rst_rcvd.value)}>{rst_rcvd.value}"
                f"<STATION_CALLSIGN:{len(st_call)}>{st_call}"
                f"<MY_GRIDSQUARE:{len(my_grid)}>{my_grid}"
            )
            g = (their_grid.value or "").strip().upper()
            if g:
                rec += f"<GRIDSQUARE:{len(g)}>{g}"
            rec += "<EOR>" + chr(10)
            with open(ADIF_LOG_FILE, "a", encoding="utf-8") as f:
                f.write(rec)
            close_dlg(dlg)
            show_snack(f"Logged {call} on {sat_clean}")

        dlg = ft.AlertDialog(
            title=ft.Text(f"Log QSO ({sat['name']})"),
            content=ft.Column([their_call, their_grid, ft.Row([rst_sent, rst_rcvd])], tight=True, spacing=10),
            actions=[
                ft.TextButton("Cancel", on_click=lambda ev: close_dlg(dlg)),
                ft.Button("Save QSO", on_click=save_qso),
            ],
        )
        open_dlg(dlg)

    def open_logs_viewer(e):
        content_txt = "No QSOs logged yet."
        if os.path.exists(ADIF_LOG_FILE):
            try:
                with open(ADIF_LOG_FILE, "r", encoding="utf-8") as f:
                    raw = f.read().strip()
                if raw:
                    content_txt = raw
            except Exception:
                pass
        dlg = ft.AlertDialog(
            title=ft.Text("ADIF Log (hamsat_native_log.adi)"),
            content=ft.Container(
                content=ft.Column([ft.Text(content_txt, size=12, selectable=True)], scroll=ft.ScrollMode.AUTO),
                height=260,
                width=320,
            ),
            actions=[ft.TextButton("Close", on_click=lambda ev: close_dlg(dlg))],
        )
        open_dlg(dlg)

    def open_settings(e):
        call_f = ft.TextField(label="Callsign", value=station["callsign"], text_size=14)
        lat_f = ft.TextField(label="Latitude", value=str(station["lat"]), text_size=14)
        lon_f = ft.TextField(label="Longitude", value=str(station["lon"]), text_size=14)
        el_f = ft.TextField(label="Min Pass Elevation (deg)", value=str(station["min_el"]), text_size=14)

        def save_set(ev):
            try:
                station["callsign"] = (call_f.value or "N0CALL").strip().upper()
                station["lat"] = float(lat_f.value)
                station["lon"] = float(lon_f.value)
                station["min_el"] = float(el_f.value)
                save_json(STATION_FILE, station)
                pass_cache.clear()
                qth_txt.value = f"{station['callsign']} | {latlon_to_grid(station['lat'], station['lon'])}"
                threading.Thread(target=update_weather, daemon=True).start()
                close_dlg(dlg)
                show_snack("Station settings saved")
            except Exception:
                show_snack("Invalid number in settings")

        def force_sync(ev):
            close_dlg(dlg)
            threading.Thread(target=sync_tles, args=(True,), daemon=True).start()
            show_snack("Syncing TLEs & Weather...")

        dlg = ft.AlertDialog(
            title=ft.Text("Station Settings"),
            content=ft.Column([call_f, lat_f, lon_f, el_f], tight=True, spacing=10),
            actions=[
                ft.TextButton("Sync TLE", on_click=force_sync),
                ft.TextButton("Cancel", on_click=lambda ev: close_dlg(dlg)),
                ft.Button("Save", on_click=save_set),
            ],
        )
        open_dlg(dlg)

    def open_dlg(dlg):
        if hasattr(page, "show_dialog"):
            page.show_dialog(dlg)
        else:
            page.dialog = dlg
            dlg.open = True
            page.update()

    def close_dlg(dlg):
        if hasattr(page, "pop_dialog"):
            page.pop_dialog()
        else:
            dlg.open = False
            page.update()

    header_bar = ft.Container(
        padding=pad_only(left=14, top=14, right=14, bottom=10),
        bgcolor="#0f172a",
        border=border_all(1, "#1e293b"),
        content=ft.Row(
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Column([title_txt, qth_txt, status_txt], spacing=2),
                ft.Row(
                    spacing=4,
                    controls=[
                        ft.TextButton("GPS", on_click=on_gps_click),
                        ft.TextButton("Logs", on_click=open_logs_viewer),
                        ft.TextButton("Set", on_click=open_settings),
                    ],
                ),
            ],
        ),
    )

    wx_bar = ft.Container(
        padding=pad_sym(horizontal=12, vertical=8),
        bgcolor="#111827",
        border_radius=10,
        border=border_all(1, "#1e293b"),
        content=ft.Row(
            alignment=ft.MainAxisAlignment.SPACE_AROUND,
            controls=[kp_txt, sfi_txt, sky_txt, tmp_txt],
        ),
    )

    telemetry_card = ft.Container(
        padding=pad_sym(horizontal=12, vertical=10),
        bgcolor="#0f172a",
        border_radius=12,
        border=border_all(1, "#1e293b"),
        content=ft.Column(
            spacing=8,
            controls=[
                ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_AROUND,
                    controls=[
                        ft.Column([ft.Text("AZIMUTH", size=10, color="#64748b"), az_val], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=2),
                        ft.Column([ft.Text("ELEVATION", size=10, color="#64748b"), el_val], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=2),
                        ft.Column([ft.Text("RANGE", size=10, color="#64748b"), rng_val], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=2),
                    ],
                ),
                ft.Divider(height=1, color="#1e293b"),
                ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_AROUND,
                    controls=[
                        ft.Column([ft.Text("DOPPLER RX", size=10, color="#64748b"), rx_val], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=2),
                        ft.Column([ft.Text("DOPPLER TX", size=10, color="#64748b"), tx_val], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=2),
                    ],
                ),
                ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    controls=[
                        tone_val,
                        ft.Button("Log QSO", on_click=open_log_qso),
                    ],
                ),
            ],
        ),
    )

    passes_card = ft.Container(
        padding=pad_sym(horizontal=12, vertical=10),
        bgcolor="#0f172a",
        border_radius=12,
        border=border_all(1, "#1e293b"),
        content=ft.Column(
            spacing=6,
            controls=[
                ft.Text("Upcoming Passes (Next 12h)", size=13, weight=ft.FontWeight.BOLD, color="#38bdf8"),
                pass_list_col,
            ],
        ),
    )

    body_col = ft.Column(
        expand=True,
        scroll=ft.ScrollMode.AUTO,
        spacing=10,
        controls=[
            header_bar,
            ft.Container(
                padding=pad_sym(horizontal=12, vertical=4),
                content=ft.Column(
                    spacing=10,
                    controls=[
                        wx_bar,
                        sat_dropdown,
                        ft.Row([radar_canvas], alignment=ft.MainAxisAlignment.CENTER),
                        telemetry_card,
                        passes_card,
                    ],
                ),
            ),
        ],
    )

    page.add(ft.SafeArea(content=body_col, top=True, bottom=True, left=True, right=True, expand=True))

    running = [True]

    def ticker():
        last_pass_check = 0.0
        while running[0]:
            try:
                now_utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
                sat = SATELLITES[selected_idx[0]]
                srec = satrecs.get(sat["norad"])

                status_txt.value = status_msg[0]
                kp_txt.value = f"Kp: {weather_state['kp']}"
                sfi_txt.value = f"SFI: {weather_state['sfi']}"
                sky_txt.value = f"Sky: {weather_state['cloud']}"
                tmp_txt.value = f"Temp: {weather_state['temp']}"
                tone_val.value = f"Mode: {sat['mode']} | Tone: {sat['tone']}"

                if time.time() - last_pass_check > 15.0:
                    refresh_passes_for_selected()
                    last_pass_check = time.time()

                plist = (pass_cache.get(sat["norad"]) or {}).get("passes", [])
                active_track = plist[0]["track"] if plist else []
                cur_pos = None

                if srec is not None:
                    res = sat_az_el_range(srec, now_utc, station["lat"], station["lon"], station["alt"])
                    if res is not None:
                        az, el, rng, rr = res
                        cur_pos = (az, el)
                        az_val.value = f"{az:.1f} deg"
                        el_val.value = f"{el:.1f} deg"
                        el_val.color = "#4ade80" if el >= 0 else "#94a3b8"
                        rng_val.value = f"{int(round(rng))} km"

                        doppler_factor = -rr / C_LIGHT
                        rx_mhz = sat["down_mhz"] * (1.0 + doppler_factor)
                        tx_mhz = sat["up_mhz"] * (1.0 - doppler_factor)
                        rx_val.value = f"{rx_mhz:.4f} MHz"
                        tx_val.value = f"{tx_mhz:.4f} MHz"

                draw_radar(active_track, cur_pos)

                rows = []
                if not plist:
                    rows.append(ft.Text("No passes above min elevation in next 12h.", size=12, color="#64748b"))
                else:
                    for p in plist[:8]:
                        is_now = p["aos"] <= now_utc <= p["los"]
                        aos_str = fmt_local_time(p["aos"])
                        los_str = fmt_local_time(p["los"])
                        badge_col = "#4ade80" if is_now else ("#38bdf8" if p["max_el"] >= 30 else "#cbd5e1")
                        prefix = "ACTIVE: " if is_now else ""
                        rows.append(
                            ft.Container(
                                padding=pad_sym(horizontal=10, vertical=6),
                                bgcolor="#1e293b" if is_now else "#111827",
                                border_radius=8,
                                border=border_all(1, "#4ade80" if is_now else "#1e293b"),
                                content=ft.Row(
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    controls=[
                                        ft.Column(
                                            spacing=1,
                                            controls=[
                                                ft.Text(
                                                    f"{prefix}{aos_str} -> {los_str}",
                                                    size=12,
                                                    weight=ft.FontWeight.BOLD,
                                                    color=badge_col,
                                                ),
                                                ft.Text(
                                                    f"AOS {int(round(p['aos_az']))} deg  |  LOS {int(round(p['los_az']))} deg",
                                                    size=11,
                                                    color="#94a3b8",
                                                ),
                                            ],
                                        ),
                                        ft.Text(
                                            f"Max {p['max_el']:.0f} deg",
                                            size=13,
                                            weight=ft.FontWeight.BOLD,
                                            color=badge_col,
                                        ),
                                    ],
                                ),
                            )
                        )
                pass_list_col.controls = rows
                page.update()
            except Exception:
                pass
            time.sleep(1.0)

    threading.Thread(target=sync_tles, daemon=True).start()
    threading.Thread(target=ticker, daemon=True).start()


if __name__ == "__main__":
    if hasattr(ft, "run"):
        ft.run(main)
    else:
        ft.app(target=main)
