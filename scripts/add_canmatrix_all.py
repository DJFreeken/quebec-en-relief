#!/usr/bin/env python3
"""
Download official NRCan CanMatrix2 1:50,000 scanned topographic GeoTIFFs
for ALL 120 Quebec municipalities in `places.json`, crop each city's exact
EPSG:3857 square footprint, and add the authentic paper topographic layer
to every city's `story.json` timeline!

Zero external Python packages required (uses stdlib + curl + unzip + ffmpeg).
"""
import argparse
import json
import math
import re
import subprocess
import time
import urllib.request
import zipfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLACES_DIR = ROOT / "places"
PLACES_JSON = ROOT / "places.json"
CACHE_DIR = Path("/tmp/canmatrix_cache")
CACHE_DIR.mkdir(parents=True, exist_ok=True)

BASE_URL = "https://ftp.maps.canada.ca/pub/nrcan_rncan/raster/canmatrix2/50k_tif"
EARTH_R = 6378137.0
ORIGIN_SHIFT = 2.0 * math.pi * EARTH_R / 2.0

# NTS 1:250,000 letter grid (4x4, rows bottom-to-top, serpentine!)
LETTER_GRID = [
    ["d", "c", "b", "a"],  # south row (0)
    ["e", "f", "g", "h"],  # row 1
    ["l", "k", "j", "i"],  # row 2
    ["m", "n", "o", "p"],  # north row (3)
]

# NTS 1:50,000 number grid (4x4 inside each letter block, rows bottom-to-top, serpentine!)
NUM_GRID = [
    [4, 3, 2, 1],     # south row (0)
    [5, 6, 7, 8],     # row 1
    [12, 11, 10, 9],  # row 2
    [13, 14, 15, 16], # north row (3)
]


def latlon_to_nts50(lat: float, lon: float):
    """
    Convert WGS84 (lat, lon) in southern Quebec (lat 44..60, lon -80..-56)
    to official NTS 1:50,000 sheet code + exact (west, east, south, north) bounds.
    """
    # 1:1,000,000 block (4° lat x 8° lon)
    row_1m = int(math.floor((lat - 40.0) / 4.0))  # 1 -> 44..48, 2 -> 48..52, 3 -> 52..56
    col_1m = int(math.floor((-lon - 48.0) / 8.0)) # 0 -> -56..-48, 1 -> -64..-56, 2 -> -72..-64, 3 -> -80..-72
    block_num = row_1m * 10 + col_1m              # e.g. row=1, col=3 -> 13 (wait: NTS 031 = 44..48, -80..-72!)
    # Standard NTS numbering:
    # row 1 (44-48N): col 0 (56-48W)=001? Actually: 011=44-48,-64..-56; 021=44-48,-72..-64; 031=44-48,-80..-72
    block_num = (col_1m) * 10 + row_1m            # col=3,row=1 -> 31; col=2,row=1 -> 21; col=2,row=2 -> 22; col=3,row=2 -> 32!
    block_str = f"{block_num:03d}"

    south_1m = 40.0 + row_1m * 4.0
    east_1m = -(48.0 + col_1m * 8.0)

    # 1:250,000 letter (1° lat x 2° lon)
    l_row = int(math.floor((lat - south_1m) / 1.0))
    l_col = int(math.floor((east_1m - lon) / 2.0))
    l_row = max(0, min(3, l_row))
    l_col = max(0, min(3, l_col))
    # LETTER_GRID columns are west-to-east? No, NTS 'a' is SE (eastmost), 'd' is SW (westmost)!
    letter = LETTER_GRID[l_row][3 - l_col]
    south_250 = south_1m + l_row * 1.0
    east_250 = east_1m - l_col * 2.0

    # 1:50,000 number (0.25° lat x 0.5° lon)
    n_row = int(math.floor((lat - south_250) / 0.25))
    n_col = int(math.floor((east_250 - lon) / 0.5))
    n_row = max(0, min(3, n_row))
    n_col = max(0, min(3, n_col))
    num = NUM_GRID[n_row][3 - n_col]
    south_50 = south_250 + n_row * 0.25
    north_50 = south_50 + 0.25
    east_50 = east_250 - n_col * 0.5
    west_50 = east_50 - 0.5

    code = f"{block_str}{letter}{num:02d}"
    return code, block_str, letter, (west_50, east_50, south_50, north_50)


def latlon_to_3857(lat: float, lon: float):
    mx = lon * ORIGIN_SHIFT / 180.0
    my = math.log(math.tan((90.0 + lat) * math.pi / 360.0)) / (math.pi / 180.0)
    my = my * ORIGIN_SHIFT / 180.0
    return mx, my


def probe_size(path: Path):
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height", "-of", "csv=p=0", str(path)
    ]).decode().strip()
    w, h = out.split(",")
    return int(w), int(h)


def detect_neatline(tif_path: Path):
    """
    Detect the exact outer black neatline of a CanMatrix2 1:50,000 GeoTIFF
    by scanning a fast 1/8th-scale grayscale version in pure Python.
    """
    w, h = probe_size(tif_path)
    sw, sh = 1364, int(round(1364 * h / w))
    raw = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(tif_path),
        "-vf", f"scale={sw}:{sh}",
        "-f", "rawvideo", "-pix_fmt", "gray", "-"
    ])

    def ravg(y):
        x0, x1 = int(sw * 0.12), int(sw * 0.72)
        return sum(raw[y * sw + x] for x in range(x0, x1)) / (x1 - x0)

    def cavg(x):
        y0, y1 = int(sh * 0.12), int(sh * 0.78)
        return sum(raw[y * sw + x] for y in range(y0, y1)) / (y1 - y0)

    # Top/bottom neatline are crisp dark horizontal lines
    top_s = min(range(10, int(sh * 0.12)), key=ravg)
    bot_s = min(range(int(sh * 0.80), sh - 10), key=ravg)
    # Left/right neatline are crisp dark vertical lines (legend sits on the right ~12-16%!)
    left_s = min(range(5, int(sw * 0.08)), key=cavg)
    right_s = min(range(int(sw * 0.76), int(sw * 0.92)), key=cavg)

    # Convert back to full TIFF pixel coords
    sx, sy = w / sw, h / sh
    return (
        int(round(left_s * sx)),
        int(round(top_s * sy)),
        int(round(right_s * sx)),
        int(round(bot_s * sy)),
        w, h,
    )


def download_sheet(code: str, block_str: str, letter: str):
    """Download + unzip CanMatrix2 1:50k zip into cache, returning (tif_path, year)."""
    sdir = CACHE_DIR / code
    tifs = list(sdir.glob("*.tif")) if sdir.exists() else []
    if tifs:
        year = extract_year(sdir)
        return tifs[0], year

    url = f"{BASE_URL}/{block_str}/{letter}/canmatrix2_{code}_tif.zip"
    sdir.mkdir(parents=True, exist_ok=True)
    zpath = sdir / f"{code}.zip"
    req = urllib.request.Request(url, headers={"User-Agent": "QuebecPaperTerrain/1.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                zpath.write_bytes(resp.read())
            break
        except Exception as e:
            if attempt == 2:
                raise RuntimeError(f"Failed {url}: {e}")
            time.sleep(1.0)

    with zipfile.ZipFile(zpath, "r") as zf:
        zf.extractall(sdir)
    zpath.unlink(missing_ok=True)

    tifs = list(sdir.glob("*.tif"))
    if not tifs:
        raise RuntimeError(f"No .tif inside {code}.zip")
    year = extract_year(sdir)
    return tifs[0], year


def extract_year(sdir: Path):
    xmls = list(sdir.glob("*.xml"))
    if xmls:
        txt = xmls[0].read_text(errors="ignore")
        m = re.search(r"<gco:Date>(\d{4})-\d{2}-\d{2}</gco:Date>", txt)
        if m:
            y = int(m.group(1))
            if 1940 <= y <= 2020:
                return y
    return 2005


def crop_city_from_sheet(tif_path: Path, neatline: tuple, sheet_bounds: tuple, bbox3857: list, out_webp: Path):
    tl_x, tl_y, br_x, br_y, tw, th = neatline
    sw, sh = br_x - tl_x, br_y - tl_y
    west, east, south, north = sheet_bounds

    s_minx, s_miny = latlon_to_3857(south, west)
    s_maxx, s_maxy = latlon_to_3857(north, east)
    minx, miny, maxx, maxy = bbox3857

    x0 = tl_x + ((minx - s_minx) / (s_maxx - s_minx)) * sw
    x1 = tl_x + ((maxx - s_minx) / (s_maxx - s_minx)) * sw
    y0 = tl_y + ((s_maxy - maxy) / (s_maxy - s_miny)) * sh
    y1 = tl_y + ((s_maxy - miny) / (s_maxy - s_miny)) * sh

    # Clamp inside neatline
    cx0 = max(tl_x, min(br_x - 16, int(round(x0))))
    cy0 = max(tl_y, min(br_y - 16, int(round(y0))))
    cx1 = max(cx0 + 16, min(br_x, int(round(x1))))
    cy1 = max(cy0 + 16, min(br_y, int(round(y1))))
    cw, ch = cx1 - cx0, cy1 - cy0

    out_webp.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(tif_path),
        "-vf", f"crop={cw}:{ch}:{cx0}:{cy0},scale=1536:1536:flags=lanczos",
        "-c:v", "libwebp", "-quality", "82", "-preset", "photo",
        str(out_webp),
    ], check=True)


def update_story_json(pdir: Path, rel_file: str, year: int):
    spath = pdir / "story.json"
    if not spath.exists():
        return
    story = json.loads(spath.read_text())

    # Skip if already contains a canmatrix layer
    if any("canmatrix_" in m.get("file", "") for m in story.get("historicalMaps", [])):
        return

    maps = list(story.get("historicalMaps", []))
    years = sorted(set(story.get("timelineYears", []) + [year]))

    # Insert chronologically by extracting year from filename
    def map_yr(m):
        f = m.get("file", "")
        if "modern" in f:
            return 2026
        mm = re.search(r"(\d{4})", f)
        return int(mm.group(1)) if mm else 2026

    maps.append({"t": 0.0, "file": rel_file, "fadeDur": 1.8})
    maps.sort(key=map_yr)

    # Re-space crossfade timestamps cleanly across [0, liveOverlayStart]
    live_start = story.get("liveOverlayStart", max(20.0, story.get("duration", 42.0) - 7.5))
    n = len(maps)
    year_keys = []
    for i, m in enumerate(maps):
        if i == 0:
            m["t"] = 0
            m["fadeDur"] = 0
            year_keys.append([0, map_yr(m)])
        elif i == n - 1:
            m["t"] = live_start
            m["fadeDur"] = 1.9
            year_keys.append([live_start, map_yr(m)])
        else:
            t_val = round((live_start * i) / (n - 1), 1)
            m["t"] = t_val
            m["fadeDur"] = 1.8
            year_keys.append([round(t_val + 1.8, 1), map_yr(m)])
    year_keys.append([story.get("duration", live_start + 6.6), map_yr(maps[-1])])

    story["historicalMaps"] = maps
    story["timelineYears"] = years
    story["yearKeys"] = year_keys
    spath.write_text(json.dumps(story, indent=2, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sheets", nargs="*", help="Only process these NTS codes (e.g. 031h12 021l14)")
    ap.add_argument("--limit-sheets", type=int, default=None)
    ap.add_argument("--keep-cache", action="store_true")
    args = ap.parse_args()

    places = json.loads(PLACES_JSON.read_text())["places"]
    by_sheet = defaultdict(list)
    sheet_meta = {}
    for p in places:
        code, block_str, letter, bounds = latlon_to_nts50(p["lat"], p["lon"])
        by_sheet[code].append(p)
        sheet_meta[code] = (block_str, letter, bounds)

    codes = sorted(by_sheet.keys(), key=lambda c: -len(by_sheet[c]))
    if args.sheets:
        wanted = {s.lower() for s in args.sheets}
        codes = [c for c in codes if c in wanted]
    if args.limit_sheets:
        codes = codes[:args.limit_sheets]

    print(f"Mapping {sum(len(by_sheet[c]) for c in codes)} places across {len(codes)} CanMatrix2 1:50k sheets", flush=True)
    ok_cities = 0
    errors = []

    for idx, code in enumerate(codes, 1):
        block_str, letter, bounds = sheet_meta[code]
        plist = by_sheet[code]
        print(f"\n[{idx}/{len(codes)}] Sheet {code.upper()} ({len(plist)} cities: {', '.join(p['id'] for p in plist[:5])}{'...' if len(plist) > 5 else ''})", flush=True)
        try:
            tif_path, year = download_sheet(code, block_str, letter)
            neatline = detect_neatline(tif_path)
            print(f"  year={year}, neatline=({neatline[0]},{neatline[1]})..({neatline[2]},{neatline[3]}) of {neatline[4]}x{neatline[5]}", flush=True)
            for p in plist:
                pdir = PLACES_DIR / p["id"]
                meta_path = pdir / "assets" / "meta.json"
                if not meta_path.exists():
                    continue
                meta = json.loads(meta_path.read_text())
                out_name = f"canmatrix_{year}.webp"
                out_webp = pdir / "assets" / "layers" / "historical" / out_name
                crop_city_from_sheet(tif_path, neatline, bounds, meta["bbox3857"], out_webp)
                update_story_json(pdir, f"layers/historical/{out_name}", year)
                # Use the authentic CanMatrix topographic sheet as gallery preview for non-curated cities!
                if p["id"] != "longueuil-topo-31h11":
                    subprocess.run([
                        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                        "-i", str(out_webp),
                        "-vf", "scale=512:512:flags=lanczos",
                        "-c:v", "libwebp", "-quality", "80",
                        str(pdir / "assets" / "preview_map.webp"),
                    ], check=True)
                ok_cities += 1
            if not args.keep_cache:
                tif_path.unlink(missing_ok=True)
        except Exception as e:
            errors.append((code, str(e)))
            print(f"  ERR {code}: {e}", flush=True)

    print(f"\nDone! Added CanMatrix2 1:50k topo layer to {ok_cities} cities (errors={len(errors)})", flush=True)
    for code, err in errors:
        print(f"  ERROR {code}: {err}", flush=True)


if __name__ == "__main__":
    main()
