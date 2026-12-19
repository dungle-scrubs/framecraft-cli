# Recognize text locally

`framecraft ocr` gives a screenshot that did not come from `capture` the
same kind of named targets: it reads the image with macOS's on-device text
recognition, prints every recognized line as a target rectangle ready for
`create --targets` or the recipe's `targets` object, and sends no pixels
anywhere.

```sh
uv run --locked python -m framecraft ocr INPUT [--output FILE] \
    [--min-confidence X] [--timeout S]
```

## What it does

- INPUT is a project directory or a PNG or JPEG image file under the
  normal source admission rules (static, single frame, under the
  40-million-pixel limit). For a project the recipe is loaded and verified
  exactly as `validate` verifies it, and the recipe's `redactions` are
  painted onto the source before recognition, so recognized text never
  includes redacted content; recognition reads a temporary PNG that is
  removed on every exit path. The command never edits a project. To use
  the targets in an existing project, copy the entries you want into the
  recipe's `targets` object.
- Prints one JSON object on stdout:

```json
{
  "version": 1,
  "engine": "apple-vision",
  "image_size": [2400, 1626],
  "targets": {
    "text-search": { "x": 1618, "y": 205, "width": 98, "height": 29, "label": "Search" }
  },
  "lines": [ { "name": "text-search", "text": "Search", "confidence": 1.0 } ]
}
```

- `targets` has exactly the shape `create --targets` and the recipe's
  `targets` accept. Boxes are in EXIF-oriented source pixels, minimum
  edges floored and maximum edges ceiled, clipped to the image; a box with
  no positive area is dropped. Order is top to bottom, then left to
  right, by box origin. Names are `text-<slug>` with the slug and
  de-duplication rules of capture's automatic targets: the text
  lowercased, every run of characters outside `a-z0-9` folded to `-` and
  trimmed, the whole name cut to 40 characters, a repeat suffixed `-2`,
  `-3` and so on; a line whose slug is empty is named `text-line`.
  `label` is the recognized text cut to 200 characters. At most 500
  targets: later lines are dropped and `"truncated": true` is added to the
  object.
- `--min-confidence` (0 through 1, default 0.3) drops weaker lines.
  `--timeout` seconds (1 through 600, default 120) bounds the helper run.
- `--output FILE` also writes `{"version": 1, "targets": {...}}` to a new
  file (an existing file is refused, exit 2), ready for
  `create --targets`. The compact UTF-8 file can use up to 63 KiB,
  leaving 1 KiB for recipe metadata and a short brief. A longer brief
  can still push the recipe over 64 KiB. If no targets remain or the
  file would exceed 63 KiB, the command exits 2 without writing it.
  Omit `--output` to print the results even in those cases.

## The helper

Recognition runs through a small helper shipped as Swift source at
`framecraft/assets/ocr/vision_ocr.swift`. On macOS with `xcrun`
available it is compiled once with `xcrun swiftc -O` into
`$XDG_CACHE_HOME/framecraft/ocr/` (default `~/.cache/framecraft/ocr/`)
under a name derived from the source's sha256, written through a
temporary name and renamed, and reused afterwards. The
`FRAMECRAFT_OCR_HELPER` environment variable names a different executable
to run instead: one that takes an image path and prints the same JSON,
which is how other platforms plug in.

## Exit codes

- 0: one JSON object printed.
- 2: usage and input errors. A `--min-confidence` outside 0 through 1, a
  `--timeout` outside 1 through 600, an input that is neither a project
  directory nor an admissible image, a recipe or source a `validate` run
  would reject, an existing `--output` file, or an `--output` export that
  found nothing or is too large for a recipe.
- 4: environment failures. No helper available (not macOS, no `xcrun`, a
  compile failure), the helper exiting nonzero, printing invalid JSON, or
  timing out. The message says what is missing.

## Privacy and accuracy, stated plainly

- Recognition runs on this machine through Apple's Vision framework and
  uses no network.
- Results are a reading aid with errors. The prototype read "PyPI" as
  "PypI" and merged a logo into a word. Confirm a target on
  `framecraft preview PROJECT WORK.png --targets` after copying the ones
  you want into the recipe, before relying on it.
- Recognized text is not a privacy scan: nothing here decides whether the
  image's content is fit to publish. Redact first, then run `ocr`; for a
  project input the redactions are applied before recognition, but the
  project's `source` file still holds the unredacted original.
