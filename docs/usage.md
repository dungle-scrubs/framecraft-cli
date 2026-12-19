# How to use framecraft

A `framecraft` project keeps an exact screenshot and an editable recipe
together. You render a new PNG each time the recipe changes. The CLI does not
read the brief, choose coordinates, or call a model: a human or coding agent
edits the JSON recipe.

## Create a project

```sh
uv run --locked python -m framecraft create screenshot.png my-project \
  --brief "Visual proof that the dashboard filters the right rows."
```

An optional `--style NAME` names a bundled style in the new recipe (see
[List and print styles](#list-and-print-styles)):

```sh
uv run --locked python -m framecraft create screenshot.png my-project \
  --brief "..." --style studio
```

The command writes `"style": "studio"` into `recipe.json` and omits
nothing else: the identity `background` stays, so removing the style line
later still leaves a valid recipe. An unknown bundled name exits 2.

An optional `--targets FILE` writes named target rectangles into the new
recipe. The file is JSON with exactly `version` (1) and `targets`: an
object mapping a name to a source rectangle plus an optional `label`, as
[the recipe reference](recipe.md#named-targets) specifies. The file is
validated against the image before anything is written, so a rectangle
outside the image exits 2 and leaves no project. A `framecraft capture`
project writes the same field from the page's element boxes.

If an indented recipe with named targets exceeds 64 KiB, `create` and
the editor try compact UTF-8 JSON. Both keep every target and label
and reject a recipe that still exceeds 64 KiB.

The command writes two files in `my-project`:

- `source`: the original PNG or JPEG bytes, copied verbatim.
- `recipe.json`: the editable recipe (see [recipe.md](recipe.md)).

The CLI prints the recipe it wrote as one JSON object on stdout. The brief
must be nonblank, and its serialized recipe must fit within 64 KiB. The image
must be a supported static PNG or JPEG. The project directory must not exist.

## Edit the recipe

Open `my-project/recipe.json` in any text editor. Change `crop`, `padding`,
or `background` to frame the source the way you want. Coordinates are in
the EXIF-oriented source's native pixels. To remove sensitive pixels for
real, add the optional `redactions` array: source-anchored rectangles
that are painted onto the source before anything else reads them, either
with one opaque `fill` colour or as `pixelate` blocks. Only `fill`
removes all information; a `pixelate` keeps the block averages and stays
readable. To direct attention while keeping
context, add the optional `spotlight` object: an opacity from 0 through 1
and source-pixel focus rectangles that stay clear while the rest of the
cropped pane is dimmed toward an optional `color` (white gives a light
wash), with optional per-window rounded corners and an optional
surrounding blur that sharpens the same focus windows. To point
at an exact control, add the optional `arrows`
array: ordered `tail`/`tip` point objects in the same source pixels that
render as arrows above the screenshot and spotlight. Each arrow either
keeps the fixed legacy black-and-white form or carries an explicit `style`
object that renders one of the two packaged templates: `tapered-v1`, the
default look, whose tail narrows to 42% of the shaft width, or
`straight-v1`, the uniform-width companion with the same rigid head, for
diagrams and dense UI where the tapered tail reads as too thin. Both
accept the same fields - color, width, head size, curvature, corner
rounding, white border, and glow - and one recipe may mix them. An arrow may also be linked: instead of
authored endpoints it names a note group (your `texts` and `badges` by
index), a source `target` rectangle, a clear `gap` and a `style`, and the
renderer aims a straight arrow from the group's center to the target's
center on every render. Moving the note then re-aims the arrow, and the
target, the gap and the style stay as written. To outline, tint or
underline a region, add the optional `shapes` array: rectangles and
ellipses with a fill, a centred stroke, and a pane or canvas layer, or
lines between two points with a round or butt cap, painted above the
spotlight. A fill may set `blend: "multiply"` to work as a highlighter:
the colour multiplies into the covered pixels, so text underneath stays
dark and legible. To drop a small foreign picture onto the canvas - a
logo, a cursor, a sticker, a small inset - add the optional `images`
array: entries name a PNG or JPEG asset under `my-project/assets/` by
bare file name and place it at a corner with a painted width. To repaint
the five overlay layers in a different sequence, add the optional
`order` array naming shapes, images, arrows, badges and texts in the
order to paint, first at the bottom. To number
steps, add the optional `badges` array: filled circles with one to three
centred characters in any bundled font, painted above the arrows. To
present the screenshot as a browser window, add `chrome` inside `frame`:
a light or dark title bar with traffic lights and an optional address
pill, drawn in the top padding (which must be at least as tall as the
bar). To grow the canvas to an aspect ratio, add the optional `aspect`
object: a target `width` and `height` with optional `align_x` and
`align_y`. It adds padding, so it never crops and never moves anything.
To name source rectangles once and reference them wherever the recipe
takes a rectangle or a point (a crop, a spotlight region, a linked
arrow's target, a badge position), add the optional `targets` object and
write `{ "target": "name", "outset": 12 }` or
`{ "target": "name", "anchor": "top-right" }` in place of the
coordinates; see [the recipe reference](recipe.md#named-targets) for the
rules. To publish at a smaller size, add the optional `export` object: a
`scale`, a `max_width`, or a lossy `quality`. The finished canvas is
resampled once, and the output path's suffix picks the format.
See [recipe.md](recipe.md) for the exact field rules of every layer.

To name a house style once and let its values fill the defaults, add the
optional top-level `style` field: a bundled style name (`"style":
"studio"`) or an object with a `scale` for a different capture density
(`{"name": "studio", "scale": 0.5}` for a 1x capture). The style may
supply the `background` and `frame`, fill the `spotlight` treatment, and
its named presets may fill `texts`, `badges` and `shapes` entries through
`"preset": "<name>"` and an arrow's `style` through a preset name string
or `{"preset": "<name>", ...}` overrides. A project style in
`my-project/styles/<name>.json` overrides a bundled style of the same
name. See [recipe.md](recipe.md#styles-and-presets) for the exact rules
and [styles.md](styles.md) for the bundled preset values.

An identity recipe keeps the whole image with zero padding and a white
background. Edit it to choose the framing you want.

## Adjust positions in the preview editor

Placing a note is a guess, render, look, adjust loop through JSON. When a
person wants to move things by hand instead, one command serves the real
render with draggable outlines:

```sh
uv run --locked python -m framecraft edit my-project
```

The command binds `127.0.0.1` only, on a free port (`--port N` picks
one), prints one JSON line with the token-gated URL, opens the default
browser (`--no-open` suppresses that), and runs until interrupted. Every
request needs the printed session token, so nothing else on the machine
can drive it. The page shows the composition scaled to fit, one outline
per positioned thing - text notes, badges, image overlays, rect and
ellipse shapes, direct arrow endpoints, spotlight regions and redactions
- and dragging an outline, or nudging it with the arrow keys, writes only
that item's position numbers back into `my-project/recipe.json` in place,
after validating the result exactly as `validate` does. Items whose
position is a target reference, and linked arrows (whose endpoints follow
their note), are outlined as fixed. The page polls the recipe every
second, so edits made in a text editor or by an agent appear on their own.
An agent does not need the editor; it is the way for a person to adjust
positions by hand. The page, the API and the undo contract live in
[editor.md](editor.md).

## Capture a web page

When the subject is a live web page rather than an existing screenshot,
one command makes the project:

```sh
uv run --locked python -m framecraft capture https://example.com/settings my-project \
  --brief "Where the setting lives." --auto-targets
```

`capture`, `record` and `signin` are the three commands that use the
network and run a browser; `signin` opens the URL in a visible Chrome.
`capture` loads the URL in a private headless Chrome (logged out, fresh
profile), takes a PNG screenshot, and creates the project `create` would,
with the page's element boxes recorded as the recipe's `targets` and a
`capture.json` describing the capture. Environment failures (Chrome not
found, Chrome exiting, a navigation error, a timeout) exit 4; usage and
validation failures exit 2. The full flag list, the target naming rules
and the limits (sticky headers repeating in full-page captures, lazy
content, inner scroll containers) live in
[capture.md](capture.md). A page that scrolls inside a panel rather than
inside the document is captured with `--expand CSS`, which lays the page
out so that the panel shows all of its content.

## Record a page interaction

When the subject is a few seconds of motion - click here, type this, see
the result - one command plays a script against a private headless Chrome
and writes a short animation:

```sh
uv run --locked python -m framecraft record script.json out/demo.webp
```

The script is strict JSON naming one page URL and a linear list of steps
(`wait`, `click`, `hover`, `type`, `press`, `scroll`, `caption`), with a
visible pointer and optional caption styling; the output ends in `.webp`,
`.gif` or `.mp4` and carries a paired `.report.json` under render's
exclusive-creation and `--force` rules. `record` uses the network and
runs a browser exactly like `capture` (logged out, fresh profile), and
shares its exit codes: 2 for usage and script errors, 4 for environment
failures (Chrome missing or failing, a selector that never appears, a
step timing out, ffmpeg missing for `.mp4`). The script reference, the
fixed timeline, the output formats and the limits live in
[record.md](record.md).

## Sign in for pages behind a login

`capture` and `record` load pages logged out, in a fresh temporary profile.
For a page behind a sign-in, sign in once into a profile framecraft keeps,
then name that profile on every capture and record:

```sh
uv run --locked python -m framecraft signin ~/.framecraft-profiles/work \
    https://example.com/login
uv run --locked python -m framecraft capture https://example.com/settings \
    my-project --brief "Where the setting lives." \
    --profile ~/.framecraft-profiles/work
```

`signin` opens one ordinary, visible Chrome window on that profile - no
headless flag, no automation markers, because sites refuse sign-in to a
browser that reports automation. You sign in, quit that Chrome (Cmd+Q on
macOS; Ctrl-C and SIGTERM finish too), and the command prints the
profile's path.
`capture --profile DIR` and `record --profile DIR` then run headless on
that profile, so their requests carry its sessions; a site can still
refuse a headless browser. The profile is never deleted, though Chrome
may have written to it. The profile directory holds the
session cookies of every site
signed in there, so treat it as a credential and keep it out of
repositories and project folders. Deleting the directory removes those
sessions from this machine. A signed-in page shows account details, so
redact with `fill` before sharing a render. The full profile contract, the
in-use refusal and the limits live in
[capture.md](capture.md#capture-a-page-behind-a-sign-in).

## Recognize text in an existing screenshot

When the subject is a screenshot rather than a live page, its controls
have no captured boxes. One command reads the visible text locally:

```sh
uv run --locked python -m framecraft ocr screenshot.png
uv run --locked python -m framecraft ocr my-project --output targets.json
```

`ocr` recognizes text on this machine through Apple's Vision framework,
with no network, and prints the lines as named targets in exactly the
shape `create --targets` takes. Use `--output FILE` to save a nonempty
target list of up to 63 KiB. Omit it to see empty or larger results on
stdout. For a project, `ocr` verifies the recipe as `validate` does and
applies the recipe's `redactions` before recognition. Check the boxes
with `preview --targets` before relying on them. See [ocr.md](ocr.md)
for naming rules, file limits and the recognition helper.

## Render

```sh
mkdir -p out
uv run --locked python -m framecraft render my-project out/article.png
```

The command:

- Verifies the source's sha256, oriented size, and format match the recipe.
- Refuses to render if the source has been replaced or its dimensions
  changed.
- Crops the original pixels with no resampling and builds the canvas: a
  solid or gradient background, an optional frame shadow, the optional
  browser chrome bar, then the pane with optional rounded corners, alpha
  composited once.
- Paints the redactions onto the source before the crop, so every later
  layer sees only redacted pixels.
- Optionally blurs and then dims only the pane when a spotlight is present.
- Paints the five overlay layers above the pane and spotlight, in the
  recipe's `order` (shapes, images, arrows, badges, texts by default):
  shapes in recipe order, then image overlays from `assets/`, then
  arrows (legacy and styled forms alike) clipped to the pane or to the
  whole canvas for `layer: "canvas"` ink, then badges, then text notes
  last, in recipe order, from the bundled fonts - and writes an RGB
  image.
- Resamples the finished canvas once, with LANCZOS, when an `export`
  object asks for a smaller size.
- Writes `out/article.report.json` next to the output.

The output path's suffix picks the format, case-insensitively: `.png`,
`.jpg` and `.jpeg` (JPEG), and `.webp`. Any other suffix rejects.

Both files must not exist yet. Render refuses to overwrite the output, the
report, or any alias to a project artifact. Pass `--force` to replace an
existing output and report; a forced render still refuses the project's
own `source` and `recipe.json`, and a directory at either path. On failure
mid-render, any partial files created by that invocation are removed and
pre-existing files are left unchanged. Writes reserve new paths
exclusively and never use deterministic `.tmp` paths; a forced render
writes sibling temporary files and replaces the targets only after every
write succeeded. Pair publication is not crash-atomic.

## Render an article in one batch

Every image of an article, in one call:

```sh
mkdir -p out
cat > article.json <<'JSON'
{
  "version": 1,
  "renders": [
    { "project": "01-open-settings", "output": "out/01-open-settings.png" },
    { "project": "02-enable-embed", "output": "out/02-enable-embed.webp" }
  ]
}
JSON
uv run --locked python -m framecraft batch article.json
```

The manifest is UTF-8 JSON of at most 64 KiB with exactly `version` (1)
and `renders`: a nonempty array of at most 200 objects, each with exactly
`project` and `output`, both nonempty strings. Relative paths resolve
against the manifest's directory, so the command works from any working
directory. Duplicate keys, unknown fields, and two entries whose outputs
resolve to the same path reject with exit code 2 before anything renders.
The same check applies to report paths, even with `--force`. For example,
`out/hero.png` and `out/hero.webp` both need `out/hero.report.json`.
Give them different names or place them in separate directories.
An unsupported output format fails only its own entry.

Each entry renders exactly as `framecraft render PROJECT OUTPUT` would,
with `--force` passed through to every entry. One entry failing does not
stop the others. The command prints one JSON object on stdout:

```json
{
  "rendered": [
    { "project": "01-open-settings", "output": "out/01-open-settings.png",
      "report": "out/01-open-settings.report.json",
      "output_sha256": "...", "output_size": [1280, 800] }
  ],
  "failed": [
    { "project": "02-enable-embed", "output": "out/02-enable-embed.webp",
      "error": "..." }
  ]
}
```

Both arrays hold their entries in manifest order, with `project` and
`output` as written in the manifest. Exit status 0 means every entry
rendered. Exit status 3 means the manifest was valid but at least one
entry failed: the JSON summary still prints on stdout, and each failure
also prints one `framecraft: PROJECT: ERROR` line on stderr. Exit status 2
is a malformed manifest or a usage error.

## Compose finished images into one

A before-and-after pair, or a short sequence of steps, joined into one
image:

```sh
uv run --locked python -m framecraft compose pair.json out/before-after.png
```

The composition file names 2 through 12 finished images and joins them at
native size onto a solid or gradient background, in order, left to right
for `layout: "row"` and top to bottom for `layout: "column"`, with a `gap`
between neighbours and a `padding` on every side. Images smaller than the
largest sit on the cross axis per `align` (`start`, `center`, `end`).
Output format, `export` scaling, `--force`, exclusive creation and the
paired `.report.json` behave as in render; the output and report never
replace an input image or the composition file itself. The full field
rules, the placement arithmetic and the report contract live in
[compose.md](compose.md).

## Inspect palette facts (read-only)

While choosing an arrow's styling, you can ask for factual sampled colors
around one saved arrow:

```sh
uv run --locked python -m framecraft palette my-project --arrow 0
uv run --locked python -m framecraft palette my-project --arrow 0 --color '#2E5AAC'
```

`--arrow` is the required zero-based index into the recipe's `arrows`
array. `--color` is an optional candidate color (`#RRGGBB`), defaulting to
the preferred red `#E5484D`. The command verifies the project exactly like
render, samples the same pre-arrow composite render uses (verified source,
crop, alpha composited once onto the background, spotlight applied, no
arrows and no padding), and prints one deterministic JSON object to stdout.
It writes nothing: recipe, source, and exports stay byte-identical.

The output carries `version`, `source_sha256`, `recipe_sha256`,
`template_sha256` (the packaged profile hash for a styled arrow, `null` for
legacy), `arrow_index`, the normalized uppercase `candidate_color`, a
`sampling` object, `path_palette` with `other_path_sample_count`,
`target_palette`, and the separate `path_min_contrast` and
`target_min_contrast` minima. `sampling` states the exact scope
(`visible_pre_arrow_composite`), 64 centerline steps along the renderer's
actual guide (the derived shaft plus rigid head axis for styled arrows, the
straight tail-tip segment for legacy), the +/-6 native-pixel lateral
offsets, the inclusive 9x9 tip neighborhood (radius 4), half-up pixel
rounding, the deduplicated sample counts, and whether the tip is inside the
visible crop. `path_palette` summarizes up to eight colors sorted by count
descending then hex ascending, with `other_path_sample_count` disclosing
what the summary omitted; `target_palette` lists every distinct sampled
target color with no share cutoff, so a rare small target color survives.
Contrasts use standard sRGB relative luminance
(`(max(L1,L2)+0.05)/(min(L1,L2)+0.05)`); an empty or hidden population
reports `null` instead of an invented value.

These are sampled facts, not every-pixel coverage, semantic target
detection, a pass/fail verdict, or a color choice. There is no threshold and
no winner: read the facts, look at the actual image, and pick the styling
yourself.

## Inspect crop colours (read-only)

Before choosing a background or an accent colour, read what the cropped,
redacted pane actually holds:

```sh
uv run --locked python -m framecraft colors my-project
uv run --locked python -m framecraft colors my-project --count 16
```

The command verifies the project exactly like render (source integrity
included), reads only the redacted pixels of the crop, and prints one
JSON object: `source_sha256`, `recipe_sha256`, `scope`
(`"redacted_crop"`), `pixel_count`, `colors` and `edge_colors`. Each
entry carries `hex`, `share` (a fraction rounded to 4 decimals) and
`luminance` (sRGB relative luminance rounded to 4 decimals), sorted by
share descending then hex ascending. `colors` holds the N (`--count`,
default 8, integer 1 through 32) most common colours after quantizing
each channel to its top 4 bits, so near colours share one bucket and the
reported hex is that bucket's mean, rounded per channel. `edge_colors`
holds the same summary, top 4, over the outermost 4 pixel ring of the
crop - the colours the pane's border meets. Facts only, no
recommendation: pair them with your own reading of the image, and
prefer a background whose colours and luminance sit away from both the
pane's dominant colours and its edge colours. The command writes
nothing.

## Validate geometry (read-only)

A quick check that a project resolves, without rendering anything:

```sh
uv run --locked python -m framecraft validate my-project
uv run --locked python -m framecraft validate my-project --expanded
```

The command loads the recipe, verifies the source exactly as render does
(including the sha256 integrity check) and resolves linked arrows, so any
failure render would report before painting exits 2 with the same message
render prints. On success it prints one JSON object:

- `valid`: always `true` on success.
- `source_size`: the EXIF-oriented source's `[width, height]`.
- `canvas`: the output canvas as a source-pixel rectangle, effective
  padding included (an `aspect` object grows it).
- `pane`: the crop rectangle, the same values the recipe's `crop` carries.
- `output_size`: the final export size, after any `export` scaling.

With `--expanded` the object also carries `recipe`: the expanded recipe
object the parser accepted, with the style's values merged in and the
`style` and `preset` references themselves removed. It writes nothing:
recipe, source, styles and exports stay byte-identical.

## Measure label bounds (read-only)

To place notes, check overlaps and size note groups before writing arrows:

```sh
uv run --locked python -m framecraft measure my-project
```

The command verifies the project exactly like `validate`, then prints
where every label paints, in source pixels. It reports:

- `canvas` and `pane`: the same rectangles `validate` prints.
- `texts`: one entry per text note, in recipe order, with its `index`, its
  `bounds` (the complete ink extent - glyphs, plate, underline, glow -
  from the same layout the painter uses, converted to source pixels and
  rounded outward to integers), its `line_count` (wrapped lines included,
  `\n` lines and `max_width` wrapping alike), `inside_canvas` (true when
  the bounds lie wholly inside the canvas) and `overlaps_pane` (true when
  the bounds and the crop share positive area).
- `badges`: one entry per badge with `index`, `bounds` (disc, border and
  glyphs), `inside_canvas` and `overlaps_pane`.
- `images`: one entry per image overlay with `index`, `bounds` (its
  corner and painted size), `inside_canvas` and `overlaps_pane`.
- `overlaps`: every unordered pair of labels whose bounds share positive
  area, in index order, texts before badges before images, as `{"a": "texts[2]",
  "b": "badges[0]"}` entries.
- `targets`: the recipe's named target rectangles as stored, labels
  included, when the recipe has them; without `targets` there is no such
  key.

`texts`, `badges` and `images` are empty arrays when the recipe has none. These are
bounding-box facts, not a verdict: there is no threshold and no advice.
The command writes nothing.

## List and print styles

The bundled styles and their preset names, or one bundled style's JSON
object:

```sh
uv run --locked python -m framecraft styles
uv run --locked python -m framecraft styles studio
```

`styles` prints `{"styles": [{"name": ..., "presets": {"texts": [...],
"arrows": [...], "badges": [...], "shapes": [...]}}]}` for the bundled
styles, sorted by name. `styles NAME` prints that bundled style's JSON
object unchanged, so it can be saved to `PROJECT/styles/NAME.json` and
edited into a custom style. An unknown name exits 2. The command reads
only the packaged files and writes nothing. See [styles.md](styles.md).

## Preview with a coordinate grid

A working aid for picking source-pixel coordinates, never an export:

```sh
uv run --locked python -m framecraft preview my-project out/preview.png
uv run --locked python -m framecraft preview my-project out/grid.png --source --grid 100
```

The command writes one PNG the agent can read: the composition downscaled
to at most `--max-width` pixels wide (integer 200 through 8000, default
1600, never upscaled) with a labelled source-pixel grid on top. In the
default `composition` mode it renders the full recipe exactly as render
does (all layers, before `export` scaling). With `--source` it shows the
whole EXIF-oriented source with only `redactions` applied - no crop,
padding, frame, spotlight or overlays - so a preview never reveals pixels
the recipe hides.

- `--grid STEP` fixes the grid step in source pixels (integer 1 through
  100000); without it the step is the smallest value of the form 1, 2 or 5
times a power of ten that keeps grid lines at least 80 preview pixels
  apart.
- `--targets` outlines every named target that intersects the shown area:
  a 2 pixel `#00C2FF` outline on the downscaled image, with the target's
  name on the same label plate the grid labels use at the outline's
  top-left corner. Even a target that touches only the last row or
  column stays visible after downscaling.
  The JSON result adds `"targets": <count drawn>`.
- Grid lines sit at every source coordinate that is a multiple of the step
  inside the shown area, negative padding coordinates included. Each line
  is one pixel wide in `#FF2BD6` at 50 percent opacity; the lines at source
  x = 0 and y = 0 are fully opaque. Each vertical line is labelled with its
  source x at the top edge and each horizontal line with its source y at
  the left edge, in the bundled `mono` font at size 12, white on a
  `#1E1A16` plate; labels that would run past the image edge are skipped.
- The output must end in `.png`. An existing file is refused unless
  `--force` is passed, and the project's own `source` and `recipe.json`
  are never replaced. No report file is written.

On success the command prints the `output` path, the `mode`
(`"composition"` or `"source"`), the preview `size`, the `scale` (preview
pixels per source pixel, rounded to 4 decimals), the resolved `grid_step`
and the `shown` source-space rectangle the preview covers. The command
verifies the project like render, so a broken recipe or a tampered source
refuses before anything is written. A preview is for reading coordinates
off the grid; render remains the only way to produce an article image.

## Iterate

Edit the recipe, run `render` again to a new output path. Arrow revisions
are ordinary JSON edits: move a `tail` or `tip`, reorder or remove list
entries, restyle one arrow through its `style` object, or drop the whole
`arrows` field to return to the plain render. A linked arrow is revised
the same way: move the note it names and render again, and the arrow
follows it. Arrows stay anchored to
source pixels, so crop and padding revisions move the frame, not the
target; an arrow outside the current crop simply waits, hidden, for a
later crop. Move the project directory anywhere; render keeps working
because the project is self-contained.

## Privacy

Every command except `capture`, `record` and `signin` is offline: the
offline commands do not call a model, fetch network resources, or launch
a browser. `ocr` recognizes text through the machine's own Vision
framework: recognition runs on this machine, uses no network, is a
reading aid rather than a privacy scan, and is stated plainly in
[ocr.md](ocr.md). `capture`,
`record` and `signin` are the three commands that use the network and run
a browser: capture and record each load the URL you name in a private
headless Chrome, logged out in a fresh profile by default - making the
same requests a logged-out visitor's browser would - or on a kept profile
when `--profile` names one, whose sessions the requests then carry.
`signin` opens the URL in a visible Chrome you drive yourself. A kept
profile holds the session cookies of every site
signed in there, so treat it as a credential and keep it out of
repositories and project folders. Deleting the directory removes those
sessions from this machine. Their limits are stated in
[capture.md](capture.md#limits-stated-plainly) and
[record.md](record.md#limits-stated-plainly). A successful render is not
proof the image is fit to publish; `content_review` and `purpose_review`
in the report are explicit `not_performed`.

## Errors

A user error prints one line to stderr and exits with status 2. Tracebacks
do not appear. Common cases:

- The brief is blank or only whitespace.
- The image cannot be identified, is animated, or is the wrong format.
- A recipe field has the wrong type, an unknown key, or a value out of
  range.
- The crop does not fit inside the source.
- A spotlight field is malformed, a region does not fit inside the source,
  no spotlight region intersects the crop, or its rounded focus windows
  leave no visible clear pixel in the crop.
- An arrows field is malformed, a point is not an integer inside the
  source, or an arrow's tail and tip coincide.
- A linked arrow is malformed, its note references an entry the recipe
  does not have, its target lies outside the current crop, its note group
  overlaps its target, its note group is clipped by the canvas or too large
  to measure within the pixel budget, its gap is wider than the room
  between the note and the target, its head cannot reach, or its ink would
  touch a protected region, even in one faint pixel.
- A shapes or badges field is malformed, a shape does not overlap its
  clipping window, a badge's centre lies outside the canvas, a line's
  endpoints coincide, a line carries box or fill fields, or a fill
  `blend` is neither `normal` nor `multiply`.
- An images field is malformed, an asset is not an admissible static
  PNG or JPEG under `PROJECT/assets`, its name escapes that directory, or
  an overlay does not overlap the canvas.
- An `order` does not name exactly shapes, images, arrows, badges and
  texts once each.
- A frame chrome field is malformed or taller than the top padding.
- A text tracking is out of range or a transform is not `upper`.
- A text `max_width` is not an integer from 16 through 20000.
- A redactions field is malformed, its mode is unknown, its mode field is
  missing, or its rectangle lies outside the source.
- An export field is malformed, sets both `scale` and `max_width`, sets a
  `quality` on a `.png` output, or asks for a size outside its range.
- An aspect field is malformed, names an unknown alignment, or grows the
  canvas past the 40-million-pixel ceiling.
- A style field is malformed, nonfinite, or a boolean; the head size,
  rounding, shaft width, or bend breaks a geometric fit rule; or the
  border or glow exceeds the styled-arrow pixel budget.
- The output would exceed the 40-million-pixel ceiling.
- The output or report path already exists, or a forced render was asked
  to replace the project's own source or recipe, or a directory.
- A palette candidate color is not a six-digit `#RRGGBB` string, or the
  arrow index is not a valid zero-based index into the saved arrows.
- A validate or measure request hits any failure render reports before
  painting: a malformed recipe, a tampered source, a spotlight that leaves
  no visible clear pixel, or a linked arrow that cannot be placed.
- A preview output does not end in `.png`, its `--max-width` or `--grid`
  value is outside its range, the output already exists without `--force`,
  or a forced preview was asked to replace the project's own source or
  recipe, or a directory.
- A `style` reference is malformed or names no project style file and no
  bundled style; a style file breaks its own structural rules or carries a
  position or content field in a preset; or a `preset` is used without a
  named style or names a preset the style does not define.
- A `styles NAME` request names no bundled style, or a `create --style`
  names no bundled style.
- A batch manifest is not valid UTF-8 or JSON, exceeds 64 KiB, carries a
  duplicate key or an unknown field, has a `version` other than 1, holds
  an empty `renders` array or more than 200 entries, or an entry without
  exactly a nonempty `project` and `output`; or two entries' outputs
  resolve to the same path. Nothing renders; the command exits 2. Exit 3
  means the manifest was valid and at least one entry failed: the JSON
  summary still prints, with one stderr line per failure.
- A composition is malformed or unknown-fielded, its `version` is not 1,
  its `layout` is neither `row` nor `column`, its `gap` or `padding` is
  not an integer from 0 through 2000, its `background` or `export` breaks
  the recipe rules those fields share, its `align` is unknown, or its
  `images` is not an array of 2 through 12 nonempty strings.
- A composition image cannot be read, is not a static PNG, JPEG or WebP,
  has multiple frames, or exceeds the 40-million-pixel ceiling; the
  composed canvas exceeds the same ceiling; an `export.quality` is set on
  a `.png` output; or the output or report would replace an input image,
  the composition file, or a directory.
- A `targets` map or a target reference is malformed: an empty or
  over-500-entry object, a name outside the pattern, a rectangle outside
  the source, a bad `label`, a reference mixing `target` with the fields
  it replaces, an unknown name (the message names the path and the name),
  a reference in a recipe without `targets`, an `outset` outside -2000
  through 2000, an unknown `anchor`, or a reference resolving to a
  nonpositive width or height. A `create --targets` file that is not JSON
  with exactly `version` (1) and `targets`, or whose rectangles lie
  outside the image, rejects the same way.
- A capture request is invalid: a URL scheme other than `http`, `https`
  or `file`, a `--viewport`, `--scale`, `--wait` or `--timeout` outside
  its range, a `--target` that is not `NAME=CSS` with a well-formed,
  unique name, a selector that matches nothing, a screenshot over the
  40-million-pixel ceiling, an existing project directory, or a
  `--profile` path that is not a framecraft profile. These exit 2.
  Environment failures exit 4: Chrome not found at `--chrome` or
  `FRAMECRAFT_CHROME` or anywhere it is looked for, Chrome exiting early,
  a navigation error, the capture timing out, the profile being in use by
  another framecraft command or open in another Chrome, or Chrome not
  opening the profile. Both kinds leave no
  project directory and no temporary profile behind; a kept profile is
  never deleted, though Chrome may have written to it.
- A record request is invalid: an output suffix other than `.webp`,
  `.gif` or `.mp4`, an unreadable script, any script parse rejection (a
  field or step outside its range, an unknown field or step kind, a
  scripted duration over 120 seconds, a caption wider than 90 percent of
  the frame, `export.scale`), an existing output or report, a forced
  record asked to replace a directory or the script file itself, or a
  `--profile` path that is not a framecraft profile. These
  exit 2. Environment failures exit 4: Chrome not found or failing, a
  selector that never appears within 5 seconds, the recording deadline,
  ffmpeg missing for `.mp4`, the profile being in use by another
  framecraft command or open in another Chrome, or Chrome not opening the
  profile.
  Both kinds leave no output, no report and
  no temporary profile behind; a kept profile is never deleted, though
  Chrome may have written to it.
- A `signin` request is invalid: a URL scheme other than `http`, `https`
  or `file`, or a profile path that is not a framecraft profile (a file, a
  nonempty directory without the marker, a marker with other content).
  These exit 2. Environment failures exit 4: Chrome not found, the profile
  being in use by another framecraft command or open in another Chrome,
  Chrome not opening the profile, a sign-in stopped before the command
  saw Chrome hold the profile, or Chrome exiting nonzero.
- An `ocr` request is invalid: a `--min-confidence` outside 0 through 1,
  a `--timeout` outside 1 through 600, an input that is neither a project
  directory nor an admissible image, a recipe or source a `validate` run
  would reject, or an existing `--output` file. These exit 2. Environment
  failures exit 4: no helper available (not macOS, no `xcrun`, a compile
  failure), the helper exiting nonzero, printing invalid JSON, or timing
  out. See [ocr.md](ocr.md).
- An `edit` request names a directory that is not a project, or a
  `--port` outside 0 through 65535. These exit 2. The command itself is
  offline: it serves one loopback page and writes only position numbers
  into `recipe.json`; see [editor.md](editor.md).
