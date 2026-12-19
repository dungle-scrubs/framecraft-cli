#!/usr/bin/env python3
"""Render the softer-spotlight examples from a synthetic public UI fixture.

The fixture is drawn entirely from Pillow primitives: no real screenshot, no
capture, and nothing private. The script creates one framecraft project per
recipe variant through the real CLI and renders each output beside its
recipe, so every example is reproducible from this file alone.

Usage (from anywhere): python generate_examples.py OUTPUT_DIR

OUTPUT_DIR is required and must not already exist: the directory is
created exclusively as the first filesystem action, so the generator can
never overwrite an existing fixture or example, and it never writes into
its own committed artifact directory by default.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

REPO = Path(__file__).resolve().parents[2]
FIXTURE_SIZE = (480, 300)
# Focus window covering the first toggle row: its label, sublabel, and control.
FOCUS_REGION = {"x": 30, "y": 74, "width": 406, "height": 40}


def draw_fixture() -> Image.Image:
    img = Image.new("RGB", FIXTURE_SIZE, (235, 238, 242))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(
        (16, 12, 464, 288), radius=10, fill=(247, 248, 250), outline=(201, 206, 214), width=2
    )
    d.rectangle((36, 30, 250, 38), fill=(43, 47, 54))  # title text bar
    d.rounded_rectangle((428, 26, 448, 44), radius=4, fill=(227, 230, 235))  # close affordance
    for top, state in ((76, True), (146, False)):
        d.rectangle((40, top + 9, 208, top + 17), fill=(58, 63, 71))  # label bar
        d.rectangle((40, top + 24, 168, top + 29), fill=(138, 144, 153))  # sublabel bar
        track = (360, top + 2, 432, top + 26)
        if state:
            d.rounded_rectangle(track, radius=12, fill=(45, 127, 249))
            d.ellipse((412, top + 5, 428, top + 21), fill=(255, 255, 255))
        else:
            d.rounded_rectangle(track, radius=12, fill=(214, 218, 224))
            d.ellipse((364, top + 5, 380, top + 21), fill=(255, 255, 255))
    d.rounded_rectangle((40, 240, 122, 268), radius=6, fill=(45, 127, 249))  # primary button
    d.rounded_rectangle((140, 240, 222, 268), radius=6, outline=(160, 166, 175), width=2)
    return img


VARIANTS = [
    ("00-plain", "No treatment: identity framing of the fixture.", None),
    (
        "01-strong-dim",
        "Historic stronger dimming at opacity 0.55, square window.",
        {"opacity": 0.55, "regions": [dict(FOCUS_REGION)]},
    ),
    (
        "02-gentle-dim",
        "Gentle dimming at the recommended starting opacity 0.25, square window.",
        {"opacity": 0.25, "regions": [dict(FOCUS_REGION)]},
    ),
    (
        "03-blur-only",
        "Surrounding blur without dimming: opacity 0, blur_radius 5, rounded window.",
        {
            "opacity": 0,
            "blur_radius": 5,
            "regions": [dict(FOCUS_REGION, corner_radius=8)],
        },
    ),
    (
        "04-rounded-blur-gentle-dim",
        "Rounded window with surrounding blur plus gentle dimming at 0.25.",
        {
            "opacity": 0.25,
            "blur_radius": 5,
            "regions": [dict(FOCUS_REGION, corner_radius=8)],
        },
    ),
]


def run_cli(*args: str, cwd: Path) -> subprocess.CompletedProcess:
    result = subprocess.run(
        [sys.executable, "-m", "framecraft", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(REPO)},
    )
    if result.returncode != 0:
        raise SystemExit(f"framecraft {' '.join(args)} failed:\n{result.stderr}")
    return result


def main() -> None:
    if len(sys.argv) != 2:
        print("usage: generate_examples.py OUTPUT_DIR (must not already exist)", file=sys.stderr)
        raise SystemExit(2)
    out_dir = Path(sys.argv[1]).resolve()
    try:
        # Exclusive creation is the first filesystem action: an existing
        # directory is refused before any file is written.
        out_dir.mkdir(parents=True)
    except FileExistsError:
        print(
            f"refusing to write: output directory already exists: {out_dir}",
            file=sys.stderr,
        )
        raise SystemExit(2) from None
    fixture = out_dir / "fixture.png"
    draw_fixture().save(fixture, "PNG")
    manifest: dict[str, object] = {
        "fixture_sha256": hashlib.sha256(fixture.read_bytes()).hexdigest(),
        "variants": [],
    }
    with tempfile.TemporaryDirectory(prefix="framecraft-examples-") as td:
        work = Path(td)
        for name, description, spotlight in VARIANTS:
            project = work / f"proj-{name}"
            run_cli("create", str(fixture), str(project), "--brief", description, cwd=work)
            if spotlight is not None:
                recipe_path = project / "recipe.json"
                recipe = json.loads(recipe_path.read_text())
                recipe["spotlight"] = spotlight
                recipe_path.write_text(json.dumps(recipe, indent=2) + "\n")
            output = out_dir / f"{name}.png"
            run_cli("render", str(project), str(output), cwd=work)
            report_path = output.with_suffix(".report.json")
            shutil.copyfile(project / "recipe.json", out_dir / f"{name}.recipe.json")
            report = json.loads(report_path.read_text())
            manifest["variants"].append(
                {
                    "name": name,
                    "description": description,
                    "spotlight": spotlight,
                    "output_sha256": report["output_sha256"],
                }
            )
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
