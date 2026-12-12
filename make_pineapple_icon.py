# -*- coding: utf-8 -*-
"""Рисует иконку ананаса (PNG + ICO) средствами PIL."""
from pathlib import Path
from PIL import Image, ImageDraw

S = 256
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)

# --- крона: листья ---
GREEN_D = (27, 122, 52, 255)
GREEN = (46, 160, 67, 255)
GREEN_L = (92, 197, 110, 255)
leaves = [
    ([(122, 96), (82, 8), (62, 22), (104, 98)], GREEN_D),
    ([(124, 96), (108, 2), (88, 10), (112, 96)], GREEN),
    ([(130, 96), (136, 0), (158, 12), (140, 96)], GREEN_L),
    ([(132, 96), (174, 14), (198, 8), (152, 98)], GREEN),
    ([(120, 96), (96, 34), (78, 42), (110, 98)], GREEN_L),
    ([(134, 96), (156, 34), (176, 44), (146, 98)], GREEN_D),
]
for pts, col in leaves:
    d.polygon(pts, fill=col)
# прожилки листьев
for pts in ([(128, 92), (92, 24)], [(128, 92), (116, 18)], [(128, 92), (146, 16)], [(128, 92), (178, 26)]):
    d.line(pts, fill=(20, 90, 38, 255), width=3)

# --- тело ---
body = [56, 84, 200, 244]
d.ellipse(body, fill=(247, 201, 69, 255), outline=(196, 132, 10, 255), width=5)
# кросс-хэтч внутри эллипса (маска)
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).ellipse(body, fill=255)
hatch = Image.new("RGBA", (S, S), (0, 0, 0, 0))
hd = ImageDraw.Draw(hatch)
for off in range(-260, 300, 26):
    hd.line([(off, 70), (off + 150, 256)], fill=(214, 154, 22, 200), width=4)
    hd.line([(off + 150, 70), (off, 256)], fill=(214, 154, 22, 200), width=4)
img.paste(Image.composite(hatch, Image.new("RGBA", (S, S), (0, 0, 0, 0)), mask), (0, 0), hatch)
d = ImageDraw.Draw(img)
d.ellipse(body, outline=(196, 132, 10, 255), width=5)
# блик
d.ellipse([84, 104, 112, 168], fill=(255, 232, 150, 140))
# корона-основание
d.rectangle([112, 82, 144, 98], fill=(214, 154, 22, 255))

out_dir = Path(__file__).resolve().parent / "assets"
out_dir.mkdir(parents=True, exist_ok=True)
img.save(out_dir / "pineapple.png")
img.save(out_dir / "pineapple.ico", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
print("saved", out_dir / "pineapple.png", out_dir / "pineapple.ico")
