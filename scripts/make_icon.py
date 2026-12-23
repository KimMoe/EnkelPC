"""Generate the EnkelPC app icon (assets/enkelpc.png and assets/enkelpc.ico)."""

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"


def draw_icon(size: int = 512) -> Image.Image:
    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # Vertical blue -> teal gradient inside a rounded square mask.
    grad = Image.new("RGBA", (s, s))
    gd = ImageDraw.Draw(grad)
    top, bottom = (37, 99, 235), (13, 148, 136)
    for y in range(s):
        t = y / (s - 1)
        gd.line([(0, y), (s, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,))
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * 0.22), fill=255)
    img.paste(grad, (0, 0), mask)
    white = (255, 255, 255, 255)
    # Monitor outline.
    m = int(s * 0.18)
    d.rounded_rectangle([m, int(s * 0.2), s - m, int(s * 0.68)], radius=int(s * 0.05), outline=white, width=int(s * 0.045))
    # Stand.
    d.rectangle([int(s * 0.46), int(s * 0.68), int(s * 0.54), int(s * 0.78)], fill=white)
    d.rounded_rectangle([int(s * 0.33), int(s * 0.77), int(s * 0.67), int(s * 0.82)], radius=int(s * 0.02), fill=white)
    # Bold "E" inside the screen.
    x0, y0, w, h, bar = int(s * 0.40), int(s * 0.29), int(s * 0.22), int(s * 0.30), int(s * 0.06)
    d.rectangle([x0, y0, x0 + bar, y0 + h], fill=white)
    d.rectangle([x0, y0, x0 + w, y0 + bar], fill=white)
    d.rectangle([x0, y0 + h // 2 - bar // 2, x0 + int(w * 0.85), y0 + h // 2 + bar // 2], fill=white)
    d.rectangle([x0, y0 + h - bar, x0 + w, y0 + h], fill=white)
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    ASSETS.mkdir(exist_ok=True)
    big = draw_icon(512)
    big.resize((256, 256), Image.LANCZOS).save(ASSETS / "enkelpc.png")
    big.save(ASSETS / "enkelpc.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("Icon written to", ASSETS)


if __name__ == "__main__":
    main()
