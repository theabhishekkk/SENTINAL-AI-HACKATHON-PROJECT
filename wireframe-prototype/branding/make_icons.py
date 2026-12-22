"""Generate Sentinel Vision's logo, favicons, app icons and link-preview image into static/brand/.

The mark: a sentinel's diamond with a watchful eye inside, mint on deep navy (the app's own palette).
Run: python3 branding/make_icons.py   (needs Pillow)
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parent.parent / "static" / "brand"
MINT, MINT_DEEP = (110, 235, 203), (48, 170, 150)
NAVY_TOP, NAVY_BOTTOM, INK = (22, 44, 63), (9, 15, 23), (10, 16, 24)
FONT_BOLD = "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"
FONT_REG = "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"

SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#162c3f"/><stop offset="1" stop-color="#090f17"/>
    </linearGradient>
    <radialGradient id="glow" cx="0.5" cy="0.5" r="0.5">
      <stop offset="0" stop-color="#6eebcb" stop-opacity=".32"/><stop offset="1" stop-color="#6eebcb" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="edge" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#8ff5da"/><stop offset="1" stop-color="#30aa96"/>
    </linearGradient>
  </defs>
  <rect width="512" height="512" rx="112" fill="url(#bg)"/>
  <circle cx="256" cy="256" r="210" fill="url(#glow)"/>
  <path d="M256 84 L428 256 L256 428 L84 256 Z" fill="none" stroke="url(#edge)" stroke-width="30" stroke-linejoin="round"/>
  <path d="M158 256 Q256 168 354 256 Q256 344 158 256 Z" fill="#0a1018" stroke="#6eebcb" stroke-width="16" stroke-linejoin="round"/>
  <circle cx="256" cy="256" r="42" fill="#6eebcb"/>
  <circle cx="256" cy="256" r="17" fill="#0a1018"/>
  <circle cx="271" cy="241" r="7" fill="#e9fff9"/>
</svg>
"""


def lerp(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def bezier(p0, p1, p2, n=80):
    return [((1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * p1[0] + t * t * p2[0],
             (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * p1[1] + t * t * p2[1]) for t in (i / n for i in range(n + 1))]


def mark(size, rounded=True, simple=False, scale=1.0):
    """Draw the mark at `size` px (4x supersampled). simple=True drops the eye for 16/32 px favicons.
    scale < 1 shrinks the drawing inside a full-bleed square (maskable icons keep a safe zone)."""
    S = size * 4
    u = S / 512
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # Background: diagonal navy gradient, clipped to a rounded square.
    grad = Image.new("RGBA", (S, S))
    gp = grad.load()
    for y in range(S):
        for x in range(0, S, 4):
            c = lerp(NAVY_TOP, NAVY_BOTTOM, (x + y) / (2 * S))
            for dx in range(4):
                if x + dx < S:
                    gp[x + dx, y] = (*c, 255)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=112 * u if rounded else 0, fill=255)
    img.paste(grad, (0, 0), mask)
    # Soft mint glow behind the mark.
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    r = 190 * u * scale
    ImageDraw.Draw(glow).ellipse([S / 2 - r, S / 2 - r, S / 2 + r, S / 2 + r], fill=(*MINT, 70))
    glow = glow.filter(ImageFilter.GaussianBlur(70 * u * scale))
    img = Image.alpha_composite(img, Image.composite(glow, Image.new("RGBA", (S, S)), mask))
    d = ImageDraw.Draw(img)
    c = S / 2
    k = u * scale
    w = (44 if simple else 30) * k
    diamond = [(c, c - 172 * k), (c + 172 * k, c), (c, c + 172 * k), (c - 172 * k, c)]
    d.line(diamond + [diamond[0], diamond[1]], fill=MINT, width=round(w), joint="curve")
    if simple:
        rr = 62 * k
        d.ellipse([c - rr, c - rr, c + rr, c + rr], fill=MINT)
    else:
        def lens(half_w, half_h):
            top = bezier((c - half_w * k, c), (c, c - half_h * k), (c + half_w * k, c))
            bottom = bezier((c + half_w * k, c), (c, c + half_h * k), (c - half_w * k, c))
            return top + bottom
        d.polygon(lens(110, 100), fill=MINT)          # outline as a filled ring: smooth at every size
        d.polygon(lens(88, 76), fill=INK)
        for rad, col in ((42, MINT), (17, INK)):
            d.ellipse([c - rad * k, c - rad * k, c + rad * k, c + rad * k], fill=col)
        d.ellipse([c + 8 * k, c - 22 * k, c + 22 * k, c - 8 * k], fill=(233, 255, 249))
    return img.resize((size, size), Image.LANCZOS)


def preview_card():
    """1200 x 630 link preview (Open Graph / Twitter card)."""
    W, H = 1200, 630
    card = Image.new("RGB", (W, H))
    px = card.load()
    for y in range(H):
        for x in range(W):
            px[x, y] = lerp((16, 32, 47), (8, 13, 20), (x / W * 0.6 + y / H * 0.4))
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([60, 95, 500, 535], fill=(*MINT, 55))
    card = Image.alpha_composite(card.convert("RGBA"), glow.filter(ImageFilter.GaussianBlur(90)))
    logo = mark(300)
    card.alpha_composite(logo, (130, 165))
    d = ImageDraw.Draw(card)
    d.text((500, 190), "Sentinel Vision", font=ImageFont.truetype(FONT_BOLD, 76), fill=(237, 244, 250))
    d.text((502, 290), "Media evidence authenticity triage", font=ImageFont.truetype(FONT_REG, 36), fill=(157, 177, 195))
    d.text((502, 338), "for investigators", font=ImageFont.truetype(FONT_REG, 36), fill=(157, 177, 195))
    x = 502
    for label in ("Upload", "Screen", "Review", "Report"):
        f = ImageFont.truetype(FONT_BOLD, 24)
        tw = d.textlength(label, font=f)
        d.rounded_rectangle([x, 410, x + tw + 36, 456], radius=23, outline=MINT, width=2)
        d.text((x + 18, 419), label, font=f, fill=MINT)
        x += tw + 52
    d.rectangle([0, H - 8, W, H], fill=MINT_DEEP)
    return card.convert("RGB")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "logo.svg").write_text(SVG)
    for size in (180, 192, 512):
        mark(size).save(OUT / f"icon-{size}.png", optimize=True)
    mark(512, rounded=False, scale=0.78).save(OUT / "icon-maskable-512.png", optimize=True)
    mark(32, simple=True).save(OUT / "favicon-32.png", optimize=True)
    # Tab-size icons only: modern browsers use logo.svg; .ico covers the rest and stays small.
    mark(64).save(OUT / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)],
                  append_images=[mark(s, simple=s <= 32) for s in (16, 32, 48)])
    preview_card().save(OUT / "preview.png", optimize=True)
    print("written:", ", ".join(sorted(p.name for p in OUT.iterdir())))


if __name__ == "__main__":
    main()
