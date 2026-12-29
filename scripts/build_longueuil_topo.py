#!/usr/bin/env python3
"""
Build the flagship georeferenced Quebec 1:20 000 topographic tile `longueuil-topo-31h11`
using the user's authentic 1978 & 1998 MRNF/MTF sheets (31H11-200-0101),
crossfading seamlessly into Esri Wayback 2014, 2019, and Esri World Topo 2026.
"""
import json
import math
import struct
import subprocess
import time
import urllib.request
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLACES_DIR = ROOT / "places"
CACHE_DIR = Path("/tmp/mtl_paper_terrain_cache")
CACHE_DIR.mkdir(parents=True, exist_ok=True)

USER_AGENT = "QuebecPaperTerrain/1.0 (+local static viewer)"
EARTH_R = 6378137.0
ORIGIN_SHIFT = 2.0 * math.pi * EARTH_R / 2.0
SLAB_SIZE = 10.0

# Exact NTS/MTM 31H11-200-0101 sheet geographic bounds (printed on all 4 corners!)
SHEET_WEST = -73.5000   # 73°30'00" W
SHEET_EAST = -73.2500   # 73°15'00" W
SHEET_SOUTH = 45.5000   # 45°30'00" N
SHEET_NORTH = 45.6250   # 45°37'30" N

# Verified inner neatline pixel bounds on the 2 uploaded scans
SHEET_SCANS = [
    {
        "out": "topo_1978.webp",
        "path": "/Users/kengibeault/.gemini/antigravity/brain/f82311b3-a44c-4c7b-9689-a4b94bd9aa0d/.user_uploaded/media_1798580750944_809deb7a.jpg",
        "tl": (88, 74),
        "br": (1918, 1382),
    },
    {
        "out": "topo_1998.webp",
        "path": "/Users/kengibeault/.gemini/antigravity/brain/f82311b3-a44c-4c7b-9689-a4b94bd9aa0d/.user_uploaded/media_1798580752027_bd92973e.jpg",
        "tl": (84, 126),
        "br": (1919, 1433),
    },
]

# Target square slab centered on Boucherville / Saint-Hubert / Mont Saint-Bruno
CENTER_LAT = 45.5625
CENTER_LON = -73.3750
HALF_KM = 6.90  # 13.8 x 13.8 km — fits 100% inside 31H11-200-0101 (19.5 x 13.9 km) with zero white margins!
DEM_ZOOM = 12
MAP_ZOOM = 13

REMOTE_LAYERS = [
    {
        "file": "wayback_2014.webp",
        "era": "2014",
        "url": "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/WMTS/1.0.0/default028mm/MapServer/tile/10/{z}/{y}/{x}",
        "ext": "jpg",
    },
    {
        "file": "wayback_2019.webp",
        "era": "2019",
        "url": "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/WMTS/1.0.0/default028mm/MapServer/tile/30442/{z}/{y}/{x}",
        "ext": "jpg",
    },
    {
        "file": "esri_modern_topo.webp",
        "era": "2026",
        "url": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}",
        "ext": "jpg",
    },
]

EVENTS = [
    {"year": "1761:", "caption": "Vieux Moulin érigé au lac du Moulin.", "lat": 45.5482, "lon": -73.3282, "era": "1978", "azim": -26},
    {"year": "1967:", "caption": "Pont-tunnel Louis-Hippolyte-La Fontaine inauguré.", "lat": 45.5818, "lon": -73.4930, "era": "1978", "azim": 30},
    {"year": "1970:", "caption": "Parc régional Michel-Chartrand ouvert à Longueuil.", "lat": 45.5260, "lon": -73.4650, "era": "1978", "azim": -34},
    {"year": "1978:", "caption": "Édition Terres et Forêts du Québec (31H11).", "lat": 45.5625, "lon": -73.3750, "era": "1978", "azim": 22},
    {"year": "1983:", "caption": "Parc national des Îles-de-Boucherville créé.", "lat": 45.5910, "lon": -73.4795, "era": "1998", "azim": -24},
    {"year": "1985:", "caption": "Parc national du Mont-Saint-Bruno créé.", "lat": 45.5535, "lon": -73.3210, "era": "1998", "azim": 36},
    {"year": "1998:", "caption": "Révision MRN — croissance de Boucherville et Sainte-Julie.", "lat": 45.5900, "lon": -73.4100, "era": "1998", "azim": -18},
    {"year": "2012:", "caption": "Autoroute 30 prolongée au sud de Saint-Bruno.", "lat": 45.5120, "lon": -73.3680, "era": "2026", "azim": 24},
]

EXPLORE = [
    {"year": "1761:", "caption": "Vieux Moulin du Mont-Saint-Bruno.", "lat": 45.5482, "lon": -73.3282, "era": "1978"},
    {"year": "1927:", "caption": "Aéroport de Saint-Hubert ouvert.", "lat": 45.5175, "lon": -73.4169, "era": "1978"},
    {"year": "1967:", "caption": "Pont-tunnel Louis-Hippolyte-La Fontaine.", "lat": 45.5818, "lon": -73.4930, "era": "1978"},
    {"year": "1970:", "caption": "Parc Michel-Chartrand à Longueuil.", "lat": 45.5260, "lon": -73.4650, "era": "1978"},
    {"year": "1983:", "caption": "Parc national des Îles-de-Boucherville.", "lat": 45.5910, "lon": -73.4795, "era": "1998"},
    {"year": "1985:", "caption": "Parc national du Mont-Saint-Bruno.", "lat": 45.5535, "lon": -73.3210, "era": "1998"},
    {"year": "1998:", "caption": "Boucherville — expansion résidentielle.", "lat": 45.5915, "lon": -73.4360, "era": "1998"},
    {"year": "1998:", "caption": "Sainte-Julie — carrefour de la 20.", "lat": 45.5920, "lon": -73.3440, "era": "1998"},
    {"year": "Lac:", "caption": "Lac Seigneurial au cœur du massif.", "lat": 45.5468, "lon": -73.3245, "era": "2014"},
    {"year": "2012:", "caption": "Échangeur de l'autoroute 30.", "lat": 45.5120, "lon": -73.3680, "era": "2026"},
]


def latlon_to_3857(lat: float, lon: float):
    mx = lon * ORIGIN_SHIFT / 180.0
    my = math.log(math.tan((90.0 + lat) * math.pi / 360.0)) / (math.pi / 180.0)
    my = my * ORIGIN_SHIFT / 180.0
    return mx, my


def latlon_to_tile_px(lat: float, lon: float, z: int):
    n = 2 ** z
    x = (lon + 180.0) / 360.0 * n
    lat_rad = math.radians(lat)
    y = (1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n
    tx = int(math.floor(x))
    ty = int(math.floor(y))
    return tx, ty, (x - tx) * 256.0, (y - ty) * 256.0


def download_tile(url: str, cache_path: Path):
    if cache_path.exists() and cache_path.stat().st_size > 200:
        return cache_path
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = resp.read()
                if len(data) > 200:
                    cache_path.write_bytes(data)
                    return cache_path
        except Exception as e:
            if attempt == 2:
                raise RuntimeError(f"Failed {url}: {e}")
            time.sleep(0.6)
    raise RuntimeError(f"Empty tile {url}")


def decode_png_rgb(path: Path):
    raw = path.read_bytes()
    pos = 8
    idat = bytearray()
    width = height = bit_depth = color_type = 0
    while pos < len(raw):
        length = struct.unpack(">I", raw[pos:pos + 4])[0]
        ctype = raw[pos + 4:pos + 8]
        chunk = raw[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _, _, _ = struct.unpack(">IIBBBBB", chunk)
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            break
    bpp = {0: 1, 2: 3, 4: 2, 6: 4}[color_type]
    data = zlib.decompress(bytes(idat))
    stride = width * bpp
    out = bytearray(height * stride)
    p = 0
    for y in range(height):
        filt = data[p]
        p += 1
        row = bytearray(data[p:p + stride])
        p += stride
        prev_off = (y - 1) * stride
        cur_off = y * stride
        if filt == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif filt == 2 and y > 0:
            for i in range(stride):
                row[i] = (row[i] + out[prev_off + i]) & 0xFF
        elif filt == 3:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = out[prev_off + i] if y > 0 else 0
                row[i] = (row[i] + ((a + b) >> 1)) & 0xFF
        elif filt == 4:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = out[prev_off + i] if y > 0 else 0
                c = out[prev_off + i - bpp] if (y > 0 and i >= bpp) else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[i] = (row[i] + pr) & 0xFF
        out[cur_off:cur_off + stride] = row
    return width, height, bpp, out


def write_gray_png(path: Path, width: int, height: int, pixels: bytes):
    def chunk(ctype: bytes, data: bytes):
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw.extend(pixels[y * width:(y + 1) * width])
    idat = zlib.compress(bytes(raw), 9)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b""))


def compute_preview_dem(assets_dir: Path, meta: dict):
    w, h = 768, 768
    canvas = bytearray(w * h * 3)
    for dy in range(3):
        for dx in range(3):
            tw, th, bpp, data = decode_png_rgb(assets_dir / f"terrarium_{dx}_{dy}.png")
            for y in range(256):
                src_off = y * tw * bpp
                dst_off = ((dy * 256 + y) * w + dx * 256) * 3
                for x in range(256):
                    s = src_off + x * bpp
                    d = dst_off + x * 3
                    canvas[d], canvas[d + 1], canvas[d + 2] = data[s], data[s + 1], data[s + 2]
    grid = 64
    dem = []
    dem_min, dem_max = 1e9, -1e9
    for j in range(grid):
        z_km = ((j / (grid - 1)) * 2.0 - 1.0) * meta["halfKm"]
        py = max(0, min(767, round(meta["pinPy"] + (z_km * 1000.0) / meta["mPerPx"])))
        row = []
        for i in range(grid):
            x_km = ((i / (grid - 1)) * 2.0 - 1.0) * meta["halfKm"]
            px = max(0, min(767, round(meta["pinPx"] + (x_km * 1000.0) / meta["mPerPx"])))
            idx = (py * w + px) * 3
            e = max(0.0, (canvas[idx] * 256.0 + canvas[idx + 1] + canvas[idx + 2] / 256.0) - 32768.0)
            row.append(e)
            dem_min = min(dem_min, e)
            dem_max = max(dem_max, e)
        dem.append(row)
    for _ in range(2):
        sm = [list(r) for r in dem]
        for j in range(1, grid - 1):
            for i in range(1, grid - 1):
                sm[j][i] = (dem[j][i] * 4 + dem[j - 1][i] + dem[j + 1][i] + dem[j][i - 1] + dem[j][i + 1]) / 8.0
        dem = sm
    span_m = max(1.0, dem_max - dem_min)
    h_cap = SLAB_SIZE * 0.135
    max_elev = h_cap * math.tanh(((span_m / (meta["halfKm"] * 2000.0)) * SLAB_SIZE * 5.0) / h_cap)
    pixels = bytearray(grid * grid)
    for j in range(grid):
        for i in range(grid):
            t = max(0.0, min(1.0, (dem[j][i] - dem_min) / span_m))
            pixels[j * grid + i] = int(round((t ** 0.90) * 255.0))
    write_gray_png(assets_dir / "preview_dem.png", grid, grid, bytes(pixels))
    return round(max_elev, 4), round(dem_min, 1), round(dem_max, 1)


def crop_georef_sheet(scan: dict, bbox3857: list, out_webp: Path):
    """Crop the exact square bbox3857 region out of the uploaded 31H11-200-0101 scan."""
    # Convert bbox3857 corners back to lat/lon
    minx, miny, maxx, maxy = bbox3857
    def m_to_lon(mx): return (mx / ORIGIN_SHIFT) * 180.0
    def m_to_lat(my):
        lat = (my / ORIGIN_SHIFT) * 180.0
        return 180.0 / math.pi * (2.0 * math.atan(math.exp(lat * math.pi / 180.0)) - math.pi / 2.0)

    west, east = m_to_lon(minx), m_to_lon(maxx)
    south, north = m_to_lat(miny), m_to_lat(maxy)

    # Map sheet bounds to scan pixel bounds (using EPSG:3857 linear interpolation matches MTM 1:20k within ~1-2 px!)
    s_minx, s_miny = latlon_to_3857(SHEET_SOUTH, SHEET_WEST)
    s_maxx, s_maxy = latlon_to_3857(SHEET_NORTH, SHEET_EAST)
    tl_x, tl_y = scan["tl"]
    br_x, br_y = scan["br"]
    sw, sh = br_x - tl_x, br_y - tl_y

    x0 = tl_x + ((minx - s_minx) / (s_maxx - s_minx)) * sw
    x1 = tl_x + ((maxx - s_minx) / (s_maxx - s_minx)) * sw
    y0 = tl_y + ((s_maxy - maxy) / (s_maxy - s_miny)) * sh
    y1 = tl_y + ((s_maxy - miny) / (s_maxy - s_miny)) * sh

    cx, cy = int(round(x0)), int(round(y0))
    cw, ch = int(round(x1 - x0)), int(round(y1 - y0))
    # Clamp strictly inside neatline
    cx = max(tl_x, cx)
    cy = max(tl_y, cy)
    cw = min(br_x - cx, cw)
    ch = min(br_y - cy, ch)
    print(f"  {scan['out']}: crop {cw}x{ch}+{cx}+{cy} (lon {west:.4f}..{east:.4f}, lat {south:.4f}..{north:.4f})")

    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", scan["path"],
        "-vf", f"crop={cw}:{ch}:{cx}:{cy},scale=2048:2048:flags=lanczos",
        "-c:v", "libwebp", "-quality", "86", "-preset", "photo",
        str(out_webp),
    ], check=True)


def stitch_remote_layer(layer_def: dict, z: int, out_path: Path, bbox3857: list):
    minx, miny, maxx, maxy = bbox3857
    world_m = 2.0 * ORIGIN_SHIFT
    tile_m = world_m / (2 ** z)
    n = 2 ** z
    fx0, fx1 = (minx + ORIGIN_SHIFT) / tile_m, (maxx + ORIGIN_SHIFT) / tile_m
    fy0, fy1 = (ORIGIN_SHIFT - maxy) / tile_m, (ORIGIN_SHIFT - miny) / tile_m
    tx0, tx1 = max(0, int(math.floor(fx0))), min(n - 1, int(math.floor(fx1)))
    ty0, ty1 = max(0, int(math.floor(fy0))), min(n - 1, int(math.floor(fy1)))
    cols, rows = tx1 - tx0 + 1, ty1 - ty0 + 1
    inputs, layout = [], []
    for ry, ty in enumerate(range(ty0, ty1 + 1)):
        for rx, tx in enumerate(range(tx0, tx1 + 1)):
            cpath = CACHE_DIR / layer_def["era"] / f"{z}_{tx}_{ty}.{layer_def['ext']}"
            download_tile(layer_def["url"].format(z=z, x=tx, y=ty), cpath)
            inputs.extend(["-i", str(cpath)])
            layout.append(f"{rx * 256}_{ry * 256}")
    crop_x = max(0, int(round((fx0 - tx0) * 256.0)))
    crop_y = max(0, int(round((fy0 - ty0) * 256.0)))
    crop_w = min(cols * 256 - crop_x, max(16, int(round((fx1 - fx0) * 256.0))))
    crop_h = min(rows * 256 - crop_y, max(16, int(round((fy1 - fy0) * 256.0))))
    in_labels = "".join(f"[{i}:v]" for i in range(cols * rows))
    fc = f"{in_labels}xstack=inputs={cols * rows}:layout={'|'.join(layout)}[st];[st]crop={crop_w}:{crop_h}:{crop_x}:{crop_y},scale=2048:2048:flags=lanczos[out]"
    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        *inputs, "-filter_complex", fc, "-map", "[out]",
        "-c:v", "libwebp", "-quality", "82", "-preset", "photo",
        str(out_path),
    ], check=True)


def build_story():
    cx, cy = latlon_to_3857(CENTER_LAT, CENTER_LON)
    cos_lat = math.cos(math.radians(CENTER_LAT))
    def to_km(lat, lon):
        mx, my = latlon_to_3857(lat, lon)
        lim = HALF_KM * 0.90
        return (
            round(max(-lim, min(lim, ((mx - cx) * cos_lat) / 1000.0)), 2),
            round(max(-lim, min(lim, -((my - cy) * cos_lat) / 1000.0)), 2),
        )

    t_cursor = 8.0
    step_t = 9.8
    hist_events = []
    flight_path = [
        {"t": 0.0, "elevDeg": 89.4, "azimDeg": 0, "dist": 26.8, "lxKm": 0, "ly": 0, "lzKm": 0, "fov": 33.5, "hold": True},
        {"t": 2.8, "elevDeg": 52, "azimDeg": 0, "dist": 16.2, "lxKm": 0, "ly": 0.08, "lzKm": 0, "fov": 32.4, "hold": False},
    ]
    for idx, ev in enumerate(EVENTS):
        xk, zk = to_km(ev["lat"], ev["lon"])
        az = ev["azim"]
        hist_events.append({
            "year": ev["year"], "caption": ev["caption"],
            "xKm": xk, "zKm": zk, "panelYawDeg": az, "isAreaWide": False,
            "tStart": round(t_cursor, 2), "tEnd": round(t_cursor + 3.82, 2),
            "highlightWords": [], "accentKind": 0,
        })
        if idx > 0 and idx % 2 == 0:
            flight_path.append({"t": round(t_cursor - 3.4, 2), "elevDeg": 76, "azimDeg": round(-az * 0.28, 1), "dist": 21.0, "lxKm": round(xk * 0.3, 2), "ly": 0.06, "lzKm": round(zk * 0.3, 2), "fov": 33.0, "hold": False})
        elev_mid = 34 if idx % 2 == 0 else 44
        flight_path.append({"t": round(t_cursor - 1.3, 2), "elevDeg": elev_mid + 8, "azimDeg": az - 12, "dist": 14.4, "lxKm": round(xk * 0.85, 2), "ly": 0.12, "lzKm": round(zk * 0.85, 2), "fov": 32.2, "hold": False})
        flight_path.append({"t": round(t_cursor + 1.9, 2), "elevDeg": elev_mid, "azimDeg": az, "dist": 12.6, "lxKm": xk, "ly": 0.14, "lzKm": zk, "fov": 32.0, "hold": False})
        flight_path.append({"t": round(t_cursor + 4.6, 2), "elevDeg": elev_mid + 10, "azimDeg": az + 10, "dist": 14.6, "lxKm": round(xk * 0.78, 2), "ly": 0.10, "lzKm": round(zk * 0.78, 2), "fov": 32.4, "hold": False})
        t_cursor += step_t

    live_start = round(t_cursor - 2.0, 1)
    duration = round(live_start + 6.6, 1)
    flight_path.extend([
        {"t": round(live_start + 0.1, 1), "elevDeg": 60, "azimDeg": 4, "dist": 22.0, "lxKm": 0, "ly": 0.04, "lzKm": 0, "fov": 33.0, "hold": False},
        {"t": round(duration - 2.9, 1), "elevDeg": 89.4, "azimDeg": 0, "dist": 28.0, "lxKm": 0, "ly": 0, "lzKm": 0, "fov": 33.5, "hold": False},
        {"t": duration, "elevDeg": 89.4, "azimDeg": 0, "dist": 28.8, "lxKm": 0, "ly": 0, "lzKm": 0, "fov": 33.5, "hold": True},
    ])

    explore = [{"year": e["year"], "caption": e["caption"], "xKm": to_km(e["lat"], e["lon"])[0], "zKm": to_km(e["lat"], e["lon"])[1], "era": e["era"]} for e in EXPLORE]
    t_span = max(30.0, live_start)
    return {
        "title": "Longueuil · 31H11 (1978–2026)",
        "region": "Montérégie",
        "lat": CENTER_LAT,
        "lon": CENTER_LON,
        "halfKm": HALF_KM,
        "duration": duration,
        "showPlaceSign": False,
        "captionStyle": "holo3d",
        "captionHardCutOut": False,
        "todayLabel": False,
        "liveOverlayStart": live_start,
        "fadeOutSec": 1.8,
        "timelineYears": [1978, 1998, 2014, 2019, 2026],
        "historicalMaps": [
            {"t": 0, "file": "layers/historical/topo_1978.webp", "fadeDur": 0},
            {"t": round(t_span * 0.25, 1), "file": "layers/historical/topo_1998.webp", "fadeDur": 1.9},
            {"t": round(t_span * 0.52, 1), "file": "layers/historical/wayback_2014.webp", "fadeDur": 1.8},
            {"t": round(t_span * 0.76, 1), "file": "layers/historical/wayback_2019.webp", "fadeDur": 1.8},
            {"t": live_start, "file": "layers/historical/esri_modern_topo.webp", "fadeDur": 1.9},
        ],
        "yearKeys": [
            [0, 1978],
            [round(t_span * 0.25 + 1.9, 1), 1998],
            [round(t_span * 0.52 + 1.8, 1), 2014],
            [round(t_span * 0.76 + 1.8, 1), 2019],
            [live_start, 2026],
            [duration, 2026],
        ],
        "historicalEvents": hist_events,
        "explorePlaces": explore,
        "camShots": [],
        "flightPath": flight_path,
    }


def main():
    pid = "longueuil-topo-31h11"
    pdir = PLACES_DIR / pid
    assets = pdir / "assets"
    hist = assets / "layers" / "historical"
    hist.mkdir(parents=True, exist_ok=True)

    tx, ty, px, py = latlon_to_tile_px(CENTER_LAT, CENTER_LON, DEM_ZOOM)
    m_per_px = (2.0 * math.pi * EARTH_R * math.cos(math.radians(CENTER_LAT))) / (256.0 * (2 ** DEM_ZOOM))
    cx, cy = latlon_to_3857(CENTER_LAT, CENTER_LON)
    half_3857 = (HALF_KM * 1000.0) / math.cos(math.radians(CENTER_LAT))
    bbox3857 = [cx - half_3857, cy - half_3857, cx + half_3857, cy + half_3857]

    meta = {
        "lat": CENTER_LAT, "lon": CENTER_LON, "halfKm": HALF_KM,
        "zoom": DEM_ZOOM, "tx": 0, "ty": 0,
        "pinPx": round(256.0 + px, 2), "pinPy": round(256.0 + py, 2),
        "mPerPx": m_per_px, "bbox3857": bbox3857,
    }
    (assets / "meta.json").write_text(json.dumps(meta, indent=2))

    # 1. DEM tiles
    print("Fetching 3x3 Terrarium DEM tiles...")
    for dy in range(3):
        for dx in range(3):
            ttx, tty = tx + dx - 1, ty + dy - 1
            cpath = CACHE_DIR / "terrarium" / f"{DEM_ZOOM}_{ttx}_{tty}.png"
            download_tile(f"https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{DEM_ZOOM}/{ttx}/{tty}.png", cpath)
            (assets / f"terrarium_{dx}_{dy}.png").write_bytes(cpath.read_bytes())

    max_elev, dmin, dmax = compute_preview_dem(assets, meta)
    print(f"DEM range: {dmin}m .. {dmax}m (maxElev={max_elev})")

    # 2. Crop both authentic 1978 & 1998 Quebec 1:20 000 topographic sheets!
    print("Georeferencing uploaded 1978 & 1998 sheets...")
    for scan in SHEET_SCANS:
        crop_georef_sheet(scan, bbox3857, hist / scan["out"])

    # 3. Fetch remote layers (2014, 2019, 2026)
    for layer in REMOTE_LAYERS:
        print(f"Stitching {layer['file']}...")
        stitch_remote_layer(layer, MAP_ZOOM, hist / layer["file"], bbox3857)

    # 4. Preview map = authentic 1978 Quebec topographic sheet!
    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(hist / "topo_1978.webp"),
        "-vf", "scale=512:512:flags=lanczos",
        "-c:v", "libwebp", "-quality", "82",
        str(assets / "preview_map.webp"),
    ], check=True)

    # 5. Story JSON
    (pdir / "story.json").write_text(json.dumps(build_story(), indent=2, ensure_ascii=False))

    # 6. Register as #1 featured entry in places.json
    places_path = ROOT / "places.json"
    data = json.loads(places_path.read_text())
    new_entry = {
        "id": pid,
        "title": "Longueuil · 31H11 (1978–2026)",
        "region": "Montérégie",
        "halfKm": HALF_KM,
        "lat": CENTER_LAT,
        "lon": CENTER_LON,
        "maxElev": max_elev,
        "hasPreview": True,
    }
    data["places"] = [new_entry] + [p for p in data["places"] if p["id"] != pid]
    data["defaultId"] = pid
    places_path.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    print(f"Done! Registered {pid} as #1 featured place ({len(data['places'])} total).")


if __name__ == "__main__":
    main()
