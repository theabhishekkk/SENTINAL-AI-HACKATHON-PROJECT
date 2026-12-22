"""File history checks on the original bytes (gaps board: "2. Now: file history check"). Pillow only, offline.

Every finding is for the investigator to read. None of them changes the screening outcome, and a missing item
(no EXIF, no edit history, no Content Credentials) proves nothing: messaging apps remove them.

A finding has a state: "look" (worth a closer look), "info" (recorded), "none" (nothing found), "unknown"
(could not be checked), and `points`: "altered", "authentic" or None (says nothing either way).
"""
import io
import re
import struct
import xml.etree.ElementTree as ET
from datetime import datetime

from PIL import Image, ImageChops, ImageOps, ImageStat

EXTENSIONS = {"JPEG": ("jpg", "jpeg", "jpe", "jfif"), "PNG": ("png",), "WEBP": ("webp",)}
AI_NAMES = re.compile(r"midjourney|dall[-·. ]?e|openai|chatgpt|gpt-4o|firefly|stable ?diffusion|comfyui|automatic1111|"
                      r"invokeai|novelai|made with google ai|gemini|imagen|leonardo\.ai|ideogram|flux\.1|bing image creator|"
                      r"grok", re.I)
EDITOR_NAMES = re.compile(r"photoshop|lightroom|gimp|snapseed|picsart|canva|facetune|pixelmator|affinity|paint\.net|"
                          r"faceapp|remini|lensa|meitu|capcut", re.I)
AI_SOURCE = {"trainedalgorithmicmedia": "made by an AI model",
             "compositewithtrainedalgorithmicmedia": "a composite that includes AI-made parts",
             "algorithmicmedia": "made by software"}
MESSAGING_SIDES = {960, 1280, 1600, 2048, 2560}
# ITU T.81 Annex K tables, in natural order: the base that libjpeg scales by quality.
LUMA = (16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55, 14, 13, 16, 24, 40, 57, 69, 56, 14, 17, 22, 29, 51,
        87, 80, 62, 18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92, 49, 64, 78, 87, 103, 121, 120, 101,
        72, 92, 95, 98, 112, 100, 103, 99)
SETTINGS = {33434: "Exposure", 33437: "Aperture", 34855: "ISO", 37386: "Focal length", 42036: "Lens"}


def finding(key, title, state, text, points=None):
    return {"id": key, "title": title, "state": state, "text": text, "points": points}


# ---------------------------------------------------------------------- reading the container

def jpeg_segments(raw):
    """Walk a JPEG marker by marker. Returns ([(marker, payload)], index just after the end marker or None)."""
    out, i, n = [], 2, len(raw)
    while i < n:
        if raw[i] != 0xFF:
            return out, None
        while i < n and raw[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = raw[i]
        i += 1
        if marker == 0xD9:
            return out, i
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue
        if i + 2 > n:
            break
        length = struct.unpack(">H", raw[i:i + 2])[0]
        out.append((marker, raw[i + 2:i + length]))
        i += length
        if marker == 0xDA:                      # picture data: runs to the next real marker
            while True:
                i = raw.find(b"\xff", i)
                if i < 0 or i + 1 >= n:
                    return out, None
                if raw[i + 1] == 0 or 0xD0 <= raw[i + 1] <= 0xD7:
                    i += 2
                    continue
                break
    return out, None


def png_chunks(raw):
    out, i = [], 8
    while i + 12 <= len(raw):
        length, kind = struct.unpack(">I4s", raw[i:i + 8])
        out.append((kind.decode("latin-1"), raw[i + 8:i + 8 + length]))
        i += 12 + length
        if kind == b"IEND":
            return out, min(i, len(raw))
    return out, None


def webp_chunks(raw):
    out, i = [], 12
    end = 8 + struct.unpack("<I", raw[4:8])[0]
    while i + 8 <= min(end, len(raw)):
        kind, length = struct.unpack("<4sI", raw[i:i + 8])
        out.append((kind.decode("latin-1"), raw[i + 8:i + 8 + length]))
        i += 8 + length + (length & 1)
    return out, end if end <= len(raw) else None


def container(raw, fmt):
    if fmt == "JPEG":
        return jpeg_segments(raw)
    return png_chunks(raw) if fmt == "PNG" else webp_chunks(raw)


def trailing_kind(tail):
    for sign, name in ((b"\xff\xd8\xff", "another JPEG picture"), (b"\x89PNG", "a PNG picture"), (b"PK\x03\x04", "a ZIP archive"),
                       (b"%PDF", "a PDF"), (b"ftyp", "a video clip"), (b"Rar!", "a RAR archive")):
        if sign in tail[:4096] or (sign == b"ftyp" and sign in tail):
            return name
    return "data of an unknown kind"


def jpeg_quality(table):
    """The libjpeg quality setting whose table matches exactly, or None for a camera's or app's own table."""
    for q in range(100, 0, -1):
        scale = 5000 // q if q < 50 else 200 - 2 * q
        if all(max(1, min(255, (b * scale + 50) // 100)) == t for b, t in zip(LUMA, table)):
            return q
    return None


def parse_xmp(blob):
    """Creator tool, saved edit steps and AI source from an XMP packet. Refuses entities, so it can't be expanded."""
    text = blob if isinstance(blob, bytes) else str(blob).encode("utf-8")
    if not text or len(text) > 2_000_000 or b"<!DOCTYPE" in text or b"<!ENTITY" in text:
        return None
    start, end = text.find(b"<x:xmpmeta"), text.rfind(b"</x:xmpmeta>")
    if start < 0:
        start, end = text.find(b"<rdf:RDF"), text.rfind(b"</rdf:RDF>")
    if start < 0 or end < 0:
        return None
    try:
        root = ET.fromstring(text[start:text.find(b">", end) + 1])
    except ET.ParseError:
        return None
    local = lambda name: name.rsplit("}", 1)[-1]
    found = {"tool": None, "steps": [], "source": None}
    for el in root.iter():
        fields = {local(k): v for k, v in el.attrib.items()}
        fields.update({local(c.tag): (c.text or "").strip() for c in el if (c.text or "").strip()})
        found["tool"] = found["tool"] or fields.get("CreatorTool")
        source = fields.get("DigitalSourceType") or fields.get("digitalSourceType")
        if source:
            found["source"] = source.rstrip("/").rsplit("/", 1)[-1]
        if fields.get("action"):
            found["steps"].append({"action": fields["action"][:60], "software": fields.get("softwareAgent", "")[:80],
                                   "when": fields.get("when", "")[:40]})
    return found


def dhash(img):
    small = ImageOps.grayscale(img).resize((9, 8), Image.LANCZOS).tobytes()
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = bits << 1 | (small[y * 9 + x] > small[y * 9 + x + 1])
    return f"{bits:016x}"


def hash_distance(a, b):
    return bin(int(a, 16) ^ int(b, 16)).count("1")


# ---------------------------------------------------------------------- thumbnail

def exif_thumbnail(raw_exif, exif):
    ifd = exif.get_ifd(-1)                      # Pillow's key for IFD1, where the thumbnail is
    offset, length = ifd.get(513), ifd.get(514)
    if not raw_exif or not offset or not length:
        return None
    base = 6 if raw_exif.startswith(b"Exif\0\0") else 0
    try:
        thumb = Image.open(io.BytesIO(raw_exif[base + offset:base + offset + length]))
        if thumb.format != "JPEG" or thumb.width * thumb.height > 1_000_000:
            return None
        return thumb.convert("RGB")
    except Exception:
        return None


def thumbnail_match(thumb, photo):
    """(similarity -1 to 1, same shape). Cameras pad 4:3 thumbnails with black bars, so those are cut first."""
    box = ImageOps.grayscale(thumb).point(lambda v: 255 if v > 24 else 0).getbbox()
    if box and (box[2] - box[0]) > thumb.width * 0.6 and (box[3] - box[1]) > thumb.height * 0.6:
        thumb = thumb.crop(box)
    shape = abs(thumb.width / thumb.height - photo.width / photo.height) / (photo.width / photo.height) < 0.08
    a, b = (list(ImageOps.grayscale(i).resize((32, 32), Image.BILINEAR).tobytes()) for i in (thumb, photo))
    ma, mb = sum(a) / 1024, sum(b) / 1024
    va, vb = sum((x - ma) ** 2 for x in a), sum((x - mb) ** 2 for x in b)
    if min(va, vb) < 1024:                      # nearly blank: nothing to compare
        return None, shape
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (va * vb) ** 0.5, shape


# ---------------------------------------------------------------------- the checks

def inspect(raw, name, received_at=None):
    """All file checks for one original. Returns ({"facts", "findings"}, {plot name: PNG bytes})."""
    img = Image.open(io.BytesIO(raw))
    fmt, info = img.format, dict(img.info)
    tables = getattr(img, "quantization", None) or {}
    exif = img.getexif()
    nested = exif.get_ifd(34665)
    parts, end = container(raw, fmt)
    img.load()
    findings, plots = [], {}
    add = lambda *args, **kw: findings.append(finding(*args, **kw))
    facts = {"format": fmt, "width": img.width, "height": img.height, "dhash": dhash(img)}

    # File format
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext and ext not in EXTENSIONS.get(fmt, ()):
        add("format", "File format", "look", f"The name ends in .{ext[:12]}, but the content is {fmt}. The file was renamed or converted.")
    else:
        add("format", "File format", "info", f"Valid {fmt}, and the file name fits.")

    # Camera and settings
    text = lambda v: str(v).strip("\0 ")[:80]
    camera = " ".join(dict.fromkeys(filter(None, (text(exif.get(271, "")), text(exif.get(272, ""))))))
    settings = {}
    for tag, label in SETTINGS.items():
        value = nested.get(tag)
        if value in (None, "") or (label == "ISO" and value == 0):
            continue
        try:
            if label == "Exposure":
                settings[label] = f"1/{round(1 / float(value))} s" if 0 < float(value) < 1 else f"{float(value):g} s"
            elif label == "Aperture":
                settings[label] = f"f/{float(value):.1f}"
            elif label == "Focal length":
                settings[label] = f"{float(value):.1f} mm"
            else:
                settings[label] = text(value)
        except (TypeError, ValueError, ZeroDivisionError, OverflowError):
            settings[label] = text(value)
    captured = text(nested.get(36867, ""))
    gps = bool(exif.get_ifd(34853))
    facts.update(camera=camera, settings=settings, captured=captured, gps_present=gps)
    if camera or settings:
        add("camera", "Camera and settings", "info", "; ".join(filter(None, [camera, *(f"{k} {v}" for k, v in settings.items()),
            f"captured {captured}" if captured else ""])) + ". These fields can be edited.",
            points="authentic" if camera and len(settings) >= 3 else None)
    else:
        add("camera", "Camera and settings", "none", "None in the file. Common after messaging apps and screenshots.")
    add("gps", "GPS location", "info" if gps else "none",
        "A location is stored in the original. It is not shown or exported here." if gps else "No location in the file.")
    try:
        taken = datetime.strptime(captured, "%Y:%m:%d %H:%M:%S")
        if received_at and (taken - received_at).total_seconds() > 86400:   # a day of slack for time zones
            add("dates", "Dates", "look", f"The capture time ({captured}) is after the file was received. The camera clock or the field is wrong.")
    except ValueError:
        pass
    size = [nested.get(40962), nested.get(40963)]
    if all(isinstance(v, int) and v > 0 for v in size) and sorted(size) != sorted(img.size):
        add("resized", "Size recorded by the camera", "look",
            f"The camera recorded {size[0]} × {size[1]}, but the photo is {img.width} × {img.height}. It was resized or cropped after capture.",
            points="altered")

    # Thumbnail
    thumb = exif_thumbnail(info.get("exif"), exif)
    if thumb:
        score, shape = thumbnail_match(thumb, img)
        out = io.BytesIO()
        thumb.save(out, "PNG")
        plots["thumbnail"] = out.getvalue()
        if score is None:
            add("thumbnail", "Hidden thumbnail", "unknown", "A thumbnail is stored, but it is too plain to compare.")
        elif score < 0.85 or not shape:
            add("thumbnail", "Hidden thumbnail", "look", "The stored thumbnail does not match the photo. Compare the two pictures: "
                "the photo may have been cropped or changed after the thumbnail was made.", points="altered")
        else:
            add("thumbnail", "Hidden thumbnail", "info", "The stored thumbnail matches the photo. Some editors update it, so this is weak support.")
    else:
        add("thumbnail", "Hidden thumbnail", "none", "No thumbnail in the file.")

    # Inside the file
    mpf = fmt == "JPEG" and any(m == 0xE2 and p.startswith(b"MPF\0") for m, p in parts)
    tail = raw[end:].strip(b"\0") if end else b""
    facts["trailing_bytes"] = len(tail)
    if end is None:
        add("structure", "Inside the file", "look", "The file has no proper end marker. It may be cut short or rebuilt.")
    elif tail and mpf:
        add("structure", "Inside the file", "info", f"{len(tail):,} extra bytes follow the picture ({trailing_kind(tail)}). "
            "The file declares extra pictures, as many phones do.")
    elif tail:
        add("structure", "Inside the file", "look", f"{len(tail):,} extra bytes follow the end of the picture: {trailing_kind(tail)}. "
            "Some phones store motion clips this way; other files should not have them.")
    else:
        add("structure", "Inside the file", "none", "Header and end marker are in place, with nothing after the picture.")

    # JPEG tables
    if fmt == "JPEG" and tables:
        luma = list(tables[min(tables)])
        quality = jpeg_quality(luma)
        facts.update(jpeg_quality=quality, progressive=any(m == 0xC2 for m, _ in parts))
        how = (f"Standard tables at quality {quality}: saved by common software or an app, not a camera's own tables"
               if quality else "The camera's or app's own tables, not the common standard set")
        add("jpeg", "JPEG tables", "info", f"{how}. {'Progressive' if facts['progressive'] else 'Baseline'} file. "
            "The app has no library of camera tables, so the exact source is not named.")

    # XMP, text chunks and AI labels
    xmp_blob = info.get("xmp") or info.get("XML:com.adobe.xmp")
    xmp = parse_xmp(xmp_blob) if xmp_blob else None
    software = text(exif.get(305, ""))
    comment = nested.get(37510, b"")
    comment = comment[8:].replace(b"\0", b"").decode("utf-8", "replace") if isinstance(comment, bytes) else str(comment)
    if xmp and xmp["steps"]:
        steps = [" ".join(filter(None, (s["action"], f"with {s['software']}" if s["software"] else "", s["when"]))) for s in xmp["steps"]]
        facts["edit_steps"] = xmp["steps"][:50]
        add("edits", "Edit history (XMP)", "look", f"{len(steps)} saved step{'s' * (len(steps) != 1)}: " + "; ".join(steps[:6])
            + ("; and more" if len(steps) > 6 else "") + ".", points="altered")
    elif EDITOR_NAMES.search(f"{software} {(xmp or {}).get('tool') or ''}"):
        add("edits", "Edit history (XMP)", "look", f"Saved by editing software: {(xmp or {}).get('tool') or software}. This does not say what was changed.",
            points="altered")
    elif xmp_blob and xmp is None:
        add("edits", "Edit history (XMP)", "unknown", "An XMP block is present but could not be read.")
    else:
        add("edits", "Edit history (XMP)", "none", "No edit steps saved in the file. This does not mean it was never edited.")

    keys = {k: v for k, v in info.items() if isinstance(v, str)}
    generator = "Stable Diffusion settings" if "Negative prompt:" in keys.get("parameters", "") + comment or (
        "Steps:" in keys.get("parameters", "") + comment and "Sampler:" in keys.get("parameters", "") + comment) else \
        "a ComfyUI workflow" if "workflow" in keys and "prompt" in keys else None
    if fmt == "JPEG":
        c2pa = b"".join(p for m, p in parts if m == 0xEB and (b"c2pa" in p or b"jumb" in p or p.startswith(b"JP")))
    else:
        c2pa = b"".join(p for k, p in parts if k in ("caBX", "C2PA"))
    has_c2pa = b"c2pa" in c2pa
    source = AI_SOURCE.get(((xmp or {}).get("source") or "").lower())
    named = AI_NAMES.search(" ".join([software, (xmp or {}).get("tool") or "", *(s["software"] for s in (xmp or {"steps": []})["steps"]),
                                      *(v[:300] for k, v in keys.items() if k.lower() in ("software", "author", "source", "description", "comment", "title"))]))
    if generator or source or named:
        what = ", ".join(filter(None, [f"contains {generator}" if generator else "", f"declares it is {source}" if source else "",
                                       f"names {named.group(0)}" if named else ""]))
        add("ai_label", "AI labels in the file", "look", f"The file {what}. Labels can be added or removed by anyone.", points="altered")
    else:
        add("ai_label", "AI labels in the file", "none", "No AI label found. Most AI images lose their labels when shared.")

    facts["c2pa_present"] = has_c2pa
    if has_c2pa:
        blob = c2pa.decode("latin-1")
        tool, ai = AI_NAMES.search(blob), "trainedalgorithmicmedia" in blob.lower()
        extra = (f" It mentions {tool.group(0)}." if tool else "") + (" It declares AI-made content." if ai else "")
        add("c2pa", "Content Credentials (C2PA)", "look" if ai or tool else "info",
            f"Signed credentials are present.{extra} This app does not verify the signature: check the original in a C2PA verifier.",
            points="altered" if ai else None)
    else:
        add("c2pa", "Content Credentials (C2PA)", "none", "None in the file. Most apps remove them, so this proves nothing.")

    if not camera and max(img.size) in MESSAGING_SIDES and fmt != "PNG":
        add("shared", "Shared copy", "info", f"The long side is exactly {max(img.size)} px with no camera data. "
            "This is common for copies from messaging or social apps. Ask for the original.")
    return {"facts": facts, "findings": findings}, plots


def source_fit(source, facts):
    """Does the file fit where the investigator was told it came from? (state, text)"""
    camera, quality, fmt = facts.get("camera"), facts.get("jpeg_quality"), facts.get("format")
    if source == "Straight from a camera or phone":
        against = [w for w, bad in (("no camera data", not camera), ("standard software tables", quality is not None),
                                    (f"{fmt} format", fmt != "JPEG"), ("saved edit steps", bool(facts.get("edit_steps")))) if bad]
        return ("look", "Does not fit well: " + ", ".join(against) + ". Ask for the original file.") if against else \
            ("info", "Fits: camera data and the camera's own JPEG tables are present.")
    if source == "Sent through a messaging or social app":
        return ("look", "Unusual: these apps normally remove camera data, but it is still here.") if camera and facts.get("settings") else \
            ("info", "Fits: no full camera data, as expected after sharing.")
    if source == "Screenshot":
        return ("look", "Unusual: screenshots do not carry camera settings.") if facts.get("settings") else ("info", "Fits: no camera settings.")
    return "unknown", "The claimed source is not known, so the file cannot be compared with it."


def picture_difference(a, b, side=480):
    """Side-by-side difference of two copies: brighter means more changed. (PNG, mean difference 0 to 255)"""
    a = ImageOps.exif_transpose(a).convert("RGB")
    b = ImageOps.exif_transpose(b).convert("RGB")
    a.thumbnail((side, side))
    diff = ImageOps.grayscale(ImageChops.difference(a, b.resize(a.size, Image.LANCZOS)))
    out = io.BytesIO()
    diff.point(lambda v: min(255, v * 6)).save(out, "PNG")
    return out.getvalue(), round(ImageStat.Stat(diff).mean[0], 1)
