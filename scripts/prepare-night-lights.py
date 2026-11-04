"""Cut the lit windows and lamps out of the approved night photograph.

The homepage closes by dimming that photograph and switching its own lights back on.
This keeps only pixels from the source (warm or very bright areas, with a soft edge),
so the finished frame is the original photograph. Nothing is painted in.
"""
import json
from pathlib import Path
from PIL import Image, ImageChops, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
SOURCE_KEY = 'guide-transfer'
KEY = 'motion-night-lights'
registry_path = ROOT / 'content/editorial-assets.json'
registry = json.loads(registry_path.read_text())
source = registry['assets'][SOURCE_KEY]
output = ROOT / 'assets/motion'
output.mkdir(exist_ok=True)

with Image.open(ROOT / source['full'].lstrip('/')) as opened:
    photo = opened.convert('RGB')
red, _, blue = photo.split()
luminance = photo.convert('L')
# Lamps and windows are warm; pool and floor lights are simply very bright.
warmth = ImageChops.subtract(red, blue).point(lambda v: 64 + round(191 * max(0, min(1, (v - 8) / 50))))
lit = ImageChops.multiply(luminance.point(lambda v: round(255 * max(0, min(1, (v - 118) / 80)))), warmth)
hot = luminance.point(lambda v: round(255 * max(0, min(1, (v - 200) / 40))))
matte = ImageChops.lighter(lit, hot).filter(ImageFilter.GaussianBlur(1.5))
glow = matte.filter(ImageFilter.GaussianBlur(9)).point(lambda v: min(255, round(v * 1.4)))
layer = photo.copy()
layer.putalpha(ImageChops.lighter(matte, glow))

w, h = layer.size
variants = []
for width in (480, 960, w):
    filename = f'night-lights-{width}.webp'
    resized = layer if width == w else layer.resize((width, round(h * width / w)), Image.Resampling.LANCZOS)
    resized.save(output / filename, 'WEBP', quality=80, method=6)
    variants.append({'width': width, 'url': f'/assets/motion/{filename}'})

registry['assets'][KEY] = {
    'source': source['full'],
    'description': 'Lit windows, lamps and pool lights cut from the night photograph for the homepage closing',
    'method': 'luminance-matte',
    'provenance': 'scripts/prepare-night-lights.py',
    'src': variants[1]['url'],
    'full': variants[-1]['url'],
    'width': w, 'height': h, 'variants': variants,
}
registry_path.write_text(json.dumps(registry, ensure_ascii=False, indent=2) + '\n')
print(f'Prepared the night lights layer from {SOURCE_KEY}; the source photograph is unchanged.')
