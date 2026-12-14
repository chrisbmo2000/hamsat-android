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
from sgp4.api import Satrec, jday

try:
    import flet.canvas as cv
except Exception:
    cv = getattr(ft, "canvas", None)

try:
    import flet_geolocator as ftg
except Exception:
    ftg = None

STATION_FILE = "hamsat_station.json"
TLE_CACHE_FILE = "hamsat_tle_cache.json"
ADIF_LOG_FILE = "hamsat_native_log.adi"

DEFAULT_SATS = [
    {"name": "ISS (ZARYA)", "norad": 25544, "down": 145.800, "up": 145.990, "mode": "FM"},
    {"name": "SO-50", "norad": 27607, "down": 436.795, "up": 145.850, "mode": "FM"},
    {"name": "AO-91", "norad": 43017, "down": 145.960, "up": 435.250, "mode": "FM"},
    {"name": "PO-101", "norad": 43678, "down": 145.900, "up": 437.500, "mode": "FM"},
    {"name": "TEVEL-2", "norad": 50989, "down": 436.400, "up": 145.970, "mode": "FM"},
    {"name": "RS-44", "norad": 44909, "down": 435.640, "up": 145.965, "mode": "LIN"},
    {"name": "CAS-4A", "norad": 42761, "down": 145.870, "up": 435.220, "mode": "LIN"},
    {"name": "CAS-4B", "norad": 42759, "down": 145.925, "up": 435.280, "mode": "LIN"},
    {"name": "JO-97", "norad": 43803, "down": 145.865, "up": 435.110, "mode": "LIN"},
    {"name": "FO-29", "norad": 24278, "down": 435.850, "up": 145.950, "mode": "LIN"},
]


def latlon_to_grid(lat, lon):
    lon = max(-180.0, min(180.0, float(lon))) + 180.0
    lat = max(-90.0, min(90.0, float(lat))) + 90.0
    f1 = chr(ord("A") + int(lon // 20))
    f2 = chr(ord("A") + int(lat // 10))
    s1 = str(int((lon % 20) // 2))
    s2 = str(int((lat % 10) // 1))
    sub1 = chr(ord("a") + int(((lon % 2) * 60) // 5))
    sub2 = chr(ord("a") + int(((lat % 10) * 60) // 2.5))
    return f"{f1}{f2}{s1}{s2}{sub1}{sub2}"


def load_station(storage_dir="."):
    cfg = {
        "callsign": "WSNS675",
        "lat": 38.5767,
        "lon": -92.1735,
        "min_el": 10.0,
        "sats": DEFAULT_SATS,
    }
    path = os.path.join(storage_dir, STATION_FILE)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                cfg.update(data)
        except Exception:
            pass
    return cfg


def save_station(cfg, storage_dir="."):
    path = os.path.join(storage_dir, STATION_FILE)
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


def fetch_url(url, timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": "HamSatTracker/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except Exception:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.read().decode("utf-8", errors="ignore")


def ecef_from_latlon(lat_deg, lon_deg, alt_km=0.25):
    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)
    a = 6378.137
    f = 1.0 / 298.257223563
    e2 = f * (2.0 - f)
    n = a / math.sqrt(1.0 - e2 * math.sin(lat) ** 2)
    x = (n + alt_km) * math.cos(lat) * math.cos(lon)
    y = (n + alt_km) * math.cos(lat) * math.sin(lon)
    z = (n * (1.0 - e2) + alt_km) * math.sin(lat)
    return x, y, z


def teme_to_ecef(r_teme, dt_utc):
    jd, fr = jday(dt_utc.year, dt_utc.month, dt_utc.day, dt_utc.hour, dt_utc.minute, dt_utc.second + dt_utc.microsecond * 1e-6)
    tut1 = (jd + fr - 2451545.0) / 36525.0
    gmst = (
        67310.54841
        + (876600.0 * 3600.0 + 8640184.812866) * tut1
        + 0.093104 * tut1**2
        - 6.2e-6 * tut1**3
    )
    theta = math.radians((gmst % 86400.0) / 240.0)
    c, s = math.cos(theta), math.sin(theta)
    x = c * r_teme[0] + s * r_teme[1]
    y = -s * r_teme[0] + c * r_teme[1]
    z = r_teme[2]
    return x, y, z


def sat_look_angles(satrec, dt_utc, obs_lat, obs_lon):
    jd, fr = jday(dt_utc.year, dt_utc.month, dt_utc.day, dt_utc.hour, dt_utc.minute, dt_utc.second + dt_utc.microsecond * 1e-6)
    err, r_teme, _ = satrec.sgp4(jd, fr)
    if err != 0:
        return None
    sx, sy, sz = teme_to_ecef(r_teme, dt_utc)
    ox, oy, oz = ecef_from_latlon(obs_lat, obs_lon)
    dx, dy, dz = sx - ox, sy - oy, sz - oz
    lat = math.radians(obs_lat)
    lon = math.radians(obs_lon)
    south = math.sin(lat) * math.cos(lon) * dx + math.sin(lat) * math.sin(lon) * dy - math.cos(lat) * dz
    east = -math.sin(lon) * dx + math.cos(lon) * dy
    up = math.cos(lat) * math.cos(lon) * dx + math.cos(lat) * math.sin(lon) * dy + math.sin(lat) * dz
    rng = math.sqrt(south**2 + east**2 + up**2)
    el = math.degrees(math.asin(max(-1.0, min(1.0, up / rng))))
    az = (math.degrees(math.atan2(east, -south)) + 360.0) % 360.0
    return az, el, rng


def compute_doppler(satrec, dt_utc, obs_lat, obs_lon, down_mhz, up_mhz):
    p1 = sat_look_angles(satrec, dt_utc, obs_lat, obs_lon)
    p2 = sat_look_angles(satrec, dt_utc + timedelta(seconds=1), obs_lat, obs_lon)
    if not p1 or not p2:
        return down_mhz, up_mhz, 0.0, 0.0, 0.0
    az, el, r1 = p1
    _, _, r2 = p2
    rr = r2 - r1
    c = 299792.458
    rx = down_mhz * (1.0 - rr / c)
    tx = up_mhz * (1.0 + rr / c)
    return rx, tx, az, el, r1


def predict_passes(satrec, obs_lat, obs_lon, min_el=10.0, hours=12):
    now = datetime.now(timezone.utc)
    step = timedelta(seconds=30)
    end = now + timedelta(hours=hours)
    passes = []
    in_pass = False
    aos = None
    aos_az = 0.0
    max_el = 0.0
    pts = []
    t = now
    while t <= end:
        look = sat_look_angles(satrec, t, obs_lat, obs_lon)
        if look:
            az, el, _ = look
            if el >= 0.0:
                if not in_pass:
                    in_pass = True
                    aos = t
                    aos_az = az
                    max_el = el
                    pts = [(az, el)]
                else:
                    if el > max_el:
                        max_el = el
                    pts.append((az, el))
            elif in_pass:
                if max_el >= min_el:
                    passes.append({
                        "aos": aos,
                        "los": t,
                        "aos_az": aos_az,
                        "los_az": az,
                        "max_el": max_el,
                        "pts": pts,
                    })
                in_pass = False
        t += step
    return passes


def border_all(width, color):
    if hasattr(ft, "Border"):
        return ft.Border.all(width, color)
    return ft.border.all(width, color)


def pad_sym(vertical=0, horizontal=0):
    if hasattr(ft, "Padding"):
        return ft.Padding.symmetric(vertical=vertical, horizontal=horizontal)
    return ft.padding.symmetric(vertical=vertical, horizontal=horizontal)


def main(page: ft.Page):
    page.title = "HamSat Native"
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = "#0b1220"
    page.padding = 0

    storage_dir = os.environ.get("FLET_APP_STORAGE_DATA") or "."
    try:
        os.makedirs(storage_dir, exist_ok=True)
    except Exception:
        storage_dir = "."

    tle_path = os.path.join(storage_dir, TLE_CACHE_FILE)
    adif_path = os.path.join(storage_dir, ADIF_LOG_FILE)

    cfg = load_station(storage_dir)
    satrecs = {}
    selected_norad = cfg["sats"][0]["norad"]
    weather = {"kp": "--", "sfi": "--", "sky": "--", "temp": "--"}
    status_msg = "Ready"

    def show_dlg(dlg):
        if hasattr(page, "show_dialog"):
            page.show_dialog(dlg)
        else:
            page.dialog = dlg
            dlg.open = True
            page.update()

    def close_dlg():
        if hasattr(page, "pop_dialog"):
            page.pop_dialog()
        elif getattr(page, "dialog", None):
            page.dialog.open = False
            page.update()

    geolocator = None
    if ftg and hasattr(ftg, "Geolocator"):
        try:
            geolocator = ftg.Geolocator()
            page.overlay.append(geolocator)
        except Exception:
            geolocator = None

    grid_text = ft.Text(
        f"{cfg['callsign']} | {latlon_to_grid(cfg['lat'], cfg['lon'])}",
        size=13,
        color="#38bdf8",
        weight=ft.FontWeight.BOLD,
    )
    wx_text = ft.Text("Kp: -- | SFI: -- | Sky: -- | Temp: --", size=12, color="#94a3b8")
    status_text = ft.Text("Syncing TLE & weather...", size=11, color="#64748b")

    sat_title = ft.Text("ISS (ZARYA)", size=18, weight=ft.FontWeight.BOLD, color="#f8fafc")
    rx_text = ft.Text("RX: ---.--- MHz", size=16, weight=ft.FontWeight.BOLD, color="#22c55e")
    tx_text = ft.Text("TX: ---.--- MHz", size=16, weight=ft.FontWeight.BOLD, color="#f59e0b")
    pos_text = ft.Text("AZ: --- deg | EL: --- deg | RNG: ---- km", size=13, color="#cbd5e1")

    radar_canvas = cv.Canvas(width=260, height=260) if cv else None
    radar_stack = ft.Stack(width=260, height=260)
    pass_list = ft.Column(spacing=6)
    sat_dropdown = ft.Dropdown(
        label="Satellite",
        value=str(selected_norad),
        options=[ft.dropdown.Option(str(s["norad"]), s["name"]) for s in cfg["sats"]],
        width=200,
        dense=True,
    )

    def on_sat_change(e):
        nonlocal selected_norad
        selected_norad = int(sat_dropdown.value)
        refresh_ui()

    sat_dropdown.on_change = on_sat_change

    def update_tles():
        nonlocal status_msg
        if os.path.exists(tle_path):
            try:
                with open(tle_path, "r", encoding="utf-8") as f:
                    cache = json.load(f)
                for k, v in cache.items():
                    satrecs[int(k)] = Satrec.twoline2rv(v[0], v[1])
            except Exception:
                pass
        try:
            raw = fetch_url("https://celestrak.org/NORAD/elements/gp.php?GROUP=amateur&FORMAT=tle", timeout=12)
            lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
            cache = {}
            for i in range(len(lines) - 2):
                if lines[i + 1].startswith("1 ") and lines[i + 2].startswith("2 "):
                    norad = int(lines[i + 1][2:7].strip())
                    cache[str(norad)] = [lines[i + 1], lines[i + 2]]
                    satrecs[norad] = Satrec.twoline2rv(lines[i + 1], lines[i + 2])
            if cache:
                with open(tle_path, "w", encoding="utf-8") as f:
                    json.dump(cache, f)
                status_msg = f"TLE synced ({len(cache)} sats)"
        except Exception:
            status_msg = "TLE offline (using cache)"

    def update_weather():
        try:
            kp_raw = fetch_url("https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json", timeout=8)
            kp_data = json.loads(kp_raw)
            if isinstance(kp_data, list) and len(kp_data) > 1:
                last = kp_data[-1]
                if isinstance(last, dict):
                    weather["kp"] = f"{float(last.get('Kp', last.get('kp', 0))):.1f}"
                elif isinstance(last, list) and len(last) > 1:
                    weather["kp"] = f"{float(last[1]):.1f}"
        except Exception:
            pass

        try:
            sfi_raw = fetch_url("https://services.swpc.noaa.gov/products/summary/10cm-flux.json", timeout=8)
            sfi_data = json.loads(sfi_raw)
            for k, v in sfi_data.items():
                if k.lower() in ("flux", "f107", "sfi", "solar_flux"):
                    weather["sfi"] = str(int(float(v)))
                    break
        except Exception:
            pass

        if weather["kp"] == "--" or weather["sfi"] == "--":
            try:
                xml_raw = fetch_url("https://www.hamqsl.com/solarxml.php", timeout=8)
                if weather["kp"] == "--":
                    m_kp = re.search(r"<kindex>([^<]+)</kindex>", xml_raw)
                    if m_kp:
                        weather["kp"] = m_kp.group(1).strip()
                if weather["sfi"] == "--":
                    m_sfi = re.search(r"<solarflux>([^<]+)</solarflux>", xml_raw)
                    if m_sfi:
                        weather["sfi"] = m_sfi.group(1).strip()
            except Exception:
                pass

        try:
            wx_url = (
                f"https://api.open-meteo.com/v1/forecast?latitude={cfg['lat']}&longitude={cfg['lon']}"
                "&current=temperature_2m,cloud_cover&temperature_unit=fahrenheit"
            )
            wx_data = json.loads(fetch_url(wx_url, timeout=8))
            cur = wx_data.get("current", {})
            if "cloud_cover" in cur:
                weather["sky"] = f"{int(cur['cloud_cover'])}%"
            if "temperature_2m" in cur:
                weather["temp"] = f"{int(round(cur['temperature_2m']))}F"
        except Exception:
            pass

    def draw_radar(pts, cur_az, cur_el):
        cx, cy, rad = 130.0, 130.0, 112.0
        if radar_canvas is not None:
            shapes = [
                cv.Circle(cx, cy, rad, paint=ft.Paint(color="#0f172a", style=ft.PaintingStyle.FILL)),
                cv.Circle(cx, cy, rad, paint=ft.Paint(color="#334155", stroke_width=1.5, style=ft.PaintingStyle.STROKE)),
                cv.Circle(cx, cy, rad * 0.66, paint=ft.Paint(color="#1e293b", stroke_width=1, style=ft.PaintingStyle.STROKE)),
                cv.Circle(cx, cy, rad * 0.33, paint=ft.Paint(color="#1e293b", stroke_width=1, style=ft.PaintingStyle.STROKE)),
                cv.Line(cx - rad, cy, cx + rad, cy, paint=ft.Paint(color="#1e293b", stroke_width=1)),
                cv.Line(cx, cy - rad, cx, cy + rad, paint=ft.Paint(color="#1e293b", stroke_width=1)),
            ]
            if len(pts) > 1:
                for i in range(len(pts) - 1):
                    az1, el1 = pts[i]
                    az2, el2 = pts[i + 1]
                    r1 = rad * (1.0 - max(0.0, el1) / 90.0)
                    r2 = rad * (1.0 - max(0.0, el2) / 90.0)
                    x1 = cx + r1 * math.sin(math.radians(az1))
                    y1 = cy - r1 * math.cos(math.radians(az1))
                    x2 = cx + r2 * math.sin(math.radians(az2))
                    y2 = cy - r2 * math.cos(math.radians(az2))
                    shapes.append(cv.Line(x1, y1, x2, y2, paint=ft.Paint(color="#38bdf8", stroke_width=2)))
            if cur_el >= 0.0:
                rr = rad * (1.0 - min(90.0, cur_el) / 90.0)
                sx = cx + rr * math.sin(math.radians(cur_az))
                sy = cy - rr * math.cos(math.radians(cur_az))
                shapes.append(cv.Circle(sx, sy, 6, paint=ft.Paint(color="#22c55e", style=ft.PaintingStyle.FILL)))
            radar_canvas.shapes = shapes
            return

        # Fallback Stack-based polar radar if canvas is unavailable
        ctrls = [
            ft.Container(width=rad * 2, height=rad * 2, left=cx - rad, top=cy - rad, bgcolor="#0f172a", border_radius=rad, border=border_all(1.5, "#334155")),
            ft.Container(width=rad * 1.32, height=rad * 1.32, left=cx - rad * 0.66, top=cy - rad * 0.66, border_radius=rad * 0.66, border=border_all(1, "#1e293b")),
            ft.Container(width=rad * 0.66, height=rad * 0.66, left=cx - rad * 0.33, top=cy - rad * 0.33, border_radius=rad * 0.33, border=border_all(1, "#1e293b")),
            ft.Container(width=rad * 2, height=1, left=cx - rad, top=cy, bgcolor="#1e293b"),
            ft.Container(width=1, height=rad * 2, left=cx, top=cy - rad, bgcolor="#1e293b"),
        ]
        for az_p, el_p in pts[::2]:
            rp = rad * (1.0 - max(0.0, el_p) / 90.0)
            px = cx + rp * math.sin(math.radians(az_p)) - 2
            py = cy - rp * math.cos(math.radians(az_p)) - 2
            ctrls.append(ft.Container(width=4, height=4, left=px, top=py, bgcolor="#38bdf8", border_radius=2))
        if cur_el >= 0.0:
            rr = rad * (1.0 - min(90.0, cur_el) / 90.0)
            sx = cx + rr * math.sin(math.radians(cur_az)) - 6
            sy = cy - rr * math.cos(math.radians(cur_az)) - 6
            ctrls.append(ft.Container(width=12, height=12, left=sx, top=sy, bgcolor="#22c55e", border_radius=6))
        radar_stack.controls = ctrls

    def refresh_ui():
        sat = next((s for s in cfg["sats"] if s["norad"] == selected_norad), cfg["sats"][0])
        sat_title.value = f"{sat['name']} ({sat['mode']})"
        grid_text.value = f"{cfg['callsign']} | {latlon_to_grid(cfg['lat'], cfg['lon'])}"
        wx_text.value = f"Kp: {weather['kp']} | SFI: {weather['sfi']} | Sky: {weather['sky']} | Temp: {weather['temp']}"
        status_text.value = status_msg

        rec = satrecs.get(sat["norad"])
        now = datetime.now(timezone.utc)
        if rec:
            rx, tx, az, el, rng = compute_doppler(rec, now, cfg["lat"], cfg["lon"], sat["down"], sat["up"])
            rx_text.value = f"RX: {rx:.3f} MHz"
            tx_text.value = f"TX: {tx:.3f} MHz"
            pos_text.value = f"AZ: {az:.1f} deg | EL: {el:.1f} deg | RNG: {rng:.0f} km"
            passes = predict_passes(rec, cfg["lat"], cfg["lon"], cfg["min_el"], hours=12)
            active_pts = passes[0]["pts"] if passes else []
            draw_radar(active_pts, az, el)

            pass_list.controls.clear()
            if not passes:
                pass_list.controls.append(ft.Text("No passes above min elevation in next 12h.", size=12, color="#94a3b8"))
            else:
                for p in passes[:8]:
                    aos_loc = p["aos"].astimezone()
                    los_loc = p["los"].astimezone()
                    t_str = f"{aos_loc.strftime('%I:%M %p')} - {los_loc.strftime('%I:%M %p')}"
                    pass_list.controls.append(
                        ft.Container(
                            content=ft.Row(
                                [
                                    ft.Text(t_str, size=12, color="#e2e8f0", weight=ft.FontWeight.BOLD),
                                    ft.Text(f"Max {p['max_el']:.0f} deg", size=12, color="#38bdf8"),
                                    ft.Text(f"AZ {p['aos_az']:.0f}->{p['los_az']:.0f}", size=11, color="#94a3b8"),
                                ],
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            ),
                            padding=pad_sym(vertical=6, horizontal=10),
                            bgcolor="#1e293b",
                            border_radius=6,
                        )
                    )
        page.update()

    async def on_gps_click(e):
        nonlocal status_msg
        status_msg = "Acquiring GPS..."
        refresh_ui()
        updated = False
        if geolocator:
            try:
                if hasattr(geolocator, "request_permission_async"):
                    await geolocator.request_permission_async()
                if hasattr(geolocator, "get_current_position_async"):
                    pos = await geolocator.get_current_position_async()
                    if pos:
                        cfg["lat"] = round(float(pos.latitude), 5)
                        cfg["lon"] = round(float(pos.longitude), 5)
                        updated = True
            except Exception:
                updated = False
        if not updated:
            try:
                ip_data = json.loads(fetch_url("http://ip-api.com/json/", timeout=6))
                if ip_data.get("status") == "success":
                    cfg["lat"] = round(float(ip_data["lat"]), 5)
                    cfg["lon"] = round(float(ip_data["lon"]), 5)
                    updated = True
            except Exception:
                pass
        if updated:
            save_station(cfg, storage_dir)
            status_msg = f"GPS locked: {latlon_to_grid(cfg['lat'], cfg['lon'])}"
            threading.Thread(target=update_weather, daemon=True).start()
        else:
            status_msg = "GPS unavailable"
        refresh_ui()

    def on_log_click(e):
        sat = next((s for s in cfg["sats"] if s["norad"] == selected_norad), cfg["sats"][0])
        worked_field = ft.TextField(label="Worked Callsign", autofocus=True)
        grid_field = ft.TextField(label="Their Grid (optional)")

        def save_qso(ev):
            call_w = (worked_field.value or "").strip().upper()
            if not call_w:
                return
            now = datetime.now(timezone.utc)
            my_grid = latlon_to_grid(cfg["lat"], cfg["lon"])
            rec = (
                f"<CALL:{len(call_w)}>{call_w}"
                f"<QSO_DATE:8>{now.strftime('%Y%m%d')}"
                f"<TIME_ON:6>{now.strftime('%H%M%S')}"
                f"<FREQ:7>{sat['down']:.3f}"
                f"<MODE:{len(sat['mode'])}>{sat['mode']}"
                f"<SAT_NAME:{len(sat['name'])}>{sat['name']}"
                f"<PROP_MODE:3>SAT"
                f"<MY_GRIDSQUARE:6>{my_grid}"
            )
            g_w = (grid_field.value or "").strip().upper()
            if g_w:
                rec += f"<GRIDSQUARE:{len(g_w)}>{g_w}"
            rec += "<EOR>\n"
            with open(adif_path, "a", encoding="utf-8") as f:
                f.write(rec)
            close_dlg()

        dlg = ft.AlertDialog(
            title=ft.Text(f"Log QSO ({sat['name']})"),
            content=ft.Column([worked_field, grid_field], tight=True),
            actions=[
                ft.TextButton("Cancel", on_click=lambda ev: close_dlg()),
                ft.Button("Save ADIF", on_click=save_qso),
            ],
        )
        show_dlg(dlg)

    def on_view_logs(e):
        content_str = "No QSOs logged yet."
        if os.path.exists(adif_path):
            with open(adif_path, "r", encoding="utf-8") as f:
                raw = f.read().strip()
                if raw:
                    content_str = raw
        dlg = ft.AlertDialog(
            title=ft.Text("ADIF Log"),
            content=ft.Column([ft.Text(content_str, size=11, selectable=True)], scroll=ft.ScrollMode.AUTO, height=240),
            actions=[ft.TextButton("Close", on_click=lambda ev: close_dlg())],
        )
        show_dlg(dlg)

    def on_settings_click(e):
        call_f = ft.TextField(label="My Callsign", value=cfg["callsign"])
        lat_f = ft.TextField(label="Latitude", value=str(cfg["lat"]))
        lon_f = ft.TextField(label="Longitude", value=str(cfg["lon"]))
        el_f = ft.TextField(label="Min Elevation (deg)", value=str(cfg["min_el"]))

        def save_cfg(ev):
            try:
                cfg["callsign"] = (call_f.value or "WSNS675").strip().upper()
                cfg["lat"] = float(lat_f.value)
                cfg["lon"] = float(lon_f.value)
                cfg["min_el"] = float(el_f.value)
                save_station(cfg, storage_dir)
            except Exception:
                pass
            close_dlg()
            refresh_ui()

        dlg = ft.AlertDialog(
            title=ft.Text("Station Settings"),
            content=ft.Column([call_f, lat_f, lon_f, el_f], tight=True),
            actions=[
                ft.TextButton("Cancel", on_click=lambda ev: close_dlg()),
                ft.Button("Save", on_click=save_cfg),
            ],
        )
        show_dlg(dlg)

    header = ft.Container(
        content=ft.Column(
            [
                ft.Row(
                    [
                        ft.Column([ft.Text("HamSat Native", size=18, weight=ft.FontWeight.BOLD, color="#f8fafc"), grid_text], spacing=2),
                        ft.Row(
                            [
                                ft.Button("GPS", on_click=on_gps_click),
                                ft.Button("Logs", on_click=on_view_logs),
                                ft.Button("Set", on_click=on_settings_click),
                            ],
                            spacing=4,
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                ),
                wx_text,
                status_text,
            ],
            spacing=4,
        ),
        padding=pad_sym(vertical=10, horizontal=12),
        bgcolor="#111827",
        border=border_all(1, "#1e293b"),
    )

    doppler_card = ft.Container(
        content=ft.Column(
            [
                ft.Row([sat_dropdown, ft.Button("Log QSO", on_click=on_log_click)], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                sat_title,
                ft.Row([rx_text, tx_text], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                pos_text,
            ],
            spacing=6,
        ),
        padding=12,
        bgcolor="#111827",
        border_radius=8,
        border=border_all(1, "#1e293b"),
    )

    radar_widget = radar_canvas if radar_canvas is not None else radar_stack
    radar_card = ft.Container(
        content=ft.Column([radar_widget], horizontal_alignment=ft.CrossAxisAlignment.CENTER),
        padding=8,
        bgcolor="#111827",
        border_radius=8,
        border=border_all(1, "#1e293b"),
    )

    page.scroll = ft.ScrollMode.AUTO
    page.add(
        ft.SafeArea(
            content=ft.Container(
                content=ft.Column(
                    [
                        header,
                        doppler_card,
                        radar_card,
                        ft.Text("Upcoming Passes (12h)", size=14, weight=ft.FontWeight.BOLD, color="#e2e8f0"),
                        pass_list,
                    ],
                    spacing=10,
                ),
                padding=10,
            ),
            top=True,
            bottom=True,
        )
    )

    draw_radar([], 0.0, -1.0)
    page.update()

    def bg_worker():
        update_tles()
        update_weather()
        while True:
            try:
                refresh_ui()
            except Exception:
                pass
            time.sleep(2)

    threading.Thread(target=bg_worker, daemon=True).start()


if hasattr(ft, "run"):
    ft.run(main)
else:
    ft.app(target=main)
