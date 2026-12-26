"""Exercise photo preparation in a temporary tree with generated test patterns."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import pyvips as vips

ROOT = Path(__file__).resolve().parents[1]


class TestPhotos(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for name in ("scripts", "assets/editorial", "assets/enhanced", "content",
                     "artifacts/editorial", "artifacts/listing-originals"):
            (self.root / name).mkdir(parents=True, exist_ok=True)

    def tool(self, script, expect_ok=True):
        path = self.root / "scripts" / script
        shutil.copyfile(ROOT / "scripts" / script, path)
        result = subprocess.run([sys.executable, "-B", str(path)], cwd=self.root,
                                capture_output=True, text=True, timeout=45,
                                env={**os.environ, "VIPS_CONCURRENCY": "2"})
        if expect_ok:
            self.assertEqual(result.returncode, 0, result.stderr[-400:])
        else:
            self.assertNotEqual(result.returncode, 0)

    def pattern(self, width, height):
        return vips.Image.black(width, height, bands=3).copy(interpretation="srgb")

    def check_output(self, path, size):
        result = vips.Image.new_from_file(str(path))
        self.assertEqual((result.width, result.height), size)
        self.assertFalse(result.get_typeof("exif-data"))
        self.assertFalse(result.get_typeof("orientation"))

    def test_dev_tools(self):
        requirements = (ROOT / "requirements-dev.txt").read_text().lower()
        self.assertNotIn("pillow", requirements)
        self.assertIn("pyvips-binary==", requirements)

    def test_editorial_bounds_retry_and_original(self):
        source = self.root / "artifacts/editorial/fixture-master.png"
        self.pattern(720, 2160).write_to_file(str(source))
        src = source.read_bytes()
        manifest = [{"key": "fixture", "description": "test",
                     "source": str(self.root / "assets/example.png")}]
        (source.parent / "completed.json").write_text(json.dumps(manifest))
        self.tool("prepare-editorial.py")
        row = json.loads((self.root / "content/editorial-assets.json").read_text())["assets"]["fixture"]
        self.assertEqual((row["width"], row["height"]), (600, 1800))
        self.assertEqual([item["width"] for item in row["variants"]], [480, 600])
        saved = self.root / "assets/enhanced/fixture-480.webp"
        self.check_output(saved, (480, 1440))
        stamp = saved.stat().st_mtime_ns
        self.tool("prepare-editorial.py")
        self.assertEqual(stamp, saved.stat().st_mtime_ns)
        self.assertEqual(source.read_bytes(), src)

    def test_reviewed_listing_only_and_orientation(self):
        source = self.root / "artifacts/listing-originals/15.jpg"
        image = self.pattern(720, 360)
        image.set_type(vips.GValue.gint_type, "orientation", 6)
        image.write_to_file(str(source))
        manifest = self.root / "content/listing-photos.json"
        row = {"id": "15", "sourceUrl": "https://example.invalid/image.jpg"}
        manifest.write_text(json.dumps({"photos": [row]}))
        self.tool("prepare-listing-photos.py", expect_ok=False)
        self.assertEqual(list((self.root / "assets/listing").glob("*")), [])
        row["sourceUrl"] = "https://a0.muscache.com/Hosting-47911834/original/fixture.jpg"
        manifest.write_text(json.dumps({"photos": [row]}))
        self.tool("prepare-listing-photos.py")
        for width in (480, 960, 1600, 1920):
            self.check_output(self.root / f"assets/listing/15-{width}.webp", (360, 720))

    def test_avif_covers_keep_webp(self):
        for name in ("editorial/villa-light", "enhanced/guide-transfer"):
            self.pattern(1536, 768).write_to_file(str(self.root / f"assets/{name}-1536.webp"))
        self.tool("prepare_cover_formats.py")
        for name in ("villa-light", "villa-night"):
            for w in (640, 960, 1536):
                file = self.root / f"assets/editorial/{name}-{w}.avif"
                self.assertEqual(file.read_bytes()[4:12], b"ftypavif")
                self.check_output(file, (w, w // 2))
        self.assertEqual(len(list((self.root / "assets").rglob("*.webp"))), 2)
