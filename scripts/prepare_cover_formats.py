"""Mechanical AVIF encoding of existing selected cover photos; no visual retouch."""
from pathlib import Path
import pyvips as vips
ROOT=Path(__file__).resolve().parents[1]
for name,source in [('villa-light','assets/editorial/villa-light-1536.webp'),('villa-night','assets/enhanced/guide-transfer-1536.webp')]:
    image = vips.Image.webpload(str(ROOT / source)).colourspace('srgb').extract_band(0, n=3)
    for width in [640,960,1536]:
        resized = image.resize(width / image.width, kernel='lanczos3')
        resized.heifsave(str(ROOT / f'assets/editorial/{name}-{width}.avif'),
                        compression='av1', Q=60, effort=3, keep='none')
print('Six AVIF cover variants written; original WebP files remain the fallback.')
