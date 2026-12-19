# Recipe format

A framecraft project's `recipe.json` is the only user-editable artifact.
The CLI reads it on every render. The recipe is small on purpose so a
human can edit it by hand or have a coding agent edit it through a tool
call.

Recipes are UTF-8 JSON and at most 64 KiB, including a newly created recipe.
The source and output each have a 40-million-pixel admission limit.

## Version 1

```json
{
  "version": 1,
  "source": {
    "sha256": "a 64-character lowercase hex digest",
    "width": 1280,
    "height": 800,
    "format": "PNG"
  },
  "brief": "Nonblank string",
  "crop": {
    "x": 0,
    "y": 0,
    "width": 1280,
    "height": 800
  },
  "padding": 0,
  "background": "#FFFFFF"
}
```

An optional top-level `spotlight` object may follow `background`:

```json
"spotlight": {
  "opacity": 0.25,
  "regions": [
    { "x": 498, "y": 160, "width": 686, "height": 120 }
  ]
}
```

An optional top-level `arrows` array may follow `spotlight`:

```json
"arrows": [
  { "tail": { "x": 730, "y": 306 }, "tip": { "x": 810, "y": 254 } },
  { "tail": { "x": 745, "y": 322 }, "tip": { "x": 810, "y": 254 },
    "style": {
      "template": "tapered-v1", "color": "#E5484D",
      "shaft_width": 20, "head_size": 60, "bend": 0, "rounding": 3,
      "border_width": 0, "glow_sigma": 0
    } }
]
```

An optional top-level `shapes` array may follow `arrows`, and an optional
`badges` array may follow `shapes`:

```json
"shapes": [
  { "type": "rect", "x": 498, "y": 160, "width": 686, "height": 120,
    "corner_radius": 14, "stroke": { "color": "#E4572E", "width": 4 },
    "layer": "canvas" },
  { "type": "ellipse", "x": 120, "y": 500, "width": 200, "height": 140,
    "fill": { "color": "#E4572E", "opacity": 0.12 } }
]
```

```json
"badges": [
  { "text": "1", "at": { "x": 470, "y": 150 }, "diameter": 40,
    "color": "#E4572E", "text_color": "#FFFFFF",
    "font": "sans", "weight": 700,
    "border": { "color": "#1E1A16", "width": 2 } }
]
```

A shape may also be a line, the third type, with `from` and `to` endpoints
instead of a box:

```json
"shapes": [
  { "type": "line", "from": { "x": 120, "y": 400 }, "to": { "x": 620, "y": 400 },
    "stroke": { "color": "#E4572E", "width": 6 }, "cap": "round", "layer": "canvas" }
]
```

An optional top-level `images` array may follow `shapes`, and an optional
`order` array may name the paint order of the five overlay layers:

```json
"images": [
  { "file": "logo.png", "at": { "x": -280, "y": -240 }, "width": 160, "opacity": 0.9 }
]
```

```json
"order": ["shapes", "images", "arrows", "badges", "texts"]
```

The optional snippets above are written against the same 1280x800 source
as the version-1 example (all coordinates inside it), and the executable
check `tests/test_styled_arrows_cli.py::TestDocumentedRecipeExample`
renders them as documented through the real CLI.

An arrow entry has exactly `tail`, `tip`, and the optional `style` and
`layer` fields.
An absent `style` keeps the fixed legacy black-and-white arrow. A present
`style` must be a complete object with exactly the eight fields shown
above: `template`, `color`, `shaft_width`, `head_size`, `bend`, `rounding`,
`border_width`, and `glow_sigma`. `null`, an incomplete style, an unknown
field, or an unsupported template is rejected. When the recipe names a
style, the `style` may instead be that style's preset name string, or an
object carrying `"preset"` plus overrides (see Styles and presets).

### Linked arrows

An arrow entry may instead bind the arrow to a note and a target, so the
endpoints follow the note instead of being written by hand. The linked form
has exactly `note`, `target`, `gap`, `style` and the optional `avoid`, and
no `tail`, `tip` or `layer`: a linked arrow always paints on the canvas, so
it can run from a margin note into the screenshot.

```json
"arrows": [
  { "note": { "texts": [0], "badges": [0] },
    "target": { "x": 800, "y": 620, "width": 120, "height": 70 },
    "gap": 16,
    "style": {
      "template": "tapered-v1", "color": "#E5484D",
      "shaft_width": 18, "head_size": 48, "bend": 0, "rounding": 3,
      "border_width": 2, "glow_sigma": 0
    },
    "avoid": [ { "x": 640, "y": 300, "width": 120, "height": 40 } ] }
]
```

The two forms are mutually exclusive: an entry that names `tail` or `tip`
and an entry that names `note`, `target`, `gap` or `avoid` may not be
mixed, and the two forms keep their places in the array.

This is the complete linked example, rendered as documented by
`tests/test_callouts_cli.py`. It frames a 1280x800 source with a wide left
margin, a margin note and a numbered badge, and one linked arrow that
points from that group at a control in the screenshot:

```json
{
  "version": 1,
  "source": { "sha256": "the source's own 64-character hex digest", "width": 1280, "height": 800, "format": "PNG" },
  "brief": "Linked arrow example: a margin note points at the control it explains.",
  "crop": { "x": 0, "y": 0, "width": 1280, "height": 800 },
  "padding": { "top": 0, "right": 0, "bottom": 0, "left": 320 },
  "background": "#FFFFFF",
  "texts": [
    { "text": "Deploy\nthe build", "at": { "x": -280, "y": 120 },
      "font": "sans", "size": 44, "weight": 700, "color": "#111827",
      "line_height": 1.2 }
  ],
  "badges": [
    { "text": "1", "at": { "x": -260, "y": 300 }, "diameter": 56,
      "color": "#E4572E", "text_color": "#FFFFFF",
      "font": "sans", "weight": 700 }
  ],
  "arrows": [
    { "note": { "texts": [0], "badges": [0] },
      "target": { "x": 800, "y": 620, "width": 120, "height": 70 },
      "gap": 16,
      "style": {
        "template": "tapered-v1", "color": "#E5484D",
        "shaft_width": 18, "head_size": 48, "bend": 0, "rounding": 3,
        "border_width": 2, "glow_sigma": 0
      } }
  ]
}
```

Three more optional top-level fields extend that version-1 recipe:

```json
"redactions": [
  { "x": 400, "y": 120, "width": 300, "height": 40, "mode": "fill", "color": "#1E1A16" },
  { "x": 400, "y": 200, "width": 300, "height": 80, "mode": "pixelate", "block": 24 }
]
```

```json
"export": { "max_width": 1600, "quality": 88 }
```

```json
"aspect": { "width": 16, "height": 9, "align_x": "center", "align_y": "center" }
```

```json
"targets": {
  "search": { "x": 480, "y": 120, "width": 320, "height": 96, "label": "the search field" }
}
```

The `redactions` and `aspect` snippets are written against the same
1280x800 source. The `export` snippet names a lossy quality, so it
applies to a `.jpg`, `.jpeg` or `.webp` output, never to a `.png` one.

## Field rules

`version`
Integer, must be `1`. The CLI rejects any other value.

`source`
Read-only on render. The CLI writes it on create and verifies it on every
render. Fields:

- `sha256`: lowercase hex SHA-256 of the source bytes.
- `width`, `height`: integer pixels of the EXIF-oriented decoded source.
- `format`: `"PNG"` or `"JPEG"`.

These fields describe the exact source snapshot retained on create. Render
checks the source bytes, actual format, mode, frame count, and size again.
Only static PNG and JPEG in RGB, RGBA, L, LA, or palette mode are accepted
where the format supports that mode.

`brief`
Nonblank string. The article's purpose for using this image. Stored in the
project for reference. Not embedded in the report or the output PNG.

`crop`
Native-pixel rectangle of the EXIF-oriented source. Fields `x`, `y`,
`width`, `height` are integers; booleans are rejected. The crop must lie
fully inside the source: `x + width <= source.width` and
`y + height <= source.height`.

`padding`
Either a nonnegative integer, the same on every side, or an object with
exactly `top`, `right`, `bottom`, and `left`, each a nonnegative integer.
The output size is `(crop.width + left + right) x (crop.height + top +
bottom)`. The report keeps the form the recipe used. Wide side padding is
where text notes go.

`background`
Either a six-digit hex color `"#RRGGBB"` (case-insensitive), a linear
gradient object with exactly `type` (`"linear"`), `from` and `to` (both
`"#RRGGBB"`), and `angle` (finite number, 0 through 360 degrees; 0 runs top
to bottom, 90 left to right), or one of the two backdrop objects below.
It fills the whole canvas under the screenshot.

A blurred backdrop is `{"type": "blur", "radius": 60, "dim": 0.2,
"color": "#000000"}` with exactly `type`, `radius` (finite number 1
through 200) and the optional `dim` (finite number 0 through 1, default 0)
and `color` (`"#RRGGBB"`, default `#000000`). The background is the
cropped, redacted pane (before the spotlight) resized once with LANCZOS to
cover the whole canvas - scaled by the larger of the two ratios, then
centre-cropped - Gaussian-blurred with `radius`, then blended toward
`color` by `dim` (`alpha = int(dim * 255 + 0.5)`, quantized once).
Redacted pixels are the only source pixels it may read. A blur backdrop
is decoration, never privacy redaction: the pane itself is pasted
unblurred on top.

An image backdrop is `{"type": "image", "file": "wall.jpg"}` with
exactly `type` and `file`, a bare asset name resolved in `PROJECT/assets`
under the same admission the `images` overlays use (a static EXIF-oriented
PNG or JPEG inside that directory, symlinks included). The asset is
resized once with LANCZOS to cover the canvas, centre-cropped, and
composited on white when it has alpha. The report entry adds the asset
bytes' `sha256` and its `native_size`.

`frame`
Optional object with exactly `corner_radius`, the optional `shadow`,
the optional `chrome`, and the optional `border`. `corner_radius` is an
integer from 0 through half the crop's smaller side; it rounds the
screenshot pane's corners with antialiased edges, and the background
shows outside them. `shadow` has exactly `offset_x` and `offset_y`
(integers, -512 through 512), `blur` (finite number, 0 through 128,
Gaussian standard deviation), `color` (`"#RRGGBB"`), and `opacity` (0
through 1). It paints on the canvas in the window's rounded shape, under
the pane. Spotlight dimming and blur stay inside the pane.

`border` has exactly `color` (`"#RRGGBB"`) and `width` (integer 1 through
64). It draws a ring of that width just outside the window shape - the
pane, or the bar plus the pane when chrome is present - following the
frame's corner radius (the outer radius is the corner radius plus the
width), antialiased like the pane's own corners, above the shadow and
below the pane. The shadow then follows the bordered outer shape. The
border needs room: each side's padding must be at least the border width
(the top needs the chrome height plus the width), or the recipe rejects.

`chrome` has exactly `style` (`"browser"` or `"window"`), `theme`
(`"light"` or `"dark"`), `height` (integer 16 through 200), and optional
`title` (1 through 120 characters). It draws a window title bar directly above
the pane, in the top padding: a recipe whose `padding.top` is less than
`height` rejects. The bar spans the pane's width. It holds three
traffic-light dots (`#FF5F57`, `#FEBC2E`, `#28C840`; diameter
`round(height * 0.26)`, first centre `round(height * 0.5)` from the
left edge, spacing `round(height * 0.4)`, vertically centred), and,
when `title` is present, a centred rounded address pill (height
`round(height * 0.55)`, width the text plus `height`, at least 30
percent of the bar width, no wider than 60 percent) with the title in
`sans` 400 at `round(height * 0.3)`. Light theme: bar `#F3F2EF`, pill
`#E6E4DF`, title `#55524C`, a 1 px `#DDDAD3` line under the bar. Dark
theme: bar `#2A2B30`, pill `#3A3B41`, title `#C9CAD0`, line `#1C1D21`.
The frame's `corner_radius` then rounds the bar's top corners and the
pane's bottom corners, and the shadow follows the whole bar-plus-pane
shape. The spotlight still dims only the pane.

The `window` style draws the same bar - height rules, theme colours,
traffic lights, bottom line, corner rounding and shadow behaviour - but
no address pill: when `title` is present it is drawn centred in the bar
in `sans` 600 at `round(height * 0.32)`, in the theme's title colour,
clipped to the bar. It suits a native app window, where a browser
address pill would read as a false claim about the product. The
`browser` style does not change.

## Coordinates outside the source

Every position is in source pixels. The output canvas covers source x from
`crop.x - padding.left` to `crop.x + crop.width + padding.right`
(half-open), and y likewise, so a position in the padding may be negative or
beyond the source. Text `at` points and canvas-layer arrow points use this
extended space and must lie inside the current canvas.

`spotlight`
Optional object; absent means existing no-spotlight behavior. `null` is
invalid, and when present it must have exactly `opacity` and `regions`
plus the optional `blur_radius` and `color`:

- `opacity`: finite JSON number, 0 through 1 inclusive. Booleans, strings,
  and nonfinite values are rejected.
- `blur_radius`: optional finite JSON number, 0 through 64 inclusive,
  measured as the Gaussian standard deviation in native pixels. Missing or
  zero means no blur. Booleans, strings, and nonfinite values are rejected;
  integers normalize to floats as `opacity` does.
- `color`: optional six-digit `#RRGGBB` colour. The dim overlay blends
  toward this colour instead of black, so `"#FFFFFF"` turns the dim into
  a light wash. Missing means black and keeps today's bytes; the report
  mirrors `color` only when the recipe gave it.
- `regions`: nonempty array of `{x, y, width, height}` rectangles with the
  same integer rules as `crop` (nonnegative `x`/`y`, positive
  `width`/`height`, no booleans), each with the optional `corner_radius`.
  Each region must lie fully inside the EXIF-oriented source.
  `corner_radius` is an integer from 0 through half the region's smaller
  side; missing or zero means square corners, and booleans, fractional,
  and excess values are rejected.

Regions are anchored to source pixels, not to the output. At least one
region must have a positive-area intersection with the current crop; a
region that only touches the crop edge does not count, but regions outside
the crop may stay in the recipe, anchored for later crops. On render the
screenshot pane outside the union of the clipped regions is dimmed toward
the spotlight's `color` (black unless given) at
`alpha = int(opacity * 255 + 0.5)`, quantized once. Cleared pixels
equal the plain composited render, including RGBA sources; the padding is
never dimmed; rectangles are half-open in width and height, so an edge
adds no extra pixel and overlaps stay clear. Opacity 0 preserves every
output pixel when no blur is set; opacity 1 fills only the pane surround
with the overlay colour. Recipes with a spotlight remain version 1: older
binaries that do not know the field reject it as unknown rather than
silently rendering it.

A nonzero `corner_radius` replaces each rectangle's square corners with
crisp quarter circles of that radius. A pixel is clear exactly when its
center lies inside the rounded rectangle, including the circle boundary.
Corner-circle centers lie `corner_radius` pixels from the corresponding
half-open rectangle edges. Coverage uses exact integer squared distances;
there is no feathering, antialiasing, or backend radius promotion. The full
rounded window is drawn in source coordinates
before the crop clips it, so a newly exposed crop edge cuts the window
instead of rounding it. Rounded windows whose visible coverage inside the
crop is empty are rejected instead of producing an entirely obscured
image.

A nonzero `blur_radius` blurs the cropped screenshot pane with a Gaussian
filter before the dimming overlay, then composites the blurred and dimmed
surround through the same focus union. Cleared pixels keep the exact
plain-render values and padding is never blurred; blur sampling stops at
the crop boundary because the filter runs on the cropped pane. Opacity 0
with a blur radius permits blur without dimming. Blur is a visual
treatment, never privacy redaction. Recipes with the new optional
controls remain version 1 for the same reason as the field itself.

`arrows`
Optional array; absent means no arrows. `null`, an empty array, or a
non-array is invalid, and when present it must be a nonempty ordered
array of objects. An entry is either a direct arrow, with required `tail`
and `tip` plus the optional `style`
object and `layer`; each point has exactly `x` and `y`. Points are
pixel-center integer coordinates (booleans rejected). A pane arrow (no
`layer`, or `"pane"`) keeps them inside the EXIF-oriented source: `0 <= x <
source.width` and `0 <= y < source.height`. A canvas arrow keeps them inside
the current output canvas instead (see Coordinates outside the source). An
arrow's tail and tip must differ.
An entry is otherwise a linked arrow, with the required `note`, `target`,
`gap` and `style` plus the optional `avoid` (see The linked arrow form
below). The two forms are mutually exclusive.

Arrows render in one of two explicit forms. Without `style`, an arrow uses
the fixed legacy style: a black core with a white halo. The nominal shaft is
four native pixels wide, the triangular head is twelve pixels long with a
twelve-pixel base, and the halo extends two pixels beyond every core edge;
for arrows shorter than twenty-four pixels all dimensions scale together by
length divided by twenty-four while the actual tail-to-tip distance stays
exact. Tail names the shaft's starting center and tip the head's geometric
apex; the head extends back toward the tail, never past it, and the halo may
extend beyond the apex. Edges are antialiased within annotation coverage
only; the screenshot is never resampled.

With `style`, an arrow renders from one of the two packaged SVG profiles
(`framecraft/assets/`). `tapered-v1` is a rounded-cap tapered shaft
whose tail width is 42% of `shaft_width`, widening toward the head with
taper exponent 1.5. `straight-v1` is the uniform-width companion: tail
width ratio 1 and taper exponent 1, so the shaft is exactly
`shaft_width` wide from the tail to the head base - for diagrams and
dense UI where the tapered tail reads as too thin. Both carry the same
rigid head: `head_size` long (head length ratio 1) whose base width is
84% of `head_size` (head half ratio 0.42), with its apex pinned at
`tip`. `bend` displaces a
nominal tail-tip guide control point from the endpoint midpoint along the
left-of-travel normal, so either sign bows the shaft to the other side.
The head's axis is the exact tip-minus-control direction of that nominal
guide, and the head never stretches with the shaft length: changing the
reach or curvature keeps its pixel dimensions. The actual shaft is a
quadratic derived from the guide so it ends at the rigid head's actual
base: the derived control point is the nominal control pulled back by half
the head-axis vector along the head axis, and the derived endpoint is
`tip` pulled back by the full head-axis vector, which keeps the shaft's end
tangent parallel to the head axis for every admitted `head_size`. A short
joining overlap extends the sweep straight along that axis just inside the
head, its width bounded by the head's own outline, so the fill is one
connected shape at every admitted head-to-reach ratio: subtracting a
straight head length from the curved shaft's arc length cannot reach the
rigid base and is never used. `rounding` rounds the head corners only;
the tail cap is always rounded. All dimensions are EXIF-oriented native
source pixels:

- `template`: `"tapered-v1"` or `"straight-v1"`.
- `color`: six-digit `#RRGGBB`, case-insensitive, normalized uppercase.
- `shaft_width`: positive finite number.
- `head_size`: positive finite number, at most 72% of the tail-tip
  distance.
- `bend`: finite number, either sign, magnitude at most the oriented
  source diagonal.
- `rounding`: nonnegative finite number, at most 23.1% of `head_size`.
- `border_width`: nonnegative finite number; a white border of this width
  paints beneath the fill.
- `glow_sigma`: nonnegative finite number; a white glow of opacity 0.9
  with this Gaussian standard deviation in pixels paints beneath the
  border and fill. The glow stroke width is 2.8 times `glow_sigma`.

`shaft_width` must fit the head base: `shaft_width <= 84% of head_size -
2 * rounding`. Zero disables the border and glow. Booleans and nonfinite
numbers are rejected everywhere a number is expected, and integer values
normalize to floats in the report. Misfit geometry and effects whose
per-cell rasterization would exceed the 40-million-pixel budget are
rejected outright, never silently shrunk: `glow_sigma` above about 490 or
`border_width` above about 2648 exceeds it.

Arrows paint after the spotlight in array order, later arrows above
earlier ones, over dimmed and cleared regions alike, in one pass per
arrow: styled and legacy arrows mix freely in the same list. All arrow
ink, including antialiased edges, white borders, and glow, is clipped to
the screenshot pane: nothing
draws in the padding, and an arrow outside the current crop paints
nothing while staying valid, anchored, and reported for a later crop.
Partial clipping cuts the head at the pane edge without moving the tip
or inventing a replacement. Rasterization depends only on the arrow's
own geometry: revising the crop or padding translates the visible
window onto the same ink, so a source pixel shown by two different crops
renders identically in both. Styled arrows rasterize through fixed
source-origin 1024-pixel canonical cells with a conservative effect
overscan, so the same stability holds across curves, borders, and glow.
An arrow may carry `layer`: `"pane"` (the default, as described above) or
`"canvas"`. A canvas arrow's points may lie anywhere inside the output
canvas, including the padding, and its ink is clipped to the canvas instead
of the pane, so an arrow can run from a margin note into the screenshot.
Both forms accept `layer`; without it the report has no `layer` key.
Removing an arrow's `style` field returns that arrow to the legacy form;
removing the whole `arrows` field is the supported no-arrow form.
Recipes with arrows remain version 1: older binaries that do not know
the field reject it as unknown rather than silently rendering it.

### The linked arrow form

A linked arrow names a note group, a target, a gap and a style. The
renderer resolves it on every render, so no resolved endpoint is ever
written into the recipe and moving a note re-aims the arrow with an
ordinary edit and render.

- `note`: exactly the optional `texts` and `badges` arrays. Each array is
  nonempty, holds unique nonnegative integer indices, rejects booleans,
  and names an existing entry of the recipe's `texts` or `badges` array.
  At least one of the two arrays must be present. The group is the union
  of the named entries' visible ink, heading, body, badge, plate,
  underline and glow alike; references are explicit and nothing is
  grouped by meaning.
- `target`: a `{x, y, width, height}` source rectangle with positive area,
  wholly inside the oriented source, and wholly inside the current crop
  when the arrow is placed. A target outside the current crop is
  rejected.
- `gap`: a required nonnegative integer, in native pixels, that is the
  clear space the painted arrow ink keeps from the note group and from the
  target rectangle. It is a clearance, not an endpoint distance. A gap
  wider than the room between the note group and the target cannot fit and
  is rejected. That room is the span of the line from the group's center
  to the target's center, the line the arrow runs along, not the shortest
  distance between the two rectangles.
- `style`: required, and a complete object with exactly the eight styled
  arrow fields above. Every numeric limit still applies, and `bend` must
  be zero: a linked arrow is straight. `head_size` is still at most 72%
  of the tail-tip distance, and that distance is the resolved one, so a
  head that does not reach is rejected rather than shrunk.
- `avoid`: optional, a nonempty array of source rectangles wholly inside
  the oriented source. They name further screenshot regions that must stay
  clear of the arrow's ink.

The renderer measures the note group's ink from the pixels the painters
really paint, so a plate, an underline, a glow, a badge's antialiased edge
and trailing whitespace count exactly as they are drawn. The whole group is
measured: every line of every named note is painted and read, including a
line that lies beyond the visible canvas, so a note the canvas cuts is
rejected and never measured as the fragment that survives on it. A group
whose complete ink does not fit in a local measurement window within the
shared pixel budget is rejected too, rather than measured in part. The
renderer aims the straight line from the group's center to the target's
center, and trims both ends so the painted ink, border and glow included,
keeps the requested gap from the group's ink and from the target rectangle.
The endpoints are integers, so the axis may miss a center by at most two
perpendicular pixels; the note's center stays behind the tail and the
target's center stays ahead of the tip.

A linked arrow's ink is checked against the complete note group, the
target, every text note and badge in the recipe, every other linked
note group and target, and every declared `avoid` rectangle. A path that
would touch one of them is rejected: this version never reroutes an
arrow, moves a note, drops an arrow, changes a style or overwrites a
target. Touching is membership, not opacity: one shared pixel counts,
even when both inks there are faint.

`shapes`
Optional array; absent means no shapes. `null`, an empty array, or a
non-array is invalid. Each shape object has exactly (an entry may carry
`"preset": "<name>"` when the recipe names a style; see Styles and
presets):

- `type`: `"rect"`, `"ellipse"` or `"line"`.
- A rect or ellipse has `x`, `y`, `width`, `height`: integers in the
  extended source-pixel canvas space (see Coordinates outside the
  source); `width` and `height` are positive, and `x`/`y` may be
  negative or beyond the source. The shape must overlap its clipping
  window with positive area: the canvas for `layer: "canvas"` shapes,
  the crop for the default pane layer. A shape that only touches an
  edge rejects.
- A line has `from` and `to` instead: `{x, y}` integer points in the
  extended canvas space, and they must differ. A line carries exactly
  `type`, `from`, `to`, `stroke` and the optional `cap` and `layer`;
  `x`, `y`, `width`, `height`, `corner_radius` and `fill` reject. The
  stroked segment's ink extent, its endpoints' box inflated by half the
  stroke width, must overlap the clipping window with positive area, as
  the box shapes must.
- optional `corner_radius`: rect only, an integer from 0 through half
  the shape's smaller side. An ellipse with `corner_radius` rejects.
- optional `fill`: exactly `color` (`"#RRGGBB"`), `opacity` (finite
  number, 0 through 1, quantized once as `int(opacity * 255 + 0.5)`) and
  the optional `blend`: `"normal"` (the default, today's behaviour) or
  `"multiply"`, the highlighter blend. With `multiply`, each covered
  channel becomes `dst * (255 - a + a * c / 255) / 255`, both divisions
  rounded to nearest, where `a` is the mask coverage times the quantized
  opacity and `c` the fill colour channel: dark ink under a light fill
  stays dark while the light surround takes the colour. Any other value
  rejects.
- optional `stroke`: exactly `color` and `width` (integer 1 through
  40), drawn centred on the shape's edge. A line's `stroke` is required.
- optional `cap`: line only, `"round"` (the default) or `"butt"`.
- optional `layer`: `"pane"` (the default) or `"canvas"`.

At least one of `fill` and `stroke` is required for a rect or ellipse.
Shapes paint in the layer order the recipe's `order` names (shapes first
of the five layers by default), in array order, fill before stroke;
later shapes paint above earlier ones. Every mask rasterizes 4x
supersampled on the shape's unclipped geometry and downsamples with
LANCZOS, and only the paste is clipped: to the pane, including its
rounded corners, for pane shapes, or to the whole canvas for canvas
shapes. Recipes with shapes remain version 1 for the same reason as the
field itself.

`images`
Optional array; absent means no overlays. `null`, an empty array, or a
non-array is invalid. Each entry has exactly `file`, `at`, `width` and
the optional `opacity`:

- `file`: a bare file name matching `[A-Za-z0-9][A-Za-z0-9._-]{0,79}`,
  resolved inside `PROJECT/assets/`. Path separators, a leading dot and
  anything that resolves outside that directory (symlinks included)
  reject. The file must be a static PNG or JPEG that passes the same
  admission checks as a source (format, mode, single frame, the
  40-million-pixel limit), EXIF-oriented.
- `at`: `{x, y}` integer top-left corner in the extended canvas space
  (see Coordinates outside the source).
- `width`: the painted width in native pixels, integer 1 through 20000.
  The painted height is `max(1, round(native_h * width / native_w))`
  from the oriented native size, and the asset is resized once with
  LANCZOS when the painted size differs from its native size.
- optional `opacity`: finite number 0 through 1, default 1, quantized
  once as `int(opacity * 255 + 0.5)` and multiplied into the asset's own
  alpha, which survives.

The overlay clips to the canvas and must overlap it with positive area.
Images paint in the layer order the recipe's `order` names (after shapes
and before arrows by default), in array order. Each report entry mirrors
the recipe and adds `sha256` of the asset bytes, `native_size` and
`painted_size`. `framecraft measure` reports each overlay's bounds with
the same fields a badge gets, and overlays take part in `overlaps` as
`images[i]`, after the badges. A recipe with `images` parsed without a
project directory rejects. Recipes with images remain version 1 for the
same reason as the field itself.

`order`
Optional array; absent means the default paint order. When present it
must hold exactly the five layer names `"shapes"`, `"images"`,
`"arrows"`, `"badges"` and `"texts"` once each, in the order to paint,
first at the bottom; the default is `["shapes", "images", "arrows",
"badges", "texts"]`. Those five layers paint above the pane and the
spotlight in that order, and the report mirrors `order` only when the
recipe gave it. Linked arrow placement and its protected-region rules do
not change with the order: the endpoints are resolved before anything
paints. Recipes with `order` remain version 1 for the same reason as the
field itself.

`badges`
Optional array; absent means no badges. `null`, an empty array, or a
non-array is invalid. Each badge object has exactly (an entry may carry
`"preset": "<name>"` when the recipe names a style; see Styles and
presets):

- `text`: 1 through 3 characters, not only whitespace.
- `at`: `{x, y}` integer canvas position (see Coordinates outside the
  source) of the circle's centre, inside the canvas.
- `diameter`: integer 12 through 400.
- `color`: circle fill `"#RRGGBB"`.
- `text_color`: `"#RRGGBB"`.
- `font`: any bundled font name with its weight range (see `texts`).
- `weight`: integer inside that font's range.
- optional `border`: exactly `color` and `width` (integer 1 through
  20), drawn inside the circle edge.

The text is centred in the circle (anchor `mm`) at size
`round(diameter * 0.55)` with FreeType antialiasing. Badges paint after
the arrows and before the texts, in array order, clipped to the canvas;
a wide label's glyphs may extend past the circle and still clip only to
the canvas. Recipes with badges remain version 1 for the same reason as
the field itself.

`texts`
Optional nonempty array of text notes. Each note has exactly these required
fields:

- `text`: 1 through 500 characters, not only whitespace. `\n` breaks lines;
  nothing wraps automatically unless the optional `max_width` below is set.
- `at`: `{x, y}` integer canvas position (see Coordinates outside the
  source). It marks the top of the first line at its left edge, centre, or
  right edge, per `align`.
- `font`: `"hand"` (bundled Caveat, weight 400 through 700), `"sans"`
  (bundled Inter, weight 100 through 900), `"serif"` (bundled Fraunces,
  weight 100 through 900), or `"mono"` (bundled JetBrains Mono, weight
  100 through 800).
- `size`: integer pixel size, 6 through 400.
- `weight`: integer inside the font's range.
- `color`: `"#RRGGBB"`.

Optional fields: `preset` (`"<name>"`, a named style's preset for this
entry; see Styles and presets); `align` (`"left"`, the default, `"center"`, or `"right"`);
`line_height` (0.8 through 3, times `size` between lines, default 1.2);
`glow` with exactly `color` and `radius` (0 through 64), a soft halo under
the glyphs for contrast; `plate` with exactly `color`, `padding` (0 through
200), and `corner_radius` (0 through 200), a filled rounded box around the
text; `underline` with exactly `color`, `width` (1 through 40), and `style`
(`"straight"` or `"wave"`), drawn under the last line; `tracking` (finite
number, -10 through 100: extra pixels after every character but the last
on each line, laid out per character, so alignment, plate, glow and
underline all use the tracked line widths); `transform` (`"upper"`: the
note renders uppercased); `max_width` (integer 16 through 20000, native
pixels: wrap the note to that width).

An absent `max_width` keeps today's behaviour: only `\n` breaks lines, and
nothing wraps automatically. With `max_width`, wrapping runs inside the
layout every consumer shares - the painter, the note extents, the
linked-arrow measurement and the `measure` command - so plate, glow,
underline and report all follow the wrapped lines. For each `\n` separated
paragraph (after `transform`), words split on the single space character
are placed greedily: a word starts a new line when the current line is
nonempty and adding one space plus the word would push the line's width
(the tracked width when `tracking` is set, `font.getlength` otherwise)
past `max_width`. A single word wider than `max_width` stays whole on its
own line, and an empty paragraph paints as one empty line. The underline
follows the last wrapped line.

Text renders from the bundled fonts only, never system fonts, with
FreeType antialiasing at native size. Ink past the canvas is clipped. The
paint order is background, shadow, chrome, pane, spotlight, then the five
overlay layers in the recipe's `order` - shapes, images, arrows, badges,
texts by default; notes paint in array order, and each note paints its
plate, glow, underline, then glyphs.

`redactions`
Optional array; absent means nothing is redacted. `null`, an empty
array, or a non-array is invalid. Each entry has exactly `x`, `y`,
`width`, `height` and `mode`, plus `color` when the mode is `fill` and
`block` when the mode is `pixelate`. A `fill` that carries a `block`, a
`pixelate` that carries a `color`, a missing mode field, an unknown field
and an unknown mode all reject.

- `x`, `y`, `width`, `height`: integers with the same rules as a
  `spotlight` region: nonnegative `x`/`y`, positive `width`/`height`, no
  booleans, and the whole rectangle inside the EXIF-oriented source. The
  rectangle need not intersect the crop; it stays anchored for a later
  crop.
- `mode`: `"fill"` or `"pixelate"`.
- `color`: six-digit `#RRGGBB`, normalized uppercase.
- `block`: integer 8 through 256, the pixelate block size in native
  pixels.

A redaction replaces source pixels before anything else reads them. The
renderer paints them onto the RGBA source immediately after the source is
decoded and oriented and before the crop, in array order, so the crop,
the spotlight dim and blur, the palette facts and every overlay see only
redacted pixels. A `fill` sets every pixel of the rectangle to the
colour with alpha 255. A `pixelate` replaces the rectangle with its own
block averages, resized back to the rectangle's size, on the four RGBA
channels as stored.

Only `fill` removes all information. A `pixelate` keeps the block
averages, so short text and digits stay readable and a pixelate is
unsuitable for anything that must not be recovered. The project's
`source` file still holds the unredacted original. The paired
`.report.json` keeps target labels and annotation text even when a
fill covers the corresponding pixels. Review and share the image alone.

`export`
Optional object; absent means the native canvas is written as it is.
`null`, an empty object, and an unknown field are invalid. The object
holds at most the three optional fields `scale`, `max_width` and
`quality`, and `scale` and `max_width` together reject.

- `scale`: finite number, greater than 0 and at most 1; booleans reject.
  The final size is `(max(1, round(w * scale)), max(1, round(h * scale)))`
  of the native canvas `w x h`.
- `max_width`: integer 16 through 100000. When the native width exceeds
  it, the final width is `max_width` and the final height is
  `max(1, round(h * max_width / w))`; otherwise the output stays native.
  It never upscales.
- `quality`: integer 1 through 100, default 90. It applies to the lossy
  formats only, so a recipe that sets `quality` and renders to a `.png`
  output rejects.

The finished RGB canvas is resampled once, with LANCZOS, to the final
size, and only when that size differs from the native canvas. The output
format follows the output path's suffix, case-insensitively: `.png`,
`.jpg` and `.jpeg` (JPEG, with `optimize=True`) and `.webp` (with
`method=6`). Any other suffix rejects.

`aspect`
Optional object; absent means the canvas keeps the size the authored
padding gives it. The object has exactly `width` and `height` (integers
1 through 100) plus the optional `align_x` (`"left"`, `"center"` or
`"right"`, default `"center"`) and `align_y` (`"top"`, `"center"` or
`"bottom"`, default `"center"`).

The ratio grows the canvas with extra padding until it reaches the target
ratio. It never crops and never moves anything: every position stays
source-anchored. With a canvas of `W x H`, when `W * height < H * width`
the target width is `ceil(H * width / height)` and the extra columns go
all right for `left`, all left for `right`, and half left and half right
for `center`; when `W * height > H * width` the target height is
`ceil(W * height / width)` and the extra rows go all bottom for `top`, all
top for `bottom`, and half top and half bottom for `center`. A canvas
that already matches the ratio is left alone.

The grown canvas is the canvas every layer sees: the pane, the chrome,
the callouts, the canvas-bound checks and the 40-million-pixel admission
limit all work on it. The report keeps the authored padding and adds the
resolved one.

## Named targets

`targets`
Optional object; absent means no named targets. `null`, an empty object,
or a non-object is invalid. It maps a name (1 through 40 characters of
`a-z`, `0-9`, `_`, `-`; at most 500 entries) to a source rectangle with
exactly `x`, `y`, `width`, `height` and the optional `label`:

- The rectangle follows the spotlight region rules: nonnegative integer
  `x` and `y`, positive integer `width` and `height`, no booleans, and the
  whole rectangle inside the EXIF-oriented source.
- `label` is a string of 1 through 200 characters, kept for the reader
  (the `framecraft capture` command writes each element's accessible
  name there); it never affects a render.

The report mirrors `targets` when present and `framecraft measure` prints
it as stored. `framecraft create --targets FILE` reads the same object
from a JSON file with exactly `version` (1) and `targets`, validated
against the image before anything is written.

### Target references

Where the recipe takes a source rectangle or a point, a target may be
referenced by name instead of typing coordinates. References resolve in a
pure expansion step on the decoded recipe, before the style expansion and
before the strict parser: the four integers (or the `x` and `y`) are
written into the recipe the parser sees, exactly as if they had been
hand-typed, and every parser rule then applies to the resolved values.
A recipe whose references resolve to the same numbers renders the same
bytes as the recipe written with those numbers.

A rectangle reference replaces the four fields of `crop`, each
`spotlight.regions` entry, each `redactions` entry, a linked arrow's
`target`, each linked-arrow `avoid` entry, and each `rect` or `ellipse`
shape:

```json
"crop": { "target": "search", "outset": 12 }
```

- `target`: the target's name.
- `outset`: optional integer, -2000 through 2000, default 0. It grows
  every side by that many pixels; a negative value shrinks.
- The entry's other fields (a region's `corner_radius`, a redaction's
  `mode`, a shape's `stroke`, and so on) stay; `target` and `outset` are
  removed. Mixing `target` with any of `x`, `y`, `width` or `height`
  rejects.
- For every consumer except shapes the resolved rectangle is clipped to
  the source, so it always satisfies the wholly-inside-source rules.
  Shape rectangles keep the extended canvas space and are never clipped.
- A resolved rectangle with a nonpositive width or height rejects.

A point reference replaces the `x` and `y` of a badge's `at`, a direct
arrow's `tail` or `tip`, and a line shape's `from` or `to`:

```json
"at": { "target": "search", "anchor": "top-right" }
```

- `anchor`: optional, one of `center` (the default), `top`, `bottom`,
  `left`, `right`, `top-left`, `top-right`, `bottom-left`,
  `bottom-right`. Edge midpoints and centres use integer floor division;
  the right and bottom anchors are `x + width - 1` and `y + height - 1`,
  the last covered pixel.
- The reference object carries exactly `target` and the optional
  `anchor`; mixing `target` with `x` or `y`, or any other field, rejects.

An unknown name rejects with a message naming the path and the name, and
a reference in a recipe without `targets` rejects. A `preset` in a style
file may not carry a position or content field, so a style can never
introduce a reference. `framecraft validate --expanded` prints the
resolved recipe. Recipes with `targets` remain version 1 for the same
reason as every other optional field.

## Styles and presets

A recipe may name a **style**: a small JSON file whose values fill the
recipe's defaults, so one article keeps one visual treatment across every
image without retyping thirty values. Styles are optional everywhere. A
recipe without `style` and without any `preset` renders exactly as before,
byte for byte.

`style`
Optional top-level field. Either a style name string, or an object with
exactly `name` and the optional `scale`:

```json
"style": "studio"
```

```json
"style": { "name": "studio", "scale": 0.5 }
```

- The name matches the preset name pattern: 1 through 40 characters of
  `a-z`, `0-9`, `_`, `-`.
- Resolution: `PROJECT/styles/<name>.json` when that file exists,
  otherwise the bundled style of that name, otherwise the recipe rejects
  with `style "<name>" not found in PROJECT/styles or the bundled styles`.
  A project style wins over a bundled style of the same name, and the
  file's own `name` must equal the requested name.
- `scale` is a finite number from 0.25 through 4, default 1. It multiplies
every pixel dimension the style supplies before merging: text `size`,
`tracking`, glow `radius`, plate `padding` and `corner_radius`, underline
`width`; arrow `shaft_width`, `head_size`, `bend`, `rounding`,
`border_width`, `glow_sigma`; badge `diameter` and border `width`; shape
`corner_radius` and stroke `width`; frame `corner_radius`, border
`width`, shadow `offset_x`, `offset_y`, `blur`; spotlight `blur_radius`;
and a blur backdrop's `radius`. Integer-typed fields round half up and
never fall below the field's minimum; float fields scale unchanged;
every upper bound stays the parser's own rule. The bundled styles are
authored for a 2x capture, so `scale: 0.5` suits a 1x capture.
Recipe-authored values are never scaled.

### Expansion

Expansion is a pure step on the decoded recipe JSON, before the strict
parser: recipe plus style in, plain recipe JSON out. The parser then
validates the expanded recipe exactly as a hand-written one, so every
field rule above and every rejection message applies unchanged.

- `background`: when the recipe omits it and the style has one, the
  style's is used. A style may carry any background form, the two
  backdrops included. Without a style it stays required.
- `frame`: field-wise merge, recipe fields over the style's
  `corner_radius`, `border` and `shadow`. A recipe without `frame` gets
  the style's frame when the style has one.
- `spotlight`: when the recipe has a `spotlight`, the style's `opacity`,
  `color` and `blur_radius` fill in whatever it omits. A recipe without
  `spotlight` gets none.
- `texts`, `badges` and `shapes` entries may carry `"preset": "<name>"`.
The preset's fields are the defaults, the entry's own fields override
them (shallowly, per top-level field), and `preset` is removed. Position
and content fields stay in the recipe. An unknown preset rejects with
`texts[2].preset "<name>" is not defined by style "<style>"`. A `preset`
without a `style` rejects.
- An arrow's `style` may be a preset name string, or an object carrying
`"preset": "<name>"` plus overrides such as `bend`. A complete style
object without `preset` works as today, and a linked arrow follows the
same rules. A style-named recipe parsed without a project directory
rejects.

### Style files

A style is a JSON object, at most 64 KiB, with exactly these keys, all but
`version` and `name` optional:

```json
{
  "version": 1,
  "name": "studio",
  "background": { "type": "linear", "from": "#F7F3EC", "to": "#EDE6DA", "angle": 0 },
  "frame": { "corner_radius": 16,
             "shadow": { "offset_x": 0, "offset_y": 18, "blur": 40, "color": "#3B2F20", "opacity": 0.22 } },
  "spotlight": { "opacity": 0.55, "color": "#FFFFFF" },
  "texts":  { "headline": { "font": "serif", "size": 64, "weight": 600, "color": "#1E1A16", "line_height": 1.1 } },
  "arrows": { "default": { "template": "tapered-v1", "color": "#E4572E", "shaft_width": 14, "head_size": 42,
                           "bend": 0, "rounding": 3, "border_width": 0, "glow_sigma": 0 } },
  "badges": { "step": { "diameter": 40, "color": "#E4572E", "text_color": "#FFFFFF", "font": "sans", "weight": 700 } },
  "shapes": { "focus": { "type": "rect", "corner_radius": 14, "stroke": { "color": "#E4572E", "width": 4 }, "layer": "canvas" } }
}
```

- `texts`, `arrows`, `badges`, `shapes` map a preset name to a partial
  entry of that layer: any subset of the fields that layer's recipe entry
  (or, for `arrows`, the arrow `style` object) accepts, except position
  and content fields (`text`, `at`, `x`, `y`, `width`, `height`, `tail`,
  `tip`, `from`, `to`, `note`, `target`, `gap`, `avoid`), which reject in
  a style. A shape preset may carry `blend` inside its `fill`; line
  presets carry `type: "line"` with `stroke` and `cap`.
- `frame` accepts `corner_radius`, `border` and `shadow` only (no
  `chrome`).
  `spotlight` accepts `opacity`, `color`, `blur_radius` only.
- A style file is checked structurally when loaded: a JSON object, known
  keys, the preset name pattern, preset values are objects, no forbidden
  field, `version` is 1, `name` is a string. Field values are validated by
  the existing recipe parser after expansion, so its rules and messages
  apply unchanged.

Four styles ship with the CLI and are packaged in the wheel: `editorial`,
`marker`, `midnight` and `studio`. `framecraft styles` lists them with
their preset names, `framecraft styles NAME` prints one bundled style's
JSON object so it can be saved to `PROJECT/styles/NAME.json` and edited,
and [styles.md](styles.md) documents every bundled preset value.

## Edits the CLI rejects

- Unknown top-level or nested fields.
- A duplicate key at any object depth, including objects inside arrays.
- A boolean anywhere an integer is expected.
- A `version` other than `1`.
- A `brief` that is empty or only whitespace.
- A `crop` whose `width` or `height` is not positive, or that falls
  outside the source.
- A `padding` that is negative, or an object without exactly the four
  sides.
- A gradient `background` with an unknown field, a non-`"linear"` type, or
  an angle outside 0 through 360.
- A `frame` corner radius larger than half the crop's smaller side, or a
  shadow value outside its range.
- A `frame.border` that is not an object with exactly `color` and
  `width`, a `width` outside 1 through 64, a malformed `color`, or a
  padding side too small for the ring (the top must also hold the
  chrome height when chrome is present).
- A canvas arrow or text `at` point outside the current canvas.
- A text note with an unknown font, a weight outside the font's range, a
  blank or overlong `text`, or an out-of-range size, line height, glow,
  plate, or underline value.
- A `background` that is not exactly seven characters starting with `#`
  followed by six hex digits.
- A `background` object whose `type` is not `"linear"`, `"blur"` or
  `"image"`, a blur form whose `radius` lies outside 1 through 200 or
  whose `dim` or `color` breaks its rule, or an image form whose `file`
  is not a bare name, cannot be read from `PROJECT/assets`, or resolves
  outside it (symlinks included).
- A `spotlight` that is present but is not an object with exactly
  `opacity`, `regions`, and the optional `blur_radius` and `color`, or a
  `color` that is not a six-digit `#RRGGBB` string.
- A `shapes` that is present but not a nonempty array of exact shape
  objects: an unknown `type`, a non-integer coordinate or boolean, a
  nonpositive `width` or `height`, a `corner_radius` on an ellipse or
  above half the shape's smaller side, a malformed `fill` or `stroke`,
  neither `fill` nor `stroke`, a `layer` other than `pane` or `canvas`,
  or no positive-area overlap with the crop (pane) or the canvas. A line
  that carries `x`, `y`, `width`, `height`, `corner_radius` or `fill`,
  whose `from` and `to` coincide or are not integer points, whose
  `stroke` is missing, whose `cap` is neither `round` nor `butt`, or
  whose ink extent misses its clipping window. A `fill` `blend` other
  than `normal` or `multiply`.
- An `images` that is present but not a nonempty array of exact image
  entries: a `file` that is not a bare file name, that cannot be read
  from `PROJECT/assets`, or that resolves outside it (symlinks included);
  an asset that is not an admissible static EXIF-oriented PNG or JPEG; a
  non-integer `at`, a `width` outside 1 through 20000, an `opacity`
  outside 0 through 1, or no positive-area overlap with the canvas.
- An `order` that is not an array holding exactly `"shapes"`,
  `"images"`, `"arrows"`, `"badges"` and `"texts"` once each.
- A `badges` that is present but not a nonempty array of exact badge
  objects: a blank or overlong `text`, a centre outside the output
  canvas, a `diameter` outside 12 through 400, a colour that is not a
  six-digit `#RRGGBB` string, an unknown font, a weight outside the
  font's range, or a malformed `border`.
- A `frame.chrome` that is not an object with exactly `style`, `theme`,
  `height`, and the optional `title`: a style other than `browser` or
  `window`, a theme other than `light` or `dark`, a height outside 16
  through 200 or above `padding.top`, or a title longer than 120
  characters.
- A `texts` `tracking` that is not a finite number from -10 through 100,
  or a `transform` other than `upper`.
- A `texts` `max_width` that is not an integer from 16 through 20000
  (booleans and fractional values reject).
- A `redactions` that is present but not a nonempty array of exact
  redaction objects: an unknown `mode`, a `fill` that carries a `block`,
  a `pixelate` that carries a `color`, a missing mode field, a
  non-integer or boolean coordinate, a nonpositive side, a rectangle
  outside the source, a malformed `color`, or a `block` outside 8 through
  256.
- An `export` that is present but not an object with the optional
  `scale`, `max_width` and `quality` fields: an empty object, an unknown
  field, both `scale` and `max_width`, a `scale` outside 0 through 1, a
  `max_width` outside 16 through 100000, or a `quality` outside 1
  through 100.
- An `export.quality` in a recipe rendered to a `.png` output.
- An `aspect` that is present but not an object with exactly `width` and
  `height` plus the optional `align_x` and `align_y`: a ratio outside 1
  through 100, or an unknown alignment.
- An aspect ratio that grows the canvas past the 40-million-pixel
  admission limit.
- A `spotlight.opacity` that is not a finite number from 0 through 1.
- A `spotlight.blur_radius` that is not a finite number from 0 through 64.
- A `spotlight.regions` `corner_radius` that is not an integer from 0
  through half the region's smaller side.
- `spotlight.regions` that is not a nonempty array of exact source
  rectangles, or a region outside the source.
- A `spotlight` where no region has a positive-area intersection with the
  crop.
- A `spotlight` whose rounded focus windows leave no visible clear pixel
  in the crop.
- An `arrows` that is present but not a nonempty ordered array of exact
  `tail`/`tip` point objects.
- An arrow point coordinate that is not an integer, is a boolean, or
  lies outside the EXIF-oriented source (pane arrows) or the current
  output canvas (canvas arrows).
- A `layer` other than `"pane"` or `"canvas"`.
- An arrow whose tail and tip coincide.
- A `style` that is present but not a complete object with exactly the
  eight styled-arrow fields, or whose template is neither `tapered-v1` nor
  `straight-v1`.
- A style number that is not finite or is a boolean; a nonpositive
  `shaft_width` or `head_size`; a negative `rounding`, `border_width`,
  or `glow_sigma`; a color that is not a six-digit `#RRGGBB` string.
- A style whose `head_size` exceeds 72% of the tail-tip distance, whose
  `rounding` exceeds 23.1% of `head_size`, whose `shaft_width` does not
  fit the head base, whose `bend` magnitude exceeds the oriented source
  diagonal, or whose effects exceed the styled-arrow pixel budget.
- A linked arrow entry that mixes the direct and linked forms, that is
  missing `note`, `target`, `gap` or `style`, or that carries an unknown
  field.
- A linked `note` that names no text note and no badge, that holds an
  empty array, a boolean, a negative or a repeated index, or that names
  an entry the recipe does not have.
- A linked `target` or `avoid` rectangle that is empty, has a
  nonpositive side, or lies outside the oriented source.
- A linked `gap` that is negative, fractional or a boolean.
- A linked style whose `bend` is not zero.
- A linked arrow whose target lies outside the current crop, whose note
  group overlaps its target, whose head cannot reach, whose note group the
  canvas clips, whose note group is too large to measure within the pixel
  budget, whose requested gap is wider than the room between the note
  group and the target, or whose ink would touch a protected region.
- A `style` that is not a style name string or an object with exactly
`name` and the optional `scale`, whose name does not match the preset
name pattern, whose `scale` is not a finite number from 0.25 through 4,
or that resolves to no project style file and no bundled style.
- A style file whose own `name` differs from the requested one, or that is
not a JSON object of at most 64 KiB with exactly the known keys, `version`
1 and a string `name`; a preset layer that is not an object, a preset
name outside the pattern, a preset value that is not an object, a
position or content field in a preset, a `frame` key beyond
`corner_radius`, `border` and `shadow`, or a `spotlight` key beyond
`opacity`, `color` and `blur_radius`.
- A `preset` on an entry when the recipe names no `style`, an arrow
`style` naming a preset when the recipe names no `style`, or a preset
the named style does not define.
- A `targets` that is present but is not a nonempty object of at most 500
entries: a name outside the 1-through-40-character `a-z`, `0-9`, `_`, `-`
pattern, an entry that is not an object or does not hold exactly `x`, `y`,
`width`, `height` and the optional `label`, a boolean or out-of-range
coordinate, a rectangle outside the source, or a `label` that is not a
string of 1 through 200 characters.
- A target reference that mixes `target` with the fields it replaces, an
unknown or non-string target name, an `outset` outside -2000 through 2000,
a point reference with an unknown `anchor` or an unknown extra field, a
reference in a recipe without `targets`, or a reference that resolves to
a nonpositive width or height. `framecraft create --targets` rejects a
file that is not JSON with exactly `version` (1) and `targets`.
- A `colors --count` that is not an integer from 1 through 32, or a
  `colors` request on a missing project or a tampered source (the same
  verification failure render reports).
- Any style value the recipe parser rejects after expansion, with the
parser's own rule and message.

A rejected edit exits with status 2, prints the reason to stderr, and
writes no output.

## Editing by hand

The simplest workflow is to open the file, edit `crop`, `padding`, or
`background`, save, and re-render. Move the whole project directory
anywhere; the project is self-contained.

A missing or changed source makes render refuse. Import an intentional source
replacement into a new project rather than editing metadata to silence the
integrity check.

The `framecraft palette PROJECT --arrow INDEX [--color HEX]` command reads
the recipe and source exactly like render but never edits them; its exact
output fields and sampling rules are specified in
[usage.md](usage.md#inspect-palette-facts-read-only). Facts always describe
the pre-arrow composite, so no arrow's own color or effect ever appears in
them, and hidden targets report `null` contrasts rather than invented
evidence.

## Report

Each render writes a `*.report.json` next to the output. The report contains
SHA-256 hashes of the actual source, recipe, and output bytes, the source and
output dimensions, the resolved crop, padding, and background, `scale: 1`, and the explicit
literals `content_review: "not_performed"` and
`purpose_review: "not_performed"`. When the recipe names a style, the
report adds `"style": { "name", "scale", "origin": "project" |
"bundled", "sha256" }`, where `sha256` is of the style file's bytes and
`scale` is the effective scale (the integer `1` when the recipe gave
none). All other fields mirror the expanded recipe as they do now. `output_size` is the final size of the
written file, and `scale` stays the integer `1` when that size is the
native canvas size, and is the float `final_width / native_width` otherwise.
`padding` keeps the form the recipe used. When the recipe supplies a spotlight, the
report contains the resolved `spotlight` object (integer opacities normalize
to floats, as in `1` -> `1.0`); explicitly chosen optional controls appear in
it, including explicit zeros, while omitted controls stay absent. Without a
spotlight, the report has no `spotlight` field. When the recipe supplies
arrows, the report contains the resolved ordered `arrows` list with the same
integer tail/tip points, including geometry hidden by the current crop;
without one the report has no `arrows` field. A styled arrow's entry mirrors
every resolved style field (color uppercased, numbers normalized to floats)
and adds `template_sha256`: the SHA-256 of the bundled template asset
the arrow used (`tapered-v1.svg` or `straight-v1.svg`). Legacy entries
without `layer` stay exactly `{tail, tip}`; an explicit
`layer` is mirrored.
A linked arrow's entry mirrors its `note`, `target`, `gap`, `style` and
optional `avoid`, adds `template_sha256` as a styled arrow does, and adds
`resolved` with the resolved `tail`, `tip` and the inherent `layer`
`canvas`. It also adds `placement`, the measured facts behind that
resolution: the `note_bounds` of the whole note group, its `note_center`,
the `target_center`, the `source_perpendicular_miss` and
`target_perpendicular_miss` of the resolved axis, and the `note_clearance`
and `target_clearance` the painted ink actually keeps. These are the facts
of the resolution that painted the pixels, not a second calculation.
When the recipe supplies shapes, images or badges, the report contains the
resolved ordered lists with the same rules (colours uppercased, opacities
normalized); each image entry adds `sha256` of the asset bytes with its
`native_size` and `painted_size`, and each badge entry adds `font_sha256`
for the font its glyphs rendered from. A shape fill's `blend` mirrors
only when the recipe gave it. A frame's chrome mirrors under `frame.chrome`, and a
chrome with a title adds the sans `font_sha256` there. Without shapes,
images or badges the report has no such field. When the recipe supplies
an `order`, the report mirrors the five names under `order`; without one
there is no `order` field.
Frame, gradient, and text fields mirror into the report as resolved; a
blur or image backdrop mirrors its resolved form, and the image form's
entry adds the asset bytes' `sha256` and its `native_size`; each
text entry adds `font_sha256`, the SHA-256 of the bundled font file the
renderer used. A text entry that carries `max_width` mirrors it and then
adds `line_count`, the number of wrapped lines it painted; an entry
without `max_width` adds neither, so a recipe that uses none of the new
fields keeps its previous report shape. When the recipe supplies
redactions, the report contains the
resolved ordered `redactions` list; without one it has no `redactions`
field. When the recipe supplies an aspect ratio, the report adds the
resolved `aspect` object (with `align_x` and `align_y` filled in) and
`resolved_padding`, the four sides the grown canvas actually used. When
the recipe supplies a `targets` object, the report mirrors it as stored,
labels and all; without one it has no `targets` field. When the recipe
supplies an export object, the report mirrors it under `export` and
adds `native_size`, the canvas size before resampling. The report always
names the written format under `format` when the output is not a PNG, and
names it there as well whenever the recipe supplies an export object. The
report does not include the brief or the original source path.
