# Composition format

A composition joins finished images into one: the before and after of a
change, or a short sequence of steps. The CLI reads the composition file,
admits every image it names, and writes one output with its paired
`.report.json`. This page is the exact field reference; the command
workflow lives in [usage.md](usage.md).

Compositions are UTF-8 JSON of at most 64 KiB. Parsing is strict:
duplicate keys, unknown fields and nonfinite numbers reject, and every
failure names the field path that broke.

## Version 1

```json
{
  "version": 1,
  "layout": "row",
  "gap": 48,
  "padding": 64,
  "align": "center",
  "background": "#F7F3EC",
  "images": [ "out/before.png", "out/after.png" ],
  "export": { "max_width": 2000 }
}
```

Exactly these fields, with `align` and `export` optional:

- `version`: the integer 1.
- `layout`: `"row"` places the images left to right; `"column"` places
  them top to bottom. Array order is paint order.
- `gap`: integer from 0 through 2000, the space between neighbouring
  images on the main axis.
- `padding`: integer from 0 through 2000, added to every side of the
  canvas.
- `background`: the recipe `background` forms - a six-digit `#RRGGBB`
  string, or the two-stop linear-gradient object
  `{ "type": "linear", "from": "#RRGGBB", "to": "#RRGGBB", "angle": 0 }`
  with the angle in degrees from 0 through 360. The gradient covers the
  whole canvas exactly as a render's does.
- `images`: an array of 2 through 12 nonempty strings, each an image path
  relative to the composition file's directory. Each image must be a
  static PNG, JPEG or WebP, single-frame, at most the 40-million-pixel
  admission limit; it is EXIF-oriented and composited at its native size,
  alpha respected, and no image is resampled before the final export
  step.
- `align` (optional): `"start"`, `"center"` (the default) or `"end"`, the
  cross-axis placement of images smaller than the largest.
- `export` (optional): the recipe `export` rules - a `scale`, or a
  `max_width`, never both, plus an optional `quality` for lossy outputs.
  `quality` applies only to `.jpg`, `.jpeg` and `.webp` outputs.

## Geometry

The canvas carries the images at native size. On the main axis it is the
sum of the image extents plus one `gap` between neighbours plus twice the
`padding`; on the cross axis it is the largest image plus twice the
`padding`. `center` places `(free // 2)` pixels before a smaller image,
where `free` is the cross axis minus the image's own extent; `start`
keeps it at the padding edge; `end` pushes it against the far edge. The
canvas must fit the 40-million-pixel admission limit.

## Output and report

The output path's suffix picks the format, case-insensitively: `.png`,
`.jpg` and `.jpeg` (JPEG), and `.webp`. Output publication behaves as in
render: both the output and its `.report.json` are created exclusively,
`--force` replaces an existing pair, and neither ever replaces an input
image, the composition file itself, or a directory. The `export` object
resamples the finished canvas once, with LANCZOS, never upscaled.

The report carries `version`, `composition_sha256` (the composition
bytes), `output_sha256`, `layout`, `gap`, `padding`, `align`,
`background` (as parsed, gradient object included), `images` (each
`path` as written, its `sha256`, its oriented `size`, and `placed_at`,
its top-left corner in native canvas pixels), `output_size`, and `scale`
(1 without export scaling). An `export` object adds `export`,
`native_size` and, with it or any non-PNG format, `format` - the same
rules the render report follows.

## Rejections

A user error prints one line to stderr and exits with status 2:

- The file is not valid UTF-8 or JSON, exceeds 64 KiB, carries a
  duplicate key or a nonfinite number.
- An unknown field is present, `version` is not 1, `layout` is neither
  `row` nor `column`, `gap` or `padding` is not an integer from 0 through
  2000, `align` is not `start`, `center` or `end`, or `images` is not an
  array of 2 through 12 nonempty strings.
- `background` or `export` breaks the recipe rule it shares, or a
  `quality` is set on a `.png` output.
- An image cannot be read, is not a static PNG, JPEG or WebP, has
  multiple frames, or exceeds the pixel admission limit; the composed
  canvas exceeds the same limit.
- The output suffix is none of `.png`, `.jpg`, `.jpeg`, `.webp`; the
  output or report already exists without `--force`; or a forced write
  would replace an input image, the composition file, or a directory.

For the batch manifest that renders a whole article's projects, see
[usage.md](usage.md#render-an-article-in-one-batch).
