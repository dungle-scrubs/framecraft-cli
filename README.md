# Framecraft

Every screenshot in your article looks like it came from the same hand.

Framecraft makes the annotated screenshots that go in a help article.
Annotate ten captures by hand in CleanShot and the padding, the arrows
and the lettering drift from one image to the next. Here you, or a coding
agent working for you, describe each image in a small JSON recipe that
names one house style, and every crop, spotlight, note and arrow is drawn
from it. The original capture is never altered, so a different crop, a
hidden email address or a moved note is one edit and a re-render.

```console
$ framecraft capture https://www.python.org search \
    --brief "Show where the site search is" \
    --target search=#id-search-field --style studio
{
  ...
  "targets": {
    "search": { "x": 1603, "y": 178, "width": 449, "height": 76 }
  },
  "style": "studio"
}
$ $EDITOR search/recipe.json    # spotlight and point at the target "search"
$ framecraft render search search.png
{ ... "output_size": [1400, 742], "native_size": [3130, 1660], "format": "PNG" }
```

![The python.org search box spotlighted, outlined and pointed at by a margin note](docs/images/search.png)

## Install

Framecraft needs Python 3.11 or later and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/dungle-scrubs/framecraft-cli.git
cd framecraft-cli
uv tool install .
framecraft --version
```

Three commands need a tool that is not a Python package:

- `capture`, `record` and `signin` need Google Chrome or Chromium.
- `record` needs `ffmpeg` on `PATH` to write `.mp4`. WebP and GIF do not.
- `ocr` needs macOS with the Xcode command line tools.

## Usage

### Capture a page and point at a control

`capture` loads the URL in a private headless Chrome and saves each
element you name as a target. The recipe then refers to the target by
name. Add these fields to the recipe from the `studio` capture above.

```json
"spotlight": { "regions": [ { "target": "search", "outset": 16, "corner_radius": 14 } ] },
"shapes":    [ { "preset": "focus", "target": "search", "outset": 16 } ],
"arrows":    [ { "tail": { "x": 20, "y": 20 },
                 "tip": { "target": "search", "anchor": "center" },
                 "style": "default" } ]
```

The arrow starts at (20, 20) and points to the center of the search box.
Change `tail` to move the starting point. To make an arrow follow a note,
use a [linked arrow](docs/recipe.md#linked-arrows).

Add `--auto-targets` to `capture` to name links, buttons and inputs on the page.

When the page scrolls inside a panel and not as a whole, add
`--expand '#panel'` to capture that panel at its full height.

For a page behind a login, run `framecraft signin DIR URL` once. Sign in
in the Chrome window that opens, then quit that Chrome. After that, add
`--profile DIR` to `capture` or `record`.

### Hide something before the image leaves your machine

A redaction replaces source pixels before any other layer reads them.
Use `fill` for anything sensitive. `pixelate` keeps block averages, so
short text can be recovered from it.

```json
"redactions": [
  { "x": 400, "y": 120, "width": 300, "height": 40, "mode": "fill", "color": "#1E1A16" }
]
```

The project's `source` file still holds the original. Share renders, not
project folders.

### Frame a screenshot you already have

```sh
framecraft create screenshot.png settings --brief "Show the embed toggle"
framecraft preview settings grid.png --source
framecraft ocr settings
```

`preview` writes a copy with a labelled source-pixel grid, so coordinates
can be read off it. On macOS, `ocr` prints every visible label with its
box, in the shape the recipe's `targets` accept. Text recognition makes
mistakes, so confirm a box with `preview --targets` before relying on it.

### Keep every image in an article consistent

A style is a JSON file of named presets. A recipe names the style once,
and each note, badge, shape and arrow takes a preset.

```sh
framecraft styles                      # marker, editorial, midnight, studio
framecraft batch article.json          # render every project in one call
```

To change a style for one article, save `framecraft styles studio` as
`PROJECT/styles/studio.json` and edit it.

### Show a before and an after

```sh
framecraft compose pair.json pair.png
```

`pair.json` lists two to twelve finished images, a `row` or `column`
layout, a gap, padding and a background.

### Record a short how-to

```sh
framecraft record steps.json search.webp
```

`steps.json` is a linear script: `click`, `type`, `press`, `scroll`,
`hover`, `wait` and `caption`. The output is an animated WebP, GIF or
MP4 with a visible pointer.

### Adjust a position by hand

```sh
framecraft edit settings
```

`edit` serves one page on `127.0.0.1` that shows the render. Drag a note,
badge, shape or arrow endpoint and the two changed numbers are written
back to `recipe.json`.

## Reference

| Command                       | What it does                                              |
| ----------------------------- | --------------------------------------------------------- |
| `create IMAGE PROJECT`        | Start a project from a PNG or JPEG                        |
| `capture URL PROJECT`         | Start a project from a web page, with named targets       |
| `render PROJECT OUTPUT`       | Write a PNG, JPEG or WebP and a paired `.report.json`     |
| `batch MANIFEST`              | Render every project a manifest lists                     |
| `compose COMPOSITION OUTPUT`  | Join finished images into one                             |
| `record SCRIPT OUTPUT`        | Record a scripted page session                            |
| `signin PROFILE URL`          | Open Chrome on a kept profile so you can sign in once     |
| `preview PROJECT OUTPUT.png`  | Write a gridded working copy                              |
| `validate`, `measure`         | Print geometry and label bounds without rendering         |
| `palette`, `colors`           | Print sampled colour facts for styling choices            |
| `ocr INPUT`                   | Print recognized text as targets (macOS)                  |
| `styles [NAME]`               | List the bundled styles or print one                      |
| `edit PROJECT`                | Serve the local position editor                           |

Every command prints one JSON object on stdout. Exit codes:

| Code | Meaning                                                                 |
| ---- | ----------------------------------------------------------------------- |
| 0    | Success                                                                 |
| 2    | Usage error, or a recipe, manifest or script the command rejects        |
| 3    | `batch` ran and at least one entry failed                               |
| 4    | A needed tool is missing or failed: Chrome, `ffmpeg` or the OCR helper  |

`render` refuses to overwrite an output unless you pass `--force`.

Privacy: `capture` and `record` load the URL you give them, logged out,
in a fresh browser profile. With `--profile DIR` they run Chrome on a
profile that `signin` keeps, with your sessions in it, so treat that
directory as a credential. `signin` opens its URL in a visible Chrome.
Every other command is offline. `ocr` runs on
your machine. No command decides whether an image is safe to publish, and
each report says so with `content_review: "not_performed"`.

Full references:

- [How to use each command](docs/usage.md)
- [Recipe fields](docs/recipe.md)
- [Styles](docs/styles.md)
- [Capture](docs/capture.md)
- [Text recognition](docs/ocr.md)
- [Compositions](docs/compose.md)
- [Recordings](docs/record.md)
- [Editor](docs/editor.md)

## Development

This repository contains a source snapshot of Framecraft 0.1.0. To run
the CLI tests and check formatting from the checkout, use

```sh
uv sync --locked
uv run --locked python -m unittest discover -s tests -v
uv run --locked ruff check .
uv run --locked ruff format --check .
```

Tests that need Chrome, ffmpeg or the macOS OCR helper skip when the
tool is absent.

## Status

- `capture --full-page` can repeat sticky headers and miss lazily loaded
  content.
- `capture` and `record` work on web pages only. There is no desktop or
  native-app capture.
- A linked arrow is always straight.

## License

MIT. See [LICENSE](LICENSE).
