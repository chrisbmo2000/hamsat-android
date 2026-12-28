import asyncio
import datetime
import json
import math
import os
import re
import time
import urllib.parse
import urllib.request

import flet as ft
import flet.canvas as cv
from sgp4.api import Satrec, jday

APP_VERSION = "v1.0.1"

DEFAULT_STATION = {
    "callsign": "N0CALL",
    "grid": "FN31pr",
    "lat": 40.7128,
    "lon": -74.0060,
    "alt_km": 0.010,
    "min_el": 10.0,
}

DEFAULT_SATELLITES = [
    {"label": "ISS", "norad": 25544, "downlink": 437.800, "info": "U145.990 PL67.0"},
    {"label": "SO-50", "norad": 27607, "downlink": 436.795, "info": "U145.850 PL67.0"},
    {"label": "AO-91", "norad": 43017, "downlink": 145.960, "info": "U435.250 PL67.0"},
    {"label": "CAS-4A", "norad": 42761, "downlink": 145.870, "info": "U435.220 Linear"},
    {"label": "RS-44", "norad": 44909, "downlink": 435.640, "info": "U145.965 Linear"},
    {"label": "AO-73", "norad": 39444, "downlink": 145.935, "info": "U435.150 Linear"},
    {"label": "PO-101", "norad": 43678, "downlink": 145.900, "info": "U437.500 PL141.3"},
    {"label": "FO-29", "norad": 24278, "downlink": 435.850, "info": "U145.950 Linear"},
]

TLE_FEEDS = [
    ("AMSAT", "https://www.amsat.org/tle/current/nasabare.txt"),
    ("CelesTrak Amateur", "https://celestrak.org/NORAD/elements/gp.php?GROUP=amateur&FORMAT=tle"),
    ("CelesTrak Stations", "https://celestrak.org/NORAD/elements/gp.php?GROUP=stations&FORMAT=tle"),
]


def grid_to_latlon(grid_str):
    g = (grid_str or "").strip()
    if len(g) < 4:
        return None
    g0 = g[0].upper()
    g1 = g[1].upper()
    if not ("A" <= g0 <= "R" and "A" <= g1 <= "R"):
        return None
    if not (g[2].isdigit() and g[3].isdigit()):
        return None
    lon = (ord(g0) - ord("A")) * 20.0 - 180.0 + int(g[2]) * 2.0
    lat = (ord(g1) - ord("A")) * 10.0 - 90.0 + int(g[3]) * 1.0
    if len(g) >= 6:
        g4 = g[4].lower()
        g5 = g[5].lower()
        if "a" <= g4 <= "x" and "a" <= g5 <= "x":
            lon += (ord(g4) - ord("a") + 0.5) * (2.0 / 24.0)
            lat += (ord(g5) - ord("a") + 0.5) * (1.0 / 24.0)
        else:
            lon += 1.0
            lat += 0.5
    else:
        lon += 1.0
        lat += 0.5
    return round(lat, 5), round(lon, 5)


def make_alpha5(norad_id):
    n = int(norad_id)
    if n < 100000:
        return f"{n:05d}"
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ"
    prefix_idx = (n - 100000) // 10000
    rem = n % 10000
    if 0 <= prefix_idx < len(alphabet):
        return f"{alphabet[prefix_idx]}{rem:04d}"
    return str(n)


def parse_tle_catalog(raw_text):
    by_norad = {}
    lines = [ln.strip() for ln in (raw_text or "").splitlines() if ln.strip()]
    i = 0
    while i < len(lines) - 1:
        if lines[i].startswith("1 ") and len(lines[i]) >= 69 and lines[i + 1].startswith("2 ") and len(lines[i + 1]) >= 69:
            l1 = lines[i]
            l2 = lines[i + 1]
            name = ""
            if i > 0 and not lines[i - 1].startswith(("1 ", "2 ")):
                name = lines[i - 1].lstrip("0 ").strip()
            cat_raw = l1[2:7].strip()
            keys = {cat_raw, cat_raw.lstrip("0") or "0"}
            if cat_raw.isdigit():
                keys.add(str(int(cat_raw)))
                keys.add(f"{int(cat_raw):05d}")
            elif len(cat_raw) == 5 and cat_raw[0].isalpha() and cat_raw[1:].isdigit():
                alpha = "ABCDEFGHJKLMNPQRSTUVWXYZ"
                idx = alpha.find(cat_raw[0].upper())
                if idx >= 0:
                    num_id = 100000 + idx * 10000 + int(cat_raw[1:])
                    keys.add(str(num_id))
            for k in keys:
                by_norad[k] = (name, l1, l2)
            i += 2
        else:
            i += 1
    return by_norad


def _gmst_rad(jd_ut1):
    tut1 = (jd_ut1 - 2451545.0) / 36525.0
    gmst_sec = (
        67310.54841
        + (876600.0 * 3600.0 + 8640184.812866) * tut1
        + 0.093104 * (tut1 ** 2)
        - 6.2e-6 * (tut1 ** 3)
    )
    return ((gmst_sec % 86400.0) / 86400.0) * 2.0 * math.pi


def _observer_ecef_km(lat_deg, lon_deg, alt_km):
    a = 6378.137
    f = 1.0 / 298.257223563
    e2 = f * (2.0 - f)
    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)
    sin_lat = math.sin(lat)
    cos_lat = math.cos(lat)
    n = a / math.sqrt(1.0 - e2 * sin_lat * sin_lat)
    x = (n + alt_km) * cos_lat * math.cos(lon)
    y = (n + alt_km) * cos_lat * math.sin(lon)
    z = (n * (1.0 - e2) + alt_km) * sin_lat
    return x, y, z


def look_angles_full(satrec, unix_ts, lat_deg, lon_deg, alt_km):
    dt = datetime.datetime.fromtimestamp(unix_ts, tz=datetime.timezone.utc)
    sec = dt.second + dt.microsecond / 1e6
    jd, fr = jday(dt.year, dt.month, dt.day, dt.hour, dt.minute, sec)
    err, r_teme, v_teme = satrec.sgp4(jd, fr)
    if err != 0:
        return None

    theta = _gmst_rad(jd + fr)
    cos_t = math.cos(theta)
    sin_t = math.sin(theta)
    omega_e = 7.2921150e-5

    rx = cos_t * r_teme[0] + sin_t * r_teme[1]
    ry = -sin_t * r_teme[0] + cos_t * r_teme[1]
    rz = r_teme[2]

    vx = cos_t * v_teme[0] + sin_t * v_teme[1] + omega_e * ry
    vy = -sin_t * v_teme[0] + cos_t * v_teme[1] - omega_e * rx
    vz = v_teme[2]

    ox, oy, oz = _observer_ecef_km(lat_deg, lon_deg, alt_km)
    dx, dy, dz = rx - ox, ry - oy, rz - oz

    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)
    sin_lat, cos_lat = math.sin(lat), math.cos(lat)
    sin_lon, cos_lon = math.sin(lon), math.cos(lon)

    south = sin_lat * cos_lon * dx + sin_lat * sin_lon * dy - cos_lat * dz
    east = -sin_lon * dx + cos_lon * dy
    up = cos_lat * cos_lon * dx + cos_lat * sin_lon * dy + sin_lat * dz

    vs = sin_lat * cos_lon * vx + sin_lat * sin_lon * vy - cos_lat * vz
    ve = -sin_lon * vx + cos_lon * vy
    vu = cos_lat * cos_lon * vx + cos_lat * sin_lon * vy + sin_lat * vz

    rng = math.sqrt(south * south + east * east + up * up)
    if rng <= 0.0:
        return None
    el_deg = math.degrees(math.asin(max(-1.0, min(1.0, up / rng))))
    az_deg = (math.degrees(math.atan2(east, -south)) + 360.0) % 360.0
    range_rate_kms = (south * vs + east * ve + up * vu) / rng
    return {
        "az": az_deg,
        "el": el_deg,
        "range_km": rng,
        "range_rate_kms": range_rate_kms,
    }


def doppler_rx_mhz(base_mhz, range_rate_kms):
    if base_mhz <= 0.0:
        return 0.0
    c_kms = 299792.458
    return base_mhz * (1.0 - range_rate_kms / c_kms)


def doppler_tx_mhz(base_mhz, range_rate_kms):
    if base_mhz <= 0.0:
        return 0.0
    c_kms = 299792.458
    return base_mhz * (1.0 + range_rate_kms / c_kms)


def parse_uplink_from_info(info_str):
    m = re.search(r"U\s*(\d{2,4}\.\d+)", info_str or "", flags=re.IGNORECASE)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            pass
    return 0.0


def find_next_pass(satrec, start_ts, lat_deg, lon_deg, alt_km, min_el=10.0, hours=36):
    step = 20
    end_ts = start_ts + hours * 3600
    t = start_ts
    in_pass = False
    aos_ts = None
    max_el = -90.0
    tca_ts = None
    track_pts = []

    la0 = look_angles_full(satrec, t, lat_deg, lon_deg, alt_km)
    if la0 and la0["el"] > 0.0:
        in_pass = True
        aos_ts = t
        max_el = la0["el"]
        tca_ts = t
        track_pts.append((la0["az"], la0["el"]))

    while t <= end_ts:
        t += step
        la = look_angles_full(satrec, t, lat_deg, lon_deg, alt_km)
        if not la:
            continue
        el = la["el"]
        if el > 0.0:
            if not in_pass:
                in_pass = True
                aos_ts = t - step // 2
                max_el = el
                tca_ts = t
                track_pts = []
            if el > max_el:
                max_el = el
                tca_ts = t
            track_pts.append((la["az"], el))
        else:
            if in_pass:
                los_ts = t - step // 2
                if max_el >= min_el:
                    return {
                        "aos": aos_ts,
                        "tca": tca_ts,
                        "los": los_ts,
                        "max_el": max_el,
                        "track": track_pts,
                    }
                in_pass = False
                aos_ts = None
                max_el = -90.0
                tca_ts = None
                track_pts = []
    return None


def fmt_countdown(seconds_left):
    if seconds_left <= 0:
        return "ACTIVE NOW"
    s = int(seconds_left)
    h = s // 3600
    m = (s % 3600) // 60
    sec = s % 60
    if h > 0:
        return f"T-{h:02d}:{m:02d}:{sec:02d}"
    return f"T-{m:02d}:{sec:02d}"


def main(page: ft.Page):
    page.title = f"HAMSAT MONITOR {APP_VERSION}"
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = "#0B111A"
    page.padding = 10

    data_dir = os.path.join(os.path.expanduser("~"), ".hamsat_monitor")
    os.makedirs(data_dir, exist_ok=True)

    def load_json_store(key, fallback):
        fp = os.path.join(data_dir, f"{key}.json")
        try:
            if os.path.exists(fp):
                with open(fp, "r", encoding="utf-8") as sf:
                    return json.load(sf)
        except Exception:
            pass
        return json.loads(json.dumps(fallback))

    def save_json_store(key, value):
        fp = os.path.join(data_dir, f"{key}.json")
        try:
            with open(fp, "w", encoding="utf-8") as sf:
                json.dump(value, sf, indent=2)
        except Exception:
            pass

    station = load_json_store("hamsat_station_v1", DEFAULT_STATION)
    sat_configs = load_json_store("hamsat_sats_v1", DEFAULT_SATELLITES)
    tle_cache_fp = os.path.join(data_dir, "hamsat_tle_cache_v1.txt")
    tle_cache_text = ""
    try:
        if os.path.exists(tle_cache_fp):
            with open(tle_cache_fp, "r", encoding="utf-8") as tf:
                tle_cache_text = tf.read()
    except Exception:
        tle_cache_text = ""

    sat_states = []
    selected_norad = [None]
    radar_zoom = [1.0]
    radar_pan = [0.0, 0.0]

    def rebuild_sat_states():
        catalog = parse_tle_catalog(tle_cache_text)
        now_u = time.time()
        new_states = []
        for cfg in sat_configs:
            nid = int(cfg.get("norad", 0))
            st = {
                "label": cfg.get("label", f"N{nid}"),
                "norad": nid,
                "downlink": float(cfg.get("downlink", 0.0)),
                "uplink": parse_uplink_from_info(cfg.get("info", "")),
                "info": cfg.get("info", ""),
                "satrec": None,
                "has_tle": False,
                "pass": None,
                "live": None,
            }
            tup = catalog.get(str(nid)) or catalog.get(make_alpha5(nid))
            if tup:
                _, l1, l2 = tup
                try:
                    sr = Satrec.twoline2rv(l1, l2)
                    st["satrec"] = sr
                    st["has_tle"] = True
                    st["pass"] = find_next_pass(
                        sr,
                        now_u,
                        station["lat"],
                        station["lon"],
                        station["alt_km"],
                        min_el=station["min_el"],
                    )
                except Exception:
                    pass
            new_states.append(st)
        sat_states[:] = new_states
        if sat_states and selected_norad[0] is None:
            selected_norad[0] = sat_states[0]["norad"]

    rebuild_sat_states()

    status_text = ft.Text(
        "Ready — tap Sync TLEs for latest passes",
        size=12,
        color="#94A3B8",
    )
    header_sub = ft.Text(
        f"{station['callsign']} | {station['grid']} | Min El {station['min_el']:.0f}° | {APP_VERSION}",
        size=12,
        color="#38BDF8",
        weight=ft.FontWeight.BOLD,
    )

    radar_canvas = cv.Canvas(
        width=280,
        height=280,
        shapes=[],
    )
    radar_caption = ft.Text(
        "Tap a satellite below to plot pass track",
        size=12,
        color="#CBD5E1",
        text_align=ft.TextAlign.CENTER,
    )

    def draw_radar():
        size = 280.0
        cx, cy = size / 2.0, size / 2.0
        base_r = 122.0
        z = radar_zoom[0]
        px, py = radar_pan[0], radar_pan[1]

        def proj(az_deg, el_deg):
            r_norm = max(0.0, min(1.0, (90.0 - max(0.0, el_deg)) / 90.0))
            rad = math.radians(az_deg)
            x0 = cx + r_norm * base_r * math.sin(rad)
            y0 = cy - r_norm * base_r * math.cos(rad)
            return cx + (x0 - cx) * z + px, cy + (y0 - cy) * z + py

        shapes = [
            cv.Rect(0, 0, size, size, border_radius=12, paint=ft.Paint(color="#0F172A")),
        ]
        for el_ring in (0, 30, 60):
            r_pix = ((90.0 - el_ring) / 90.0) * base_r * z
            shapes.append(
                cv.Circle(
                    cx + px,
                    cy + py,
                    r_pix,
                    paint=ft.Paint(
                        color="#38BDF8" if el_ring == 0 else "#1E293B",
                        style=ft.PaintingStyle.STROKE,
                        stroke_width=1.5 if el_ring == 0 else 1.0,
                    ),
                )
            )
        # Crosshairs
        n_x, n_y = proj(0, 0)
        s_x, s_y = proj(180, 0)
        w_x, w_y = proj(270, 0)
        e_x, e_y = proj(90, 0)
        axis_paint = ft.Paint(color="#1E293B", stroke_width=1.0)
        shapes.append(cv.Line(n_x, n_y, s_x, s_y, paint=axis_paint))
        shapes.append(cv.Line(w_x, w_y, e_x, e_y, paint=axis_paint))

        # Compass labels
        for lbl, az in (("N", 0), ("E", 90), ("S", 180), ("W", 270)):
            lx, ly = proj(az, -4)
            shapes.append(
                cv.Text(
                    lx - 4,
                    ly - 7,
                    lbl,
                    style=ft.TextStyle(size=11, color="#64748B", weight=ft.FontWeight.BOLD),
                )
            )

        target = next((s for s in sat_states if s["norad"] == selected_norad[0]), None)
        if target and target.get("pass") and target["pass"].get("track"):
            pts = target["pass"]["track"]
            track_paint = ft.Paint(color="#10B981", stroke_width=2.2)
            for idx in range(len(pts) - 1):
                x1, y1 = proj(pts[idx][0], pts[idx][1])
                x2, y2 = proj(pts[idx + 1][0], pts[idx + 1][1])
                shapes.append(cv.Line(x1, y1, x2, y2, paint=track_paint))
            ax, ay = proj(pts[0][0], pts[0][1])
            lx, ly = proj(pts[-1][0], pts[-1][1])
            shapes.append(cv.Circle(ax, ay, 4, paint=ft.Paint(color="#38BDF8")))
            shapes.append(cv.Circle(lx, ly, 4, paint=ft.Paint(color="#F43F5E")))

        if target and target.get("live") and target["live"]["el"] > 0:
            sx, sy = proj(target["live"]["az"], target["live"]["el"])
            shapes.append(cv.Circle(sx, sy, 6, paint=ft.Paint(color="#FACC15")))

        if target:
            p = target.get("pass")
            if p:
                aos_utc = datetime.datetime.fromtimestamp(p["aos"], tz=datetime.timezone.utc).strftime("%H:%M:%S UTC")
                radar_caption.value = f"{target['label']} • AOS {aos_utc} • Max El {p['max_el']:.1f}° • Zoom {z:.1f}x"
            else:
                radar_caption.value = f"{target['label']} • No pass > {station['min_el']:.0f}° in 36h • Zoom {z:.1f}x"

        radar_canvas.shapes = shapes
        radar_canvas.update()
        radar_caption.update()

    sat_list_col = ft.Column(spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)

    def select_satellite(nid):
        selected_norad[0] = nid
        refresh_ui()

    def refresh_ui():
        now_u = time.time()
        cards = []
        for st in sat_states:
            if st["satrec"]:
                st["live"] = look_angles_full(
                    st["satrec"], now_u, station["lat"], station["lon"], station["alt_km"]
                )
                p = st.get("pass")
                if not p or now_u > p["los"]:
                    st["pass"] = find_next_pass(
                        st["satrec"],
                        now_u,
                        station["lat"],
                        station["lon"],
                        station["alt_km"],
                        min_el=station["min_el"],
                    )

        def sort_key(item):
            live = item.get("live")
            if live and live["el"] > 0:
                return (0, -live["el"])
            p = item.get("pass")
            if p:
                return (1, p["aos"])
            return (2, 9e12)

        ordered = sorted(sat_states, key=sort_key)
        for st in ordered:
            live = st.get("live")
            p = st.get("pass")
            is_active = bool(live and live["el"] > 0)
            is_sel = st["norad"] == selected_norad[0]

            rr = live["range_rate_kms"] if live else 0.0
            rx_dop = doppler_rx_mhz(st["downlink"], rr)
            tx_dop = doppler_tx_mhz(st["uplink"], rr)

            if not st["has_tle"]:
                badge_txt = "NO TLE"
                badge_col = "#EF4444"
                sub_line = "Tap Sync TLEs to download orbit"
            elif is_active:
                badge_txt = f"ACTIVE • EL {live['el']:.1f}° • AZ {live['az']:.0f}°"
                badge_col = "#10B981"
                sub_line = f"Max El {p['max_el']:.0f}°" if p else "Overhead now"
            elif p:
                aos_dt = datetime.datetime.fromtimestamp(p["aos"], tz=datetime.timezone.utc).strftime("%H:%M:%S UTC")
                badge_txt = f"{fmt_countdown(p['aos'] - now_u)} • MAX {p['max_el']:.0f}°"
                badge_col = "#38BDF8"
                sub_line = f"AOS {aos_dt}"
            else:
                badge_txt = f"NO PASS > {station['min_el']:.0f}°"
                badge_col = "#64748B"
                sub_line = "Next 36 hours"

            freq_line = f"RX {rx_dop:.4f} MHz" if rx_dop > 0 else "No Downlink Set"
            if tx_dop > 0:
                freq_line += f"  |  TX {tx_dop:.4f} MHz"
            if st["info"]:
                freq_line += f"  ({st['info']})"

            card = ft.Container(
                bgcolor="#162032" if is_sel else "#111827",
                border=ft.border.all(1.5 if is_sel else 1.0, "#38BDF8" if is_sel else "#1E293B"),
                border_radius=10,
                padding=10,
                on_click=lambda e, n=st["norad"]: select_satellite(n),
                content=ft.Column(
                    spacing=4,
                    controls=[
                        ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Text(f"{st['label']} (#{st['norad']})", size=15, weight=ft.FontWeight.BOLD, color="#F8FAFC"),
                                ft.Text(badge_txt, size=12, weight=ft.FontWeight.BOLD, color=badge_col),
                            ],
                        ),
                        ft.Text(freq_line, size=12, color="#FACC15"),
                        ft.Text(sub_line, size=11, color="#94A3B8"),
                    ],
                ),
            )
            cards.append(card)

        sat_list_col.controls = cards
        sat_list_col.update()
        draw_radar()

    async def sync_tles_async(e=None):
        nonlocal tle_cache_text
        status_text.value = "Syncing TLE feeds from AMSAT & CelesTrak..."
        status_text.update()

        def _worker():
            chunks = []
            headers = {"User-Agent": f"HamSatMonitorAndroid/{APP_VERSION}"}
            for _, url in TLE_FEEDS:
                try:
                    req = urllib.request.Request(url, headers=headers)
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        chunks.append(resp.read().decode("utf-8", errors="ignore"))
                except Exception:
                    pass
            return "\n".join(chunks)

        merged = await asyncio.to_thread(_worker)
        cat = parse_tle_catalog(merged)
        if cat:
            tle_cache_text = merged
            try:
                with open(tle_cache_fp, "w", encoding="utf-8") as tf:
                    tf.write(tle_cache_text)
            except Exception:
                pass
            rebuild_sat_states()
            status_text.value = f"Synced {len(cat)} TLE records • {datetime.datetime.now(datetime.timezone.utc).strftime('%H:%M UTC')}"
        else:
            status_text.value = "Sync failed — check internet connection"
        status_text.update()
        refresh_ui()

    def open_station_dialog(e):
        cs_field = ft.TextField(label="Callsign", value=station["callsign"])
        grid_field = ft.TextField(label="Maidenhead Grid (e.g. FN31pr)", value=station["grid"])
        el_field = ft.TextField(label="Min Pass Elevation (deg)", value=str(station["min_el"]))

        def save_station(ev):
            cs = (cs_field.value or "N0CALL").strip().upper()
            gr = (grid_field.value or "FN31pr").strip()
            coords = grid_to_latlon(gr)
            if coords:
                station["lat"], station["lon"] = coords
                station["grid"] = gr
            station["callsign"] = cs
            try:
                station["min_el"] = max(0.0, min(85.0, float(el_field.value)))
            except ValueError:
                pass
            save_json_store("hamsat_station_v1", station)
            header_sub.value = f"{station['callsign']} | {station['grid']} | Min El {station['min_el']:.0f}° | {APP_VERSION}"
            header_sub.update()
            rebuild_sat_states()
            page.pop_dialog()
            refresh_ui()

        dlg = ft.AlertDialog(
            title=ft.Text("Station Settings"),
            content=ft.Column(tight=True, spacing=10, controls=[cs_field, grid_field, el_field]),
            actions=[
                ft.TextButton("Cancel", on_click=lambda ev: page.pop_dialog()),
                ft.Button(content="Save", on_click=save_station),
            ],
        )
        page.show_dialog(dlg)

    def open_add_sat_dialog(e):
        lbl_field = ft.TextField(label="Satellite Name (e.g. ISS)")
        nid_field = ft.TextField(label="NORAD Catalog ID (e.g. 25544)", keyboard_type=ft.KeyboardType.NUMBER)
        dl_field = ft.TextField(label="Downlink MHz (e.g. 437.800)", keyboard_type=ft.KeyboardType.NUMBER)
        info_field = ft.TextField(label="Uplink / Tone / Mode (e.g. U145.990 PL67.0)")

        def add_sat(ev):
            try:
                nid = int((nid_field.value or "").strip())
            except ValueError:
                return
            lbl = (lbl_field.value or f"N{nid}").strip().upper()
            try:
                dl = float((dl_field.value or "0").strip())
            except ValueError:
                dl = 0.0
            sat_configs.append({
                "label": lbl,
                "norad": nid,
                "downlink": dl,
                "info": (info_field.value or "").strip(),
            })
            save_json_store("hamsat_sats_v1", sat_configs)
            selected_norad[0] = nid
            rebuild_sat_states()
            page.pop_dialog()
            refresh_ui()

        dlg = ft.AlertDialog(
            title=ft.Text("Add Satellite"),
            content=ft.Column(tight=True, spacing=10, controls=[lbl_field, nid_field, dl_field, info_field]),
            actions=[
                ft.TextButton("Cancel", on_click=lambda ev: page.pop_dialog()),
                ft.Button(content="Add", on_click=add_sat),
            ],
        )
        page.show_dialog(dlg)

    def zoom_step(mult):
        radar_zoom[0] = max(1.0, min(6.0, radar_zoom[0] * mult))
        if radar_zoom[0] <= 1.01:
            radar_zoom[0] = 1.0
            radar_pan[:] = [0.0, 0.0]
        draw_radar()

    def on_radar_pan(e: ft.DragUpdateEvent):
        if radar_zoom[0] > 1.01:
            radar_pan[0] += e.delta_x
            radar_pan[1] += e.delta_y
            draw_radar()

    radar_gesture = ft.GestureDetector(
        content=radar_canvas,
        on_pan_update=on_radar_pan,
        on_double_tap=lambda e: zoom_step(0.0),
    )

    page.add(
        ft.Column(
            expand=True,
            spacing=8,
            controls=[
                ft.Container(
                    bgcolor="#162032",
                    border_radius=10,
                    padding=10,
                    content=ft.Column(
                        spacing=4,
                        controls=[
                            ft.Row(
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                controls=[
                                    ft.Text("HAMSAT MONITOR", size=18, weight=ft.FontWeight.BOLD, color="#F8FAFC"),
                                    ft.Row(
                                        spacing=4,
                                        controls=[
                                            ft.IconButton(ft.Icons.REFRESH, tooltip="Sync TLEs", on_click=sync_tles_async),
                                            ft.IconButton(ft.Icons.ADD_CIRCLE_OUTLINE, tooltip="Add Satellite", on_click=open_add_sat_dialog),
                                            ft.IconButton(ft.Icons.SETTINGS, tooltip="Station Settings", on_click=open_station_dialog),
                                        ],
                                    ),
                                ],
                            ),
                            header_sub,
                            status_text,
                        ],
                    ),
                ),
                ft.Container(
                    alignment=ft.Alignment.CENTER,
                    content=ft.Column(
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=4,
                        controls=[
                            radar_gesture,
                            ft.Row(
                                alignment=ft.MainAxisAlignment.CENTER,
                                spacing=8,
                                controls=[
                                    ft.OutlinedButton("Zoom +", on_click=lambda e: zoom_step(1.35)),
                                    ft.OutlinedButton("Zoom -", on_click=lambda e: zoom_step(1.0 / 1.35)),
                                    ft.OutlinedButton("Reset", on_click=lambda e: zoom_step(0.0)),
                                ],
                            ),
                            radar_caption,
                        ],
                    ),
                ),
                sat_list_col,
            ],
        )
    )

    refresh_ui()
    if not tle_cache_text:
        page.run_task(sync_tles_async)

    async def ticker():
        while True:
            await asyncio.sleep(1.0)
            try:
                refresh_ui()
            except Exception:
                pass

    page.run_task(ticker)


if __name__ == "__main__":
    ft.run(main)
