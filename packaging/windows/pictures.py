"""The pictures of the Windows installer: python packaging/windows/pictures.py <folder>

The tall one stands left on the first and the last page, the small one at the top right of the
others; each in the sizes Inno Setup asks for from 100 % to 200 % (WizardImageFile)."""
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

STATIC = Path(__file__).resolve().parents[2] / "app/static"
TALL = [(164, 314), (192, 386), (246, 459), (273, 556), (328, 604)]
SMALL = [55, 64, 83, 92, 110, 119, 138]
GROUND, GREEN = (24, 24, 27), (34, 197, 94)
GENERA = "Magdalis Phyllobius Cossonus Apion Ceutorhynchus Barypeithes Acalles Liparus Lixus Anthonomus " \
         "Polydrusus Dorytomus Hylobius Curculio Tanymecus Cleonis Otiorhynchus Sitona Hypera".split()


def font(style: str, size: float) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(STATIC / f"fonts/FiraSansCompressed-{style}.ttf"), round(size))


def tall(width: int, height: int) -> Image.Image:
    """Drawn four times as large; the parts keep their size, only the rain gets longer."""
    w, h = width * 4, height * 4
    u, chance = w / 164, random.Random(3)
    picture = Image.new("RGB", (w, h), GROUND)
    for i in range(9):                                      # genera and bits falling down
        text = "   ".join(f"{chance.choice(GENERA)}  {chance.getrandbits(5):05b}" for _ in range(9))
        strip = Image.new("L", (h * 2, round(20 * u)))
        ImageDraw.Draw(strip).text((-chance.randrange(h // 2), 0), text, font=font("Italic", 13 * u), fill=255)
        strip = strip.crop((0, 0, h, strip.height)).rotate(-90, expand=True)
        strength = chance.uniform(.2, .75)
        colour = (244, 244, 245) if i % 4 == 1 else GREEN
        picture.paste(colour, (round((4 + i * 18) * u), 0), strip.point(lambda v: round(v * strength)))
    side, middle = round(88 * u), round(h * .42)            # the rain fades behind the icon and the name
    veil = Image.new("L", (w, h))
    ImageDraw.Draw(veil).rectangle((-w, middle - 66 * u, w * 2, middle + 122 * u), fill=250)
    picture.paste(GROUND, (0, 0), veil.filter(ImageFilter.GaussianBlur(14 * u)))
    glow = Image.new("L", (w, h))
    box = ((w - side) / 2, middle - side / 2, (w + side) / 2, middle + side / 2)
    ImageDraw.Draw(glow).rounded_rectangle(box, 18 * u, fill=120)
    picture.paste(GREEN, (0, 0), glow.filter(ImageFilter.GaussianBlur(9 * u)))
    icon = Image.open(STATIC / "collection_icon_green_rim.png").convert("RGBA").resize((side, side), Image.LANCZOS)
    picture.paste(icon, (round(box[0]), round(box[1])), icon)
    draw = ImageDraw.Draw(picture)
    draw.text((w / 2, middle + 68 * u), "EntoMatrix", font=font("Bold", 29 * u), fill=(250, 250, 250), anchor="mm")
    for line, text in enumerate(("A collection management system", "for personal insect collections")):
        draw.text((w / 2, middle + (88 + 13 * line) * u), text, font=font("Regular", 11 * u), fill=(190, 190, 198), anchor="mm")
    return picture.resize((width, height), Image.LANCZOS)


def small(side: int) -> Image.Image:
    """On white, as the head of the page is; a .bmp has no transparency there."""
    icon = Image.open(STATIC / "collection_icon_green_rim.png").convert("RGBA").resize((side, side), Image.LANCZOS)
    picture = Image.new("RGB", (side, side), "white")
    picture.paste(icon, (0, 0), icon)
    return picture


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    for size in TALL:
        tall(*size).save(folder / f"tall-{size[0]}.bmp")
    for side in SMALL:
        small(side).save(folder / f"small-{side}.bmp")
