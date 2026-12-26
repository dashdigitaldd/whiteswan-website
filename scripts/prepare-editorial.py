"""Resize/compress selected built-in image edits; does not perform creative edits.

Run after the image-edit pass has saved artifacts/editorial/completed.json.
Generation masters stay ignored. Publish only WebP renditions and provenance.
"""
from pathlib import Path
import json
import shutil
import pyvips as vips

ROOT = Path(__file__).resolve().parents[1]
completed = json.loads((ROOT/'artifacts/editorial/completed.json').read_text())
assets = {}
for item in completed:
    key = item['key']
    master = ROOT/f'artifacts/editorial/{key}-master.png'
    if not master.exists():
        shutil.copyfile(item['output'], master)
    output = ROOT/'assets/enhanced'
    output.mkdir(exist_ok=True)
    # Orient once and shrink to fit, even for a very tall master.
    original = vips.Image.thumbnail(str(master), 1536, height=1800, size='down')
    original = original.colourspace('srgb').extract_band(0, n=3).copy_memory()
    w, h = original.width, original.height
    variants = []
    for width in sorted(set([min(480,w),min(960,w),w])):
        name = f'{key}-{width}.webp'
        path = output/name
        if not path.exists():
            im = original.resize(width / w, kernel='lanczos3')
            im.webpsave(str(path), Q=82, effort=6, keep='none')
        variants.append({'width':width,'url':f'/assets/enhanced/{name}'})
    assets[key] = {'source':str(Path(item['source']).relative_to(ROOT)),
        'description':item['description'], 'method':'built-in-image-edit',
        'src':next((v['url'] for v in variants if v['width']==min(960,w)),variants[-1]['url']),
        'full':variants[-1]['url'],'width':w,'height':h,'variants':variants}
assets['listing-2569961419'] = {
    'source':'assets/listing/2569961419-1920.webp',
    'description':'The sunlit villa and private pool',
    'method':'built-in-image-edit',
    'src':'/assets/editorial/villa-light-960.webp',
    'full':'/assets/editorial/villa-light-1536.webp','width':1536,'height':1024,
    'variants':[{'width':w,'url':f'/assets/editorial/villa-light-{w}.webp'} for w in [640,960,1536]],
}
(ROOT/'content/editorial-assets.json').write_text(json.dumps({'edited_at':'2026-09-18','assets':assets},ensure_ascii=False,indent=2)+'\n')
print(f'Prepared {len(assets)} curated image assets.')
