#!/usr/bin/env python3
"""Build Delilah's avatar rig from the viseme + expression reference sheets.

Output (assets/avatar/rig/):
  base.png            neutral face (viseme 22), clean alpha, faded shoulders
  expr_<key>.png      21 expressions aligned to the base face geometry
  mouth_<NN>.png      44 mouth-only patches (feathered alpha) aligned to the base
  depth.png           synthetic depth map for 2.5D parallax + lighting
  rig.json            canvas size, mouth box, eye boxes

Usage:
  .venv/bin/python tools/build_avatar_rig.py VISEME_SHEET.jpg EXPRESSION_SHEET.jpg
"""
import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "avatar" / "rig"
CANVAS = 256

V_YS = [(91, 169), (214, 291), (337, 415), (448, 526)]
V_XS = [(38, 118), (125, 205), (212, 292), (299, 378), (385, 465), (472, 552),
        (559, 639), (646, 726), (733, 812), (819, 899), (906, 986)]
E_YS = [(80, 193), (245, 357), (409, 521)]
E_XS = [(49, 153), (185, 290), (322, 427), (459, 564), (595, 701), (733, 838), (870, 975)]
EXPR_KEYS = [
    "happy", "sad", "fearful", "angry", "surprised", "disgusted", "happily_surprised",
    "happily_disgusted", "sadly_fearful", "sadly_angry", "sadly_surprised", "sadly_disgusted",
    "fearfully_angry", "fearfully_surprised", "fearfully_disgusted", "angrily_surprised",
    "angrily_disgusted", "disgustedly_surprised", "appalled", "hatred", "awed",
]
BASE_ID = 22
INSET = 3  # trim grey cell frame lines


def detect_grid(img: np.ndarray, n_rows: int, n_cols: int):
    """Find portrait cell boxes by dark-pixel density (fallback when sheet layout differs)."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    h, w = g.shape
    dark = g < 160
    y0 = int(h * 0.12)

    def bands(profile, offset, min_len, thr):
        out, start = [], None
        for i, v in enumerate(profile):
            if v > thr and start is None:
                start = i
            elif v <= thr and start is not None:
                if i - start > min_len:
                    out.append((start + offset, i + offset))
                start = None
        if start is not None and len(profile) - start > min_len:
            out.append((start + offset, len(profile) + offset))
        return out

    ys = bands(dark[y0:].mean(axis=1), y0, int(h * 0.08), 0.12)
    if len(ys) != n_rows:
        return None
    xs = bands(dark[ys[0][0]:ys[0][1]].mean(axis=0), 0, int(w * 0.05), 0.08)
    if len(xs) != n_cols:
        return None
    return ys, xs


def cell_to_canvas(sheet: np.ndarray, y0, y1, x0, x1) -> np.ndarray:
    crop = sheet[y0 + INSET:y1 - INSET, x0 + INSET:x1 - INSET]
    h, w = crop.shape[:2]
    scale = CANVAS / h
    nw = int(round(w * scale))
    up = cv2.resize(crop, (nw, CANVAS), interpolation=cv2.INTER_CUBIC)
    if nw >= CANVAS:
        ox = (nw - CANVAS) // 2
        return up[:, ox:ox + CANVAS].copy()
    pad = np.full((CANVAS, CANVAS, 3), up[0, 0], np.uint8)
    ox = (CANVAS - nw) // 2
    pad[:, ox:ox + nw] = up
    return pad


def cutout_alpha(bgr: np.ndarray) -> np.ndarray:
    """Alpha matte via border-seeded background flood + GrabCut refinement."""
    h, w = bgr.shape[:2]
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    border = np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]])
    bright = border[border[:, 0] > 180]
    bg_col = np.median(bright if len(bright) > 10 else border, axis=0)
    dist = np.linalg.norm(lab - bg_col, axis=2)
    cand = (dist < 18).astype(np.uint8)
    # keep only background connected to the image border
    n, lbl = cv2.connectedComponents(cand, connectivity=4)
    edge_ids = set(np.unique(np.concatenate([lbl[0], lbl[-1], lbl[:, 0], lbl[:, -1]]))) - {0}
    bg = np.isin(lbl, list(edge_ids)) & (cand > 0)

    gc = np.full((h, w), cv2.GC_PR_FGD, np.uint8)
    gc[bg] = cv2.GC_BGD
    gc[dist < 9] = np.where(bg[dist < 9], cv2.GC_BGD, cv2.GC_PR_FGD)
    cy, cx = int(h * 0.52), w // 2
    cv2.ellipse(gc, (cx, cy), (int(w * 0.18), int(h * 0.24)), 0, 0, 360, cv2.GC_FGD, -1)
    bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    try:
        cv2.grabCut(bgr, gc, None, bgd, fgd, 4, cv2.GC_INIT_WITH_MASK)
        fg = ((gc == cv2.GC_FGD) | (gc == cv2.GC_PR_FGD)).astype(np.uint8)
    except cv2.error:
        fg = (~bg).astype(np.uint8)
    # largest component + fill holes
    n, lbl, stats, _ = cv2.connectedComponentsWithStats(fg, connectivity=8)
    if n > 1:
        keep = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        fg = (lbl == keep).astype(np.uint8)
    inv = (1 - fg).astype(np.uint8)
    n, lbl = cv2.connectedComponents(inv, connectivity=4)
    edge_ids = set(np.unique(np.concatenate([lbl[0], lbl[-1], lbl[:, 0], lbl[:, -1]])))
    holes = ~np.isin(lbl, list(edge_ids))
    fg[holes] = 1
    alpha = cv2.GaussianBlur(fg.astype(np.float32), (0, 0), 0.9)
    return np.clip(alpha * 255, 0, 255).astype(np.uint8)


def shoulder_fade(alpha: np.ndarray, start=0.80) -> np.ndarray:
    h = alpha.shape[0]
    ramp = np.ones(h, np.float32)
    s = int(h * start)
    ramp[s:] = np.linspace(1.0, 0.0, h - s) ** 1.4
    return (alpha.astype(np.float32) * ramp[:, None]).astype(np.uint8)


def phase_align(ref_g: np.ndarray, img_bgr: np.ndarray, top_frac=0.55) -> np.ndarray:
    g = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    top = int(CANVAS * top_frac)
    win = cv2.createHanningWindow((CANVAS, top), cv2.CV_32F)
    (dx, dy), _ = cv2.phaseCorrelate(ref_g[:top], g[:top], win)
    m = np.float32([[1, 0, -dx], [0, 1, -dy]])
    return cv2.warpAffine(img_bgr, m, (CANVAS, CANVAS), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def orb_align(ref_bgr: np.ndarray, img_bgr: np.ndarray, img_alpha: np.ndarray):
    orb = cv2.ORB_create(2000)
    mask = np.zeros((CANVAS, CANVAS), np.uint8)
    mask[int(CANVAS * .12):int(CANVAS * .62), int(CANVAS * .12):int(CANVAS * .88)] = 255
    kr, dr = orb.detectAndCompute(cv2.cvtColor(ref_bgr, cv2.COLOR_BGR2GRAY), mask)
    ki, di = orb.detectAndCompute(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY), mask)
    m = sorted(cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(di, dr), key=lambda x: x.distance)[:250]
    src = np.float32([ki[x.queryIdx].pt for x in m])
    dst = np.float32([kr[x.trainIdx].pt for x in m])
    M, _ = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=2.5)
    w_bgr = cv2.warpAffine(img_bgr, M, (CANVAS, CANVAS), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    w_a = cv2.warpAffine(img_alpha, M, (CANVAS, CANVAS), flags=cv2.INTER_LINEAR, borderValue=0)
    return w_bgr, w_a


def find_mouth_box(aligned: list[np.ndarray]):
    stack = np.stack([cv2.cvtColor(a, cv2.COLOR_BGR2LAB).astype(np.float32) for a in aligned])
    sd = stack.std(axis=0).mean(axis=2)
    roi = np.zeros_like(sd)
    roi[int(CANVAS * .52):int(CANVAS * .84), int(CANVAS * .32):int(CANVAS * .68)] = 1
    v = sd * roi
    thr = np.percentile(v[roi > 0], 93)
    ys, xs = np.where(v > thr)
    cx, cy = float(np.median(xs)), float(np.median(ys))
    rx = max(22.0, (np.percentile(xs, 97) - np.percentile(xs, 3)) / 2 + 9)
    ry = max(15.0, (np.percentile(ys, 97) - np.percentile(ys, 3)) / 2 + 10)
    return cx, cy + 2, rx, ry


def find_eyes(base_bgr: np.ndarray):
    """Locate the two blue irises in the upper face."""
    hsv = cv2.cvtColor(base_bgr, cv2.COLOR_BGR2HSV)
    m = ((hsv[:, :, 0] > 95) & (hsv[:, :, 0] < 130) & (hsv[:, :, 1] > 60) & (hsv[:, :, 2] > 60)).astype(np.uint8)
    m[: int(CANVAS * .30)] = 0
    m[int(CANVAS * .58):] = 0
    m[:, : int(CANVAS * .22)] = 0
    m[:, int(CANVAS * .78):] = 0
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    n, lbl, stats, cents = cv2.connectedComponentsWithStats(m)
    blobs = sorted(range(1, n), key=lambda i: -stats[i, cv2.CC_STAT_AREA])[:2]
    eyes = []
    for i in sorted(blobs, key=lambda i: cents[i][0]):
        x, y, w, h, _ = stats[i]
        eyes.append({"cx": float(cents[i][0]), "cy": float(cents[i][1]),
                     "rx": float(max(w, 9) * 0.95 + 4), "ry": float(max(h, 7) * 0.75 + 3)})
    return eyes


def make_depth(alpha: np.ndarray, mouth, eyes) -> np.ndarray:
    a = (alpha > 40).astype(np.uint8)
    dt = cv2.distanceTransform(a, cv2.DIST_L2, 5)
    dome = np.sqrt(np.clip(dt / max(1.0, dt.max()), 0, 1))
    yy, xx = np.mgrid[0:CANVAS, 0:CANVAS].astype(np.float32)
    if len(eyes) == 2:
        fcx = (eyes[0]["cx"] + eyes[1]["cx"]) / 2
        eye_y = (eyes[0]["cy"] + eyes[1]["cy"]) / 2
        span = abs(eyes[1]["cx"] - eyes[0]["cx"])
    else:
        fcx, eye_y, span = CANVAS / 2, CANVAS * 0.45, CANVAS * 0.25
    fcy = (eye_y + mouth[1]) / 2 + 4
    frx, fry = span * 1.05, (mouth[1] - eye_y) * 1.9
    r2 = ((xx - fcx) / frx) ** 2 + ((yy - fcy) / fry) ** 2
    face = np.sqrt(np.clip(1 - r2, 0, 1))
    nose = np.exp(-(((xx - fcx) / (span * 0.16)) ** 2 + ((yy - (eye_y + (mouth[1] - eye_y) * 0.55)) / (span * 0.28)) ** 2))
    sockets = np.zeros_like(face)
    for e in eyes:
        sockets += np.exp(-(((xx - e["cx"]) / (e["rx"] * 1.3)) ** 2 + ((yy - e["cy"]) / (e["ry"] * 1.6)) ** 2))
    d = 0.55 * dome + 0.45 * face + 0.16 * nose - 0.06 * sockets
    d *= a
    d = cv2.GaussianBlur(d.astype(np.float32), (0, 0), 3.0)
    d = (d - d.min()) / max(1e-6, d.max() - d.min())
    return (d * 255).astype(np.uint8)


def ellipse_mask(cx, cy, rx, ry, feather=5.0) -> np.ndarray:
    m = np.zeros((CANVAS, CANVAS), np.float32)
    cv2.ellipse(m, (int(round(cx)), int(round(cy))), (int(rx), int(ry)), 0, 0, 360, 1.0, -1)
    return cv2.GaussianBlur(m, (0, 0), feather)


def color_match(patch_bgr, ref_bgr, ring):
    p = cv2.cvtColor(patch_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    r = cv2.cvtColor(ref_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    sel = ring > 0.5
    if sel.sum() < 30:
        return patch_bgr
    shift = r[sel].mean(axis=0) - p[sel].mean(axis=0)
    p = np.clip(p + shift, 0, 255).astype(np.uint8)
    return cv2.cvtColor(p, cv2.COLOR_LAB2BGR)


def rgba(bgr, alpha):
    return np.dstack([bgr, alpha])


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    v_sheet = cv2.imread(sys.argv[1])
    e_sheet = cv2.imread(sys.argv[2])
    OUT.mkdir(parents=True, exist_ok=True)

    vg = detect_grid(v_sheet, 4, 11)
    v_ys, v_xs = (vg if vg else (V_YS, V_XS))
    eg = detect_grid(e_sheet, 3, 7)
    e_ys, e_xs = (eg if eg else (E_YS, E_XS))

    vis = []
    for y0, y1 in v_ys:
        for x0, x1 in v_xs:
            vis.append(cell_to_canvas(v_sheet, y0 - 1, y1 + 1, x0 - 1, x1 + 1))
    base = vis[BASE_ID - 1]
    base_g = cv2.cvtColor(base, cv2.COLOR_BGR2GRAY).astype(np.float32)
    aligned = [phase_align(base_g, v) for v in vis]
    aligned[BASE_ID - 1] = base

    base_alpha = shoulder_fade(cutout_alpha(base))
    cv2.imwrite(str(OUT / "base.png"), rgba(base, base_alpha))

    mcx, mcy, mrx, mry = find_mouth_box(aligned)
    eyes = find_eyes(base)
    inner = ellipse_mask(mcx, mcy, mrx, mry, feather=4.0)
    outer = ellipse_mask(mcx, mcy, mrx * 1.25, mry * 1.25, feather=2.0)
    ring = np.clip(outer - (inner > 0.05), 0, 1)
    bx0 = int(max(0, mcx - mrx * 1.3)); bx1 = int(min(CANVAS, mcx + mrx * 1.3))
    by0 = int(max(0, mcy - mry * 1.3)); by1 = int(min(CANVAS, mcy + mry * 1.3))
    for i, a in enumerate(aligned, start=1):
        patch = color_match(a, base, ring)
        alpha = (inner * 255).astype(np.uint8)
        cv2.imwrite(str(OUT / f"mouth_{i:02d}.png"), rgba(patch, alpha)[by0:by1, bx0:bx1])

    # Lower-face mask: cheeks, mouth corners and chin come from the neutral base while talking
    low = ellipse_mask(mcx, mcy + mry * 0.35, mrx * 2.05, mry * 2.55, feather=7.0)
    low_ring = np.clip(ellipse_mask(mcx, mcy, mrx * 2.6, mry * 3.2, feather=2.0) - (low > 0.05), 0, 1)
    for idx, key in enumerate(EXPR_KEYS):
        r, c = divmod(idx, 7)
        (y0, y1), (x0, x1) = e_ys[r], e_xs[c]
        cell = cell_to_canvas(e_sheet, y0 - 1, y1 + 1, x0 - 1, x1 + 1)
        a = cutout_alpha(cell)
        w_bgr, w_a = orb_align(base, cell, a)
        w_a = shoulder_fade(w_a)
        cv2.imwrite(str(OUT / f"expr_{key}.png"), rgba(w_bgr, w_a))
        # Talking variant: expression eyes/brows + neutral lower face (so visemes never double up)
        lower = color_match(base, w_bgr, low_ring)
        m3 = low[:, :, None]
        talk = (lower.astype(np.float32) * m3 + w_bgr.astype(np.float32) * (1 - m3)).astype(np.uint8)
        cv2.imwrite(str(OUT / f"talk_{key}.png"), rgba(talk, w_a))

    cv2.imwrite(str(OUT / "depth.png"), make_depth(base_alpha, (mcx, mcy), eyes))
    rig = {
        "canvas": CANVAS,
        "mouth": {"cx": mcx, "cy": mcy, "rx": mrx, "ry": mry, "box": [bx0, by0, bx1 - bx0, by1 - by0]},
        "eyes": eyes,
        "base_viseme": BASE_ID,
        "expressions": EXPR_KEYS,
    }
    (OUT / "rig.json").write_text(json.dumps(rig, indent=2))
    print("RIG_OK", json.dumps(rig["mouth"]), "eyes=", len(eyes))


if __name__ == "__main__":
    main()
