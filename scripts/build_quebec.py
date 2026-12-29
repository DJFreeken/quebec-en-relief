#!/usr/bin/env python3
"""
Parallel batch builder for all Quebec municipalities >= 10,000 inhabitants.
Preserves existing curated sectors and uses a shared tile cache + ThreadPoolExecutor.
"""
import concurrent.futures
import json
import math
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLACES_DIR = ROOT / "places"
CITIES_PATH = Path(__file__).resolve().parent / "quebec_cities.json"
CACHE_DIR = Path("/tmp/mtl_paper_terrain_cache")
CACHE_DIR.mkdir(parents=True, exist_ok=True)

USER_AGENT = "QuebecPaperTerrain/1.0 (+local static viewer)"
EARTH_R = 6378137.0
ORIGIN_SHIFT = 2.0 * math.pi * EARTH_R / 2.0
SLAB_SIZE = 10.0

# Fast, reliable, zero-key map layers (EPSG:3857)
MAP_LAYERS = [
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

# Already-built hand-curated sectors (kept intact at the top of places.json)
CURATED_IDS = [
    "centre-ville-mont-royal",
    "vieux-montreal-expo67",
    "mont-saint-hilaire",
    "mont-bruno",
    "oka-lac-deux-montagnes",
    "riviere-des-prairies-laval",
    "rive-sud-montreal",
    "lachute-argenteuil",
    "grenville-long-sault",
]

EXCLUDE_TITLES = {"Vanier"}  # Merged into Québec City in 2002

file_lock = threading.Lock()
cache_locks = {}
cache_locks_guard = threading.Lock()


def get_cache_lock(key: str):
    with cache_locks_guard:
        lk = cache_locks.get(key)
        if lk is None:
            lk = threading.Lock()
            cache_locks[key] = lk
        return lk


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
    px = (x - tx) * 256.0
    py = (y - ty) * 256.0
    return tx, ty, px, py


def download_tile(url: str, cache_path: Path):
    lk = get_cache_lock(str(cache_path))
    with lk:
        if cache_path.exists() and cache_path.stat().st_size > 200:
            return cache_path
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        last_err = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    data = resp.read()
                    if len(data) > 200:
                        tmp = cache_path.with_suffix(cache_path.suffix + ".tmp")
                        tmp.write_bytes(data)
                        tmp.replace(cache_path)
                        return cache_path
            except Exception as e:
                last_err = e
                time.sleep(0.5 * (attempt + 1))
        raise RuntimeError(f"Failed {url}: {last_err}")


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
                pa = abs(b - c)
                pb = abs(a - c)
                pc = abs(a + b - 2 * c)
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


def compute_preview_dem_and_max_elev(assets_dir: Path, meta: dict):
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
                    canvas[d] = data[s]
                    canvas[d + 1] = data[s + 1]
                    canvas[d + 2] = data[s + 2]

    half_km = meta["halfKm"]
    pin_px = meta["pinPx"]
    pin_py = meta["pinPy"]
    m_per_px = meta["mPerPx"]
    grid = 64
    dem = []
    dem_min = 1e9
    dem_max = -1e9
    for j in range(grid):
        z_km = ((j / (grid - 1)) * 2.0 - 1.0) * half_km
        py = max(0, min(767, round(pin_py + (z_km * 1000.0) / m_per_px)))
        row = []
        for i in range(grid):
            x_km = ((i / (grid - 1)) * 2.0 - 1.0) * half_km
            px = max(0, min(767, round(pin_px + (x_km * 1000.0) / m_per_px)))
            idx = (py * w + px) * 3
            e = max(0.0, (canvas[idx] * 256.0 + canvas[idx + 1] + canvas[idx + 2] / 256.0) - 32768.0)
            row.append(e)
            if e < dem_min:
                dem_min = e
            if e > dem_max:
                dem_max = e
        dem.append(row)

    for _ in range(2):
        sm = [list(r) for r in dem]
        for j in range(1, grid - 1):
            for i in range(1, grid - 1):
                sm[j][i] = (dem[j][i] * 4 + dem[j - 1][i] + dem[j + 1][i] + dem[j][i - 1] + dem[j][i + 1]) / 8.0
        dem = sm

    span_m = max(1.0, dem_max - dem_min)
    h_cap = SLAB_SIZE * 0.135
    max_elev = h_cap * math.tanh(((span_m / (half_km * 2000.0)) * SLAB_SIZE * 5.0) / h_cap)
    pixels = bytearray(grid * grid)
    for j in range(grid):
        for i in range(grid):
            t = max(0.0, min(1.0, (dem[j][i] - dem_min) / span_m))
            pixels[j * grid + i] = int(round((t ** 0.90) * 255.0))
    write_gray_png(assets_dir / "preview_dem.png", grid, grid, bytes(pixels))
    return round(max_elev, 4), round(dem_min, 1), round(dem_max, 1)


def stitch_map_layer(layer_def: dict, z: int, out_path: Path, bbox3857: list):
    minx, miny, maxx, maxy = bbox3857
    world_m = 2.0 * ORIGIN_SHIFT
    tile_m = world_m / (2 ** z)
    n = 2 ** z

    fx0 = (minx + ORIGIN_SHIFT) / tile_m
    fx1 = (maxx + ORIGIN_SHIFT) / tile_m
    fy0 = (ORIGIN_SHIFT - maxy) / tile_m
    fy1 = (ORIGIN_SHIFT - miny) / tile_m

    tx0 = max(0, int(math.floor(fx0)))
    tx1 = min(n - 1, int(math.floor(fx1)))
    ty0 = max(0, int(math.floor(fy0)))
    ty1 = min(n - 1, int(math.floor(fy1)))

    cols = tx1 - tx0 + 1
    rows = ty1 - ty0 + 1
    inputs = []
    layout = []
    layer_key = layer_def["era"]

    for ry, ty in enumerate(range(ty0, ty1 + 1)):
        for rx, tx in enumerate(range(tx0, tx1 + 1)):
            url = layer_def["url"].format(z=z, x=tx, y=ty)
            cpath = CACHE_DIR / layer_key / f"{z}_{tx}_{ty}.{layer_def['ext']}"
            download_tile(url, cpath)
            inputs.extend(["-i", str(cpath)])
            layout.append(f"{rx * 256}_{ry * 256}")

    crop_x = max(0, int(round((fx0 - tx0) * 256.0)))
    crop_y = max(0, int(round((fy0 - ty0) * 256.0)))
    crop_w = max(16, int(round((fx1 - fx0) * 256.0)))
    crop_h = max(16, int(round((fy1 - fy0) * 256.0)))

    total_w, total_h = cols * 256, rows * 256
    if crop_x + crop_w > total_w:
        crop_w = total_w - crop_x
    if crop_y + crop_h > total_h:
        crop_h = total_h - crop_y

    n_inputs = cols * rows
    if n_inputs == 1:
        fc = f"[0:v]crop={crop_w}:{crop_h}:{crop_x}:{crop_y},scale=1536:1536:flags=lanczos[out]"
    else:
        in_labels = "".join(f"[{i}:v]" for i in range(n_inputs))
        layout_str = "|".join(layout)
        fc = (
            f"{in_labels}xstack=inputs={n_inputs}:layout={layout_str}[st];"
            f"[st]crop={crop_w}:{crop_h}:{crop_x}:{crop_y},scale=1536:1536:flags=lanczos[out]"
        )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        *inputs,
        "-filter_complex", fc,
        "-map", "[out]",
        "-c:v", "libwebp", "-quality", "80", "-preset", "photo",
        str(out_path),
    ]
    subprocess.run(cmd, check=True)


def make_preview_map(src_webp: Path, dst_webp: Path):
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(src_webp),
        "-vf", "scale=512:512:flags=lanczos",
        "-c:v", "libwebp", "-quality", "78",
        str(dst_webp),
    ]
    subprocess.run(cmd, check=True)


def build_story(city: dict, half_km: float, dem_min: float, dem_max: float):
    pop_str = f"{city['pop']:,}".replace(",", "\u202f")
    region = city.get("parent") or "Québec"
    span = round(dem_max - dem_min)
    duration = 42.0
    live_start = 34.5

    events = [
        {
            "year": f"{pop_str} hab.",
            "caption": f"{city['title']}, {region}.",
            "xKm": 0.0,
            "zKm": 0.0,
            "panelYawDeg": -24,
            "isAreaWide": False,
            "tStart": 7.5,
            "tEnd": 11.4,
            "highlightWords": [],
            "accentKind": 0,
        },
        {
            "year": f"{round(dem_max)} m",
            "caption": f"Dénivelé local d'environ {span} m.",
            "xKm": round(half_km * 0.12, 2),
            "zKm": round(-half_km * 0.10, 2),
            "panelYawDeg": 28,
            "isAreaWide": False,
            "tStart": 19.5,
            "tEnd": 23.4,
            "highlightWords": [],
            "accentKind": 0,
        },
    ]

    flight_path = [
        {"t": 0.0, "elevDeg": 89.4, "azimDeg": 0, "dist": 26.8, "lxKm": 0, "ly": 0, "lzKm": 0, "fov": 33.5, "hold": True},
        {"t": 3.0, "elevDeg": 50, "azimDeg": -10, "dist": 16.5, "lxKm": 0, "ly": 0.08, "lzKm": 0, "fov": 32.4, "hold": False},
        {"t": 9.4, "elevDeg": 36, "azimDeg": -24, "dist": 13.5, "lxKm": 0, "ly": 0.12, "lzKm": 0, "fov": 32.0, "hold": False},
        {"t": 15.0, "elevDeg": 68, "azimDeg": 8, "dist": 20.5, "lxKm": 0, "ly": 0.06, "lzKm": 0, "fov": 33.0, "hold": False},
        {"t": 21.4, "elevDeg": 40, "azimDeg": 28, "dist": 14.0, "lxKm": round(half_km * 0.12, 2), "ly": 0.12, "lzKm": round(-half_km * 0.10, 2), "fov": 32.0, "hold": False},
        {"t": 28.5, "elevDeg": 56, "azimDeg": -12, "dist": 18.0, "lxKm": 0, "ly": 0.06, "lzKm": 0, "fov": 32.6, "hold": False},
        {"t": 34.6, "elevDeg": 62, "azimDeg": 4, "dist": 22.0, "lxKm": 0, "ly": 0.04, "lzKm": 0, "fov": 33.0, "hold": False},
        {"t": 39.2, "elevDeg": 89.4, "azimDeg": 0, "dist": 28.0, "lxKm": 0, "ly": 0, "lzKm": 0, "fov": 33.5, "hold": False},
        {"t": duration, "elevDeg": 89.4, "azimDeg": 0, "dist": 28.8, "lxKm": 0, "ly": 0, "lzKm": 0, "fov": 33.5, "hold": True},
    ]

    return {
        "title": city["title"],
        "region": region,
        "population": city["pop"],
        "lat": city["lat"],
        "lon": city["lon"],
        "halfKm": half_km,
        "duration": duration,
        "showPlaceSign": False,
        "captionStyle": "holo3d",
        "captionHardCutOut": False,
        "todayLabel": False,
        "liveOverlayStart": live_start,
        "fadeOutSec": 1.8,
        "timelineYears": [2014, 2019, 2026],
        "historicalMaps": [
            {"t": 0, "file": "layers/historical/wayback_2014.webp", "fadeDur": 0},
            {"t": 14.2, "file": "layers/historical/wayback_2019.webp", "fadeDur": 1.8},
            {"t": live_start, "file": "layers/historical/esri_modern_topo.webp", "fadeDur": 1.9},
        ],
        "yearKeys": [
            [0, 2014],
            [16.0, 2019],
            [live_start, 2026],
            [duration, 2026],
        ],
        "historicalEvents": events,
        "explorePlaces": [
            {
                "year": f"{pop_str} hab.",
                "caption": f"{city['title']} — {region}.",
                "xKm": 0.0,
                "zKm": 0.0,
                "era": "2026",
            }
        ],
        "camShots": [],
        "flightPath": flight_path,
    }


def build_city(city: dict):
    cid = city["id"]
    pdir = PLACES_DIR / cid
    assets = pdir / "assets"
    hist_dir = assets / "layers" / "historical"

    # Skip if already built completely
    if (assets / "preview_map.webp").exists() and (assets / "preview_dem.png").exists() and (pdir / "story.json").exists():
        meta = json.loads((assets / "meta.json").read_text())
        story = json.loads((pdir / "story.json").read_text())
        return {
            "id": cid,
            "title": city["title"],
            "region": city.get("parent") or "Québec",
            "population": city["pop"],
            "halfKm": meta["halfKm"],
            "lat": city["lat"],
            "lon": city["lon"],
            "maxElev": None,  # filled from existing places.json if present
            "hasPreview": True,
            "skipped": True,
        }

    hist_dir.mkdir(parents=True, exist_ok=True)
    lat, lon = city["lat"], city["lon"]
    half_km = 7.5 if city["pop"] >= 100000 else 5.0
    dem_z = 12
    map_z = 12 if half_km >= 7.5 else 13

    tx, ty, px, py = latlon_to_tile_px(lat, lon, dem_z)
    m_per_px = (2.0 * math.pi * EARTH_R * math.cos(math.radians(lat))) / (256.0 * (2 ** dem_z))
    cx, cy = latlon_to_3857(lat, lon)
    half_3857 = (half_km * 1000.0) / math.cos(math.radians(lat))
    bbox3857 = [cx - half_3857, cy - half_3857, cx + half_3857, cy + half_3857]

    meta = {
        "lat": lat,
        "lon": lon,
        "halfKm": half_km,
        "zoom": dem_z,
        "tx": 0,
        "ty": 0,
        "pinPx": round(256.0 + px, 2),
        "pinPy": round(256.0 + py, 2),
        "mPerPx": m_per_px,
        "bbox3857": bbox3857,
    }
    (assets / "meta.json").write_text(json.dumps(meta, indent=2))

    # 1. Fetch 3x3 AWS Terrarium DEM tiles
    for dy in range(3):
        for dx in range(3):
            ttx = tx + dx - 1
            tty = ty + dy - 1
            url = f"https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{dem_z}/{ttx}/{tty}.png"
            cpath = CACHE_DIR / "terrarium" / f"{dem_z}_{ttx}_{tty}.png"
            download_tile(url, cpath)
            (assets / f"terrarium_{dx}_{dy}.png").write_bytes(cpath.read_bytes())

    max_elev, dem_min, dem_max = compute_preview_dem_and_max_elev(assets, meta)

    # 2. Fetch & stitch 3 map layers (fast, reliable, zero throttling)
    for layer in MAP_LAYERS:
        stitch_map_layer(layer, map_z, hist_dir / layer["file"], bbox3857)

    # 3. Preview map
    make_preview_map(hist_dir / "esri_modern_topo.webp", assets / "preview_map.webp")

    # 4. Story JSON
    story = build_story(city, half_km, dem_min, dem_max)
    (pdir / "story.json").write_text(json.dumps(story, indent=2, ensure_ascii=False))

    return {
        "id": cid,
        "title": city["title"],
        "region": city.get("parent") or "Québec",
        "population": city["pop"],
        "halfKm": half_km,
        "lat": lat,
        "lon": lon,
        "maxElev": max_elev,
        "hasPreview": True,
        "skipped": False,
    }


def save_places_json(curated_entries: list, city_entries_map: dict, ordered_cities: list):
    places = list(curated_entries)
    seen = {p["id"] for p in places}
    for c in ordered_cities:
        entry = city_entries_map.get(c["id"])
        if entry and entry["id"] not in seen:
            places.append({k: v for k, v in entry.items() if k != "skipped"})
            seen.add(entry["id"])
    out = {
        "defaultId": "centre-ville-mont-royal",
        "places": places,
    }
    (ROOT / "places.json").write_text(json.dumps(out, indent=2, ensure_ascii=False))


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()
    workers = args.workers
    limit = args.limit

    raw_cities = json.loads(CITIES_PATH.read_text())
    cities = [c for c in raw_cities if c["title"] not in EXCLUDE_TITLES]
    if limit:
        cities = cities[:limit]

    # Load existing curated entries from places.json
    places_path = ROOT / "places.json"
    existing_map = {}
    if places_path.exists():
        old = json.loads(places_path.read_text())
        for item in old.get("places", []):
            existing_map[item["id"]] = item

    curated_entries = []
    for cid in CURATED_IDS:
        if cid in existing_map:
            e = dict(existing_map[cid])
            e.setdefault("region", "Grand Montréal & Argenteuil")
            curated_entries.append(e)

    # Also skip cities whose slug matches a curated sector's core title?
    # Keep Montréal/Longueuil/Laval as distinct full-municipality tiles or skip exact dupes.
    print(f"Building {len(cities)} Quebec municipalities (workers={workers})...", flush=True)
    t0 = time.time()
    city_entries_map = {}
    done_count = 0
    errors = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        fut_map = {ex.submit(build_city, c): c for c in cities}
        for fut in concurrent.futures.as_completed(fut_map):
            c = fut_map[fut]
            done_count += 1
            try:
                entry = fut.result()
                if entry.get("maxElev") is None and c["id"] in existing_map:
                    entry["maxElev"] = existing_map[c["id"]].get("maxElev", 0.5)
                elif entry.get("maxElev") is None:
                    entry["maxElev"] = 0.5
                city_entries_map[c["id"]] = entry
                tag = "SKIP" if entry.get("skipped") else "OK  "
                print(f"[{done_count:3d}/{len(cities)}] {tag} {c['title']} ({c['pop']:,}) -> maxElev={entry['maxElev']}", flush=True)
                if done_count % 10 == 0:
                    with file_lock:
                        save_places_json(curated_entries, city_entries_map, cities)
            except Exception as e:
                errors.append((c["title"], str(e)))
                print(f"[{done_count:3d}/{len(cities)}] ERR  {c['title']}: {e}", flush=True)

    save_places_json(curated_entries, city_entries_map, cities)
    dt = time.time() - t0
    print(f"\nFinished {len(city_entries_map)}/{len(cities)} cities in {dt:.1f}s (errors={len(errors)})", flush=True)
    if errors:
        for title, err in errors:
            print(f"  ERROR {title}: {err}", flush=True)


if __name__ == "__main__":
    main()
