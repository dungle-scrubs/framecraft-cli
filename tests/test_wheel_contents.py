"""Wheel-build tests: the packaged distributions carry the bundled resources.

The wheel is the shipping artifact: whatever it omits is unavailable to an
installed render. These tests build the actual wheel from the checkout and
assert the bundled arrow profile, all four variable fonts and all four
licence texts, the four style files and the OCR helper source are present
byte-for-byte, so a packaging regression fails the suite rather than a
user's install.
"""

from __future__ import annotations

import hashlib
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from tests.test_cli_subprocess import REPO

ASSETS = {
    "framecraft/assets/tapered-v1.svg": REPO / "framecraft" / "assets" / "tapered-v1.svg",
    "framecraft/assets/straight-v1.svg": REPO / "framecraft" / "assets" / "straight-v1.svg",
    "framecraft/assets/fonts/Caveat[wght].ttf": REPO
    / "framecraft"
    / "assets"
    / "fonts"
    / "Caveat[wght].ttf",
    "framecraft/assets/fonts/Caveat-OFL.txt": REPO
    / "framecraft"
    / "assets"
    / "fonts"
    / "Caveat-OFL.txt",
    "framecraft/assets/fonts/Inter[opsz,wght].ttf": REPO
    / "framecraft"
    / "assets"
    / "fonts"
    / "Inter[opsz,wght].ttf",
    "framecraft/assets/fonts/Inter-OFL.txt": REPO
    / "framecraft"
    / "assets"
    / "fonts"
    / "Inter-OFL.txt",
    "framecraft/assets/fonts/Fraunces[SOFT,WONK,opsz,wght].ttf": REPO
    / "framecraft"
    / "assets"
    / "fonts"
    / "Fraunces[SOFT,WONK,opsz,wght].ttf",
    "framecraft/assets/fonts/Fraunces-OFL.txt": REPO
    / "framecraft"
    / "assets"
    / "fonts"
    / "Fraunces-OFL.txt",
    "framecraft/assets/fonts/JetBrainsMono[wght].ttf": REPO
    / "framecraft"
    / "assets"
    / "fonts"
    / "JetBrainsMono[wght].ttf",
    "framecraft/assets/fonts/JetBrainsMono-OFL.txt": REPO
    / "framecraft"
    / "assets"
    / "fonts"
    / "JetBrainsMono-OFL.txt",
    "framecraft/assets/styles/editorial.json": REPO
    / "framecraft"
    / "assets"
    / "styles"
    / "editorial.json",
    "framecraft/assets/styles/marker.json": REPO
    / "framecraft"
    / "assets"
    / "styles"
    / "marker.json",
    "framecraft/assets/styles/midnight.json": REPO
    / "framecraft"
    / "assets"
    / "styles"
    / "midnight.json",
    "framecraft/assets/styles/studio.json": REPO
    / "framecraft"
    / "assets"
    / "styles"
    / "studio.json",
    "framecraft/assets/ocr/vision_ocr.swift": REPO
    / "framecraft"
    / "assets"
    / "ocr"
    / "vision_ocr.swift",
    "framecraft/assets/editor/index.html": REPO / "framecraft" / "assets" / "editor" / "index.html",
}


class TestWheelBundlesAssets(unittest.TestCase):
    def test_built_wheel_contains_bundled_assets(self) -> None:
        with tempfile.TemporaryDirectory(prefix="framecraft-wheel-") as temp:
            dist = Path(temp)
            build = subprocess.run(
                ["uv", "build", "--project", str(REPO), "--out-dir", str(dist)],
                capture_output=True,
                text=True,
                timeout=300,
            )
            self.assertEqual(build.returncode, 0, msg=build.stdout + build.stderr)
            wheels = sorted(dist.glob("framecraft-*.whl"))
            self.assertEqual(len(wheels), 1, msg=str(wheels))
            with zipfile.ZipFile(wheels[0]) as wheel:
                names = set(wheel.namelist())
                for member, checkout_path in ASSETS.items():
                    with self.subTest(member=member):
                        self.assertIn(member, names)
                        bundled = wheel.read(member)
                        self.assertEqual(
                            hashlib.sha256(bundled).hexdigest(),
                            hashlib.sha256(checkout_path.read_bytes()).hexdigest(),
                        )


if __name__ == "__main__":
    unittest.main()
