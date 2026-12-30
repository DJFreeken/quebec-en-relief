#!/usr/bin/env python3
"""
Seamless multi-sheet CanMatrix2 1:50,000 mosaic builder for ALL cities whose
square bbox3857 crosses 2 or 4 NTS sheet borders (fixing the 60 clipped/stretched crops!).

Zero external Python packages required (uses stdlib + ffmpeg).
"""
import argparse
import json
import math
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from add_canmatrix_all import (
    CACHE_DIR,
    ORIGIN_SHIFT,
    PLACES_DIR,
    PLACES_JSON,
    detect_neatline,
    download_sheet,
    latlon_to_3857,
    latlon_to_nts50,
)

OUT_SIZE = 1536


def m_to_latlon(mx: float, my: float):
    lon = (mx / ORIGIN_SHIFT) * 180.0
    lat = (my / ORIGIN_SHIFT) * 180.0
    lat = 180.0 / math.pi * (2.0 * math.atan(math.exp(lat * math.pi / 180.0)) - math.pi / 2.0)
    return lat, lon


def intersecting_sheets(bbox3857: list):
    minx, miny, maxx, maxy = bbox3857
    south, west = m_to_latlon(minx, miny)
    north, east = m_to_latlon(maxx, maxy)
    # Sample 3x3 grid across bbox to catch every intersecting NTS 50k sheet (max 2x2)
    sheets = {}
    for fy in (0.001, 0.5, 0.999):
        for fx in (0.001, 0.5, 0.999):
            la = south + (north - south) * fy
            lo = west + (east - west) * fx
            code, block_str, letter, bounds = latlon_to_nts50(la, lo)
            sheets[code] = (block_str, letter, bounds)
    return sheets


def build_city_mosaic(place: dict, sheet_info_cache: dict):
    pid = place["id"]
    pdir = PLACES_DIR / pid
    meta_path = pdir / "assets" / "meta.json"
    if not meta_path.exists():
        return False
    meta = json.loads(meta_path.read_text())
    bbox = meta["bbox3857"]
    minx, miny, maxx, maxy = bbox
    bw = maxx - minx
    bh = maxy - miny

    sheets = intersecting_sheets(bbox)
    pieces = []
    # Base fallback: esri_modern_topo.webp (covers any missing US/ocean border sheet without stretching!)
    esri_path = pdir / "assets" / "layers" / "historical" / "esri_modern_topo.webp"

    for code, (block_str, letter, (sw, se, ss, sn)) in sorted(sheets.items()):
        s_minx, s_miny = latlon_to_3857(ss, sw)
        s_maxx, s_maxy = latlon_to_3857(sn, se)
        ix0, ix1 = max(minx, s_minx), min(maxx, s_maxx)
        iy0, iy1 = max(miny, s_miny), min(maxy, s_maxy)
        if ix1 <= ix0 or iy1 <= iy0:
            continue
        if code not in sheet_info_cache:
            try:
                tif_path, year = download_sheet(code, block_str, letter)
                neatline = detect_neatline(tif_path)
                sheet_info_cache[code] = (tif_path, year, neatline)
            except Exception as e:
                print(f"    [WARN] sheet {code.upper()} unavailable: {e}", flush=True)
                sheet_info_cache[code] = None
        info = sheet_info_cache[code]
        if info is None:
            continue
        tif_path, year, (tl_x, tl_y, br_x, br_y, tw, th) = info
        # Trim inside the outer graduated frame border (outer black tick frame -> actual map edge)
        ow, oh = br_x - tl_x, br_y - tl_y
        tl_x = int(round(tl_x + 0.0165 * ow))
        tl_y = int(round(tl_y + 0.0210 * oh))
        br_x = int(round(br_x - 0.0170 * ow))
        br_y = int(round(br_y - 0.0218 * oh))
        cw_full, ch_full = br_x - tl_x, br_y - tl_y

        sx0 = tl_x + ((ix0 - s_minx) / (s_maxx - s_minx)) * cw_full
        sx1 = tl_x + ((ix1 - s_minx) / (s_maxx - s_minx)) * cw_full
        sy0 = tl_y + ((s_maxy - iy1) / (s_maxy - s_miny)) * ch_full
        sy1 = tl_y + ((s_maxy - iy0) / (s_maxy - s_miny)) * ch_full

        scx, scy = int(round(sx0)), int(round(sy0))
        scw, sch = max(4, int(round(sx1 - sx0))), max(4, int(round(sy1 - sy0)))

        dx = int(round(((ix0 - minx) / bw) * OUT_SIZE))
        dy = int(round(((maxy - iy1) / bh) * OUT_SIZE))
        dw = max(4, int(round(((ix1 - ix0) / bw) * OUT_SIZE)))
        dh = max(4, int(round(((iy1 - iy0) / bh) * OUT_SIZE)))
        # Clamp to canvas
        dw = min(OUT_SIZE - dx, dw)
        dh = min(OUT_SIZE - dy, dh)
        pieces.append((tif_path, scw, sch, scx, scy, dw, dh, dx, dy))

    if not pieces:
        return False

    out_webp = pdir / "assets" / "layers" / "historical" / "canmatrix_2008.webp"
    inputs = ["-i", str(esri_path)] if esri_path.exists() else []
    if esri_path.exists():
        fc_parts = [f"[0:v]scale={OUT_SIZE}:{OUT_SIZE}:flags=lanczos[base0]"]
    else:
        inputs = ["-f", "lavfi", "-i", f"color=c=#F2EFE9:s={OUT_SIZE}x{OUT_SIZE}:d=1"]
        fc_parts = ["[0:v]null[base0]"]

    prev = "base0"
    for i, (tif_path, scw, sch, scx, scy, dw, dh, dx, dy) in enumerate(pieces, 1):
        inputs.extend(["-i", str(tif_path)])
        fc_parts.append(f"[{i}:v]crop={scw}:{sch}:{scx}:{scy},scale={dw}:{dh}:flags=lanczos[p{i}]")
        nxt = f"base{i}"
        fc_parts.append(f"[{prev}][p{i}]overlay={dx}:{dy}[{nxt}]")
        prev = nxt

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        *inputs,
        "-filter_complex", ";".join(fc_parts),
        "-map", f"[{prev}]",
        "-frames:v", "1",
        "-c:v", "libwebp", "-quality", "82", "-preset", "photo",
        str(out_webp),
    ]
    subprocess.run(cmd, check=True)

    # Refresh gallery preview for non-Longueuil-31H11 tiles
    if pid != "longueuil-topo-31h11":
        subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(out_webp),
            "-vf", "scale=512:512:flags=lanczos",
            "-c:v", "libwebp", "-quality", "80",
            str(pdir / "assets" / "preview_map.webp"),
        ], check=True)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", nargs="*", help="Only fix these place IDs")
    args = ap.parse_args()

    places = json.loads(PLACES_JSON.read_text())["places"]
    targets = []
    for p in places:
        if args.ids:
            if p["id"] in args.ids:
                targets.append(p)
            continue
        meta = json.loads((PLACES_DIR / p["id"] / "assets" / "meta.json").read_text())
        if len(intersecting_sheets(meta["bbox3857"])) >= 2:
            targets.append(p)

    print(f"Rebuilding seamless CanMatrix2 mosaics for {len(targets)} multi-sheet cities...", flush=True)
    sheet_cache = {}
    ok = 0
    for idx, p in enumerate(targets, 1):
        print(f"[{idx}/{len(targets)}] {p['id']} ({', '.join(s.upper() for s in sorted(intersecting_sheets(json.loads((PLACES_DIR / p['id'] / 'assets' / 'meta.json').read_text())['bbox3857'])) )})", flush=True)
        try:
            if build_city_mosaic(p, sheet_cache):
                ok += 1
        except Exception as e:
            print(f"  ERR {p['id']}: {e}", flush=True)
    print(f"\nDone! Rebuilt {ok}/{len(targets)} seamless mosaics.", flush=True)


if __name__ == "__main__":
    main()
