"""The app's icon as .ico (Windows) or .icns (macOS): uv run --frozen python packaging/icons.py <file>"""
import sys
from pathlib import Path

from PIL import Image

image = Image.open(Path(__file__).resolve().parent.parent / "app/static/collection_icon_green_rim.png").convert("RGBA")
side = max(image.size)
square = Image.new("RGBA", (side, side))
square.paste(image, ((side - image.width) // 2, (side - image.height) // 2))
target = Path(sys.argv[1])
if target.suffix == ".ico":
    square.resize((256, 256), Image.LANCZOS).save(target, sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
else:
    square.resize((1024, 1024), Image.LANCZOS).save(target)
