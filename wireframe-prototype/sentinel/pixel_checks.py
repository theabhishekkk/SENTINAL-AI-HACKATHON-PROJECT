"""Pixel checks that show the investigator where to look. They need numpy and OpenCV, are not scored, and have not
been tested on labelled images, so each finding says what else can cause it."""
import io

from PIL import Image, ImageOps

from .file_checks import finding

try:
    import cv2
    import numpy as np
except ImportError:                         # the hosted demo has no models and no numpy
    cv2 = np = None

UNTESTED = "Not tested on labelled images and not scored."


def available():
    return np is not None


def _png(rgb):
    out = io.BytesIO()
    Image.fromarray(rgb).save(out, "PNG")
    return out.getvalue()


def noise_map(gray):
    """Grain strength in each block, as a heat map (PNG), or None for a very small photo."""
    g = gray.astype(np.int16)
    h, w = g.shape[0] // 2 * 2, g.shape[1] // 2 * 2
    detail = np.abs(g[0:h:2, 0:w:2] - g[0:h:2, 1:w:2] - g[1:h:2, 0:w:2] + g[1:h:2, 1:w:2]).astype(np.float32) / 2
    block = max(16, min(detail.shape) // 32)
    rows, cols = detail.shape[0] // block, detail.shape[1] // block
    if rows < 4 or cols < 4:
        return None
    tiles = detail[:rows * block, :cols * block].reshape(rows, block, cols, block).transpose(0, 2, 1, 3).reshape(rows, cols, -1)
    sigma = np.median(tiles, axis=2) / 0.6745
    mean = cv2.resize(gray, (cols, rows), interpolation=cv2.INTER_AREA)
    usable = (mean > 15) & (mean < 240)                 # clipped areas carry no grain
    top = max(1.0, float(np.percentile(sigma[usable], 98)) if usable.any() else 1.0)
    heat = cv2.applyColorMap((np.clip(sigma / top, 0, 1) * 255).astype(np.uint8), cv2.COLORMAP_VIRIDIS)
    scale = 480 / max(gray.shape)
    size = (max(1, round(gray.shape[1] * scale)), max(1, round(gray.shape[0] * scale)))
    heat = cv2.resize(heat, size, interpolation=cv2.INTER_NEAREST)
    return _png(cv2.cvtColor(heat, cv2.COLOR_BGR2RGB))


def copied_areas(rgb):
    """Look for one area repeated elsewhere in the same photo. Returns (matched points, PNG or None)."""
    scale = min(1.0, 1200 / max(rgb.shape[:2]))
    small = cv2.resize(rgb, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else rgb
    points, desc = cv2.SIFT_create(nfeatures=4000, contrastThreshold=0.03).detectAndCompute(cv2.cvtColor(small, cv2.COLOR_RGB2GRAY), None)
    if desc is None or len(points) < 20:
        return 0, None
    where = np.float32([p.pt for p in points])
    root = np.sqrt(desc / (desc.sum(axis=1, keepdims=True) + 1e-6))
    least = max(small.shape[:2]) * 0.06
    src, dst = [], []
    for i in range(0, len(root), 500):                  # in parts, to keep memory low
        near = root[i:i + 500] @ root.T
        far = np.linalg.norm(where[i:i + 500, None] - where[None], axis=2) > least
        near = np.where(far, near, -1.0)
        best = np.argpartition(-near, 1, axis=1)[:, :2]
        a, b = np.take_along_axis(near, best, 1).T
        swap = b > a
        first = np.where(swap, best[:, 1], best[:, 0])
        d1, d2 = np.sqrt(np.clip(2 - 2 * np.maximum(a, b), 0, None)), np.sqrt(np.clip(2 - 2 * np.minimum(a, b), 0, None))
        for k in np.nonzero((d1 < 0.25) & (d1 < 0.55 * d2))[0]:
            src.append(where[i + k])
            dst.append(where[first[k]])
    best, pairs = 0, None
    if len(src) >= COPIED_POINTS:
        src, dst = np.float32(src), np.float32(dst)
        flip = (src[:, 0] > dst[:, 0]) | ((src[:, 0] == dst[:, 0]) & (src[:, 1] > dst[:, 1]))
        src[flip], dst[flip] = dst[flip].copy(), src[flip].copy()
        cv2.setRNGSeed(7)
        model, keep = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=3.0, maxIters=4000)
        if model is not None and 0.5 < np.hypot(model[0, 0], model[1, 0]) < 2:
            keep = keep.ravel().astype(bool)
            pairs = np.unique(np.round(np.hstack([src[keep], dst[keep]])), axis=0)
            spread = min(np.ptp(pairs[:, 0]) if len(pairs) else 0, np.ptp(pairs[:, 1]) if len(pairs) else 0)
            best = len(pairs) if spread > 8 else 0
    if best < COPIED_POINTS:
        return best, None
    canvas = (small * 0.55).astype(np.uint8)
    for x1, y1, x2, y2 in pairs[:200].astype(int):
        cv2.line(canvas, (x1, y1), (x2, y2), (245, 201, 132), 1, cv2.LINE_AA)
        cv2.circle(canvas, (x1, y1), 5, (110, 235, 203), 2, cv2.LINE_AA)
        cv2.circle(canvas, (x2, y2), 5, (255, 120, 120), 2, cv2.LINE_AA)
    return best, _png(canvas)


def _dct_matrix():
    k, n = np.mgrid[0:8, 0:8]
    m = np.cos((2 * n + 1) * k * np.pi / 16) / 2
    m[0] /= np.sqrt(2)
    return m.astype(np.float32)


def saved_twice(raw):
    """Look for gaps left in the JPEG numbers by an earlier save at another quality. Returns the strongest gap ratio."""
    img = Image.open(io.BytesIO(raw))
    if img.format != "JPEG" or img.mode not in ("RGB", "L"):
        return None
    table = np.array(list(img.quantization[min(img.quantization)]), np.float32).reshape(8, 8)
    img.draft("L", img.size)
    y = np.asarray(img.convert("L"))
    h, w = y.shape[0] // 8 * 8, y.shape[1] // 8 * 8
    if h * w < 256 * 256:
        return None
    y = y[max(0, (h - 1536) // 16 * 8):, max(0, (w - 1536) // 16 * 8):][:min(h, 1536), :min(w, 1536)]
    h, w = y.shape[0] // 8 * 8, y.shape[1] // 8 * 8
    blocks = y[:h, :w].reshape(h // 8, 8, w // 8, 8).transpose(0, 2, 1, 3).reshape(-1, 8, 8).astype(np.float32) - 128
    m = _dct_matrix()
    coef = m @ blocks @ m.T
    ratios = []
    for u, v in ((0, 1), (1, 0), (1, 1), (0, 2), (2, 0), (1, 2), (2, 1)):
        k = np.round(coef[:, u, v] / table[u, v]).astype(int)
        hist = np.bincount(np.abs(k[np.abs(k) <= 40]), minlength=41)[1:].astype(np.float64)
        if hist.sum() < 1500 or np.count_nonzero(hist > 15) < 12:
            continue
        last = int(np.max(np.nonzero(hist > 15))) + 1
        level = np.log(hist[:last] + 1)
        smooth = np.convolve(np.pad(level, 3, mode="edge"), np.ones(7) / 7, "valid")
        rest = level - smooth
        ratios.append(float(np.std(rest[1:])))
    return round(float(np.median(ratios)), 3) if len(ratios) >= 2 else None


def colour_pattern(rgb, jpeg):
    """Camera sensors guess two of three colours per pixel, which leaves a two-pixel rhythm in green. Returns its strength."""
    h, w = rgb.shape[:2]
    side = min(h, w, 1024) // 16 * 16
    if side < 256:
        return None
    top, left = (h - side) // 2, (w - side) // 2
    g = rgb[top:top + side, left:left + side, 1].astype(np.float32)
    lap = np.abs(cv2.Laplacian(g, cv2.CV_32F))[1:-1, 1:-1]
    lap = np.minimum(lap, np.percentile(lap, 95))
    i, j = np.indices(lap.shape)
    line = np.bincount((i + j).ravel(), lap.ravel()) / np.bincount((i + j).ravel())
    line = line[64:64 + (len(line) - 128) // 16 * 16]
    spectrum = np.abs(np.fft.rfft(line - line.mean()))
    peak, floor = spectrum[-1], np.median(spectrum[len(spectrum) // 4:]) + 1e-6
    if jpeg:                                        # JPEG's own 8-pixel grid also reaches this point
        eighth = (len(spectrum) - 1) // 4
        floor = max(floor, *(spectrum[eighth * k] for k in (1, 2, 3)))
    return round(float(peak / floor), 1)


def screen_like(rgb):
    """Share of the picture that is one single shade: high for screenshots, slips and drawings. A clear sky is smooth
    too, but it is a gradient of many shades."""
    counts = np.bincount(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).ravel(), minlength=256)
    return round(float(np.convolve(counts, np.ones(3), "same").max() / counts.sum()), 3)


def inspect(raw, camera=""):
    """All pixel checks for one original. Returns ({"facts", "findings"}, {plot name: PNG bytes})."""
    if not available():
        return {"facts": {}, "findings": [finding("pixels", "Pixel checks", "unknown", "Not available on this installation.")]}, {}
    img = Image.open(io.BytesIO(raw))
    jpeg = img.format == "JPEG"
    img = ImageOps.exif_transpose(img)
    if img.has_transparency_data:
        rgba = img.convert("RGBA")
        img = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba)
    rgb = np.asarray(img.convert("RGB"))
    findings, plots, facts = [], {}, {}

    twice = saved_twice(raw) if jpeg else None
    facts["resave_ratio"] = twice
    if jpeg:
        findings.append(finding("resaved", "Saved more than once", "unknown" if twice is None else "look" if twice >= RESAVED else "none",
                                "Not enough detail to tell." if twice is None else
                                ("Traces of an earlier JPEG save at another quality. Normal for forwarded photos; not normal for a "
                                 f"camera original. {UNTESTED}" if twice >= RESAVED else
                                 "No clear trace of an earlier save. Saving again at the same or a much lower quality can hide it.")))

    points, overlay = copied_areas(rgb)
    facts["copied_points"] = points
    if overlay:
        plots["copied"] = overlay
        findings.append(finding("copied", "Copied areas", "look", f"{points} matching points link two places in the photo. Open the picture: "
                                f"it may be a cloned area, or a real repeat such as windows, tiles or printed text. {UNTESTED}", points="altered"))
    else:
        findings.append(finding("copied", "Copied areas", "none", "No repeated area found. Pasted parts from another photo, smooth areas "
                                "and small copies are not found by this check."))

    noise = noise_map(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY))
    if noise:
        plots["noise_map"] = noise
        findings.append(finding("noise", "Grain across the photo", "info", "Open the grain map. Look for an object whose grain differs from "
                                f"similar surfaces near it; texture and focus also change grain. {UNTESTED}"))

    cfa = colour_pattern(rgb, jpeg)
    facts["colour_pattern"] = cfa
    findings.append(finding("cfa", "Camera colour pattern (CFA)", "unknown" if cfa is None else "info" if cfa >= CFA_PRESENT else "none",
                            "The photo is too small to check." if cfa is None else
                            (f"A two-pixel rhythm is present, as camera sensors leave. Some AI tools and resizing leave one too. {UNTESTED}"
                             if cfa >= CFA_PRESENT else "Not visible. Resizing, JPEG saving and phone processing remove it, so this proves nothing.")))

    flat = screen_like(rgb)
    facts["single_shade_share"] = flat
    if flat >= FLAT and not camera:
        findings.append(finding("graphic", "Kind of picture", "look", "This looks like a screenshot, document or drawing. The AI models are made for "
                                "photos of people, so do not rely on their result here. Use the document question in the scene checklist."))
        facts["graphic"] = True
    return {"facts": facts, "findings": findings}, plots


# Set between the measured groups on 22 Dec 2026, on 9 pictures with known changes (single saves up to 0.34, double
# saves from 0.49; ordinary pictures 0 copied points, pasted copies 9 or more). A small sample: not an accuracy claim.
RESAVED, COPIED_POINTS, CFA_PRESENT, FLAT = 0.42, 9, 8.0, 0.35
