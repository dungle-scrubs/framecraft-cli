# House styles

A style turns the house-style values into data: a JSON file a recipe names
once, so an article keeps one visual treatment across every image without
retyping thirty values. Four styles ship with the CLI, packaged in the
wheel: `editorial`, `marker`, `midnight` and `studio`.

Sizes in the bundled styles assume a 2x capture. For a 1x capture name the
style with `scale: 0.5`; see the scale rules below.

## Naming a style

A recipe's optional top-level `style` field is either a name string
(`"style": "studio"`) or an object with `name` and the optional `scale`
(`{"name": "studio", "scale": 0.5}`). Resolution checks
`PROJECT/styles/<name>.json` first, then the bundled styles; a project
style wins over a bundled style of the same name. Every other rule of the
expansion lives in [recipe.md](recipe.md#styles-and-presets).

## Using presets

Presets fill one entry's styling, never its position or content:

```json
"style": "studio",
"texts": [
  { "text": "Ship the page", "at": { "x": -220, "y": 70 }, "preset": "headline" }
],
"arrows": [
  { "tail": { "x": 340, "y": 260 }, "tip": { "x": 240, "y": 130 }, "style": "default" },
  { "tail": { "x": 330, "y": 280 }, "tip": { "x": 220, "y": 150 },
    "style": { "preset": "secondary", "bend": 40 } }
],
"badges": [ { "text": "1", "at": { "x": -180, "y": 300 }, "preset": "step" } ],
"shapes": [ { "x": 60, "y": 40, "width": 120, "height": 90, "preset": "focus" } ]
```

The preset's fields are the defaults and the entry's own fields override
them, so `"bend"` stays a per-arrow decision and any value can differ where
the image needs it. An arrow's `style` may be the preset name string or an
object carrying `preset` plus overrides; a linked arrow accepts both forms
the same way, and its `bend` must stay zero.

## The style file format

A style is a JSON object, at most 64 KiB, with exactly these keys, all but
`version` and `name` optional: `version` (must be 1), `name`, `background`,
`frame`, `spotlight`, `texts`, `arrows`, `badges`, `shapes`.

- `background` is any recipe background (a hex colour, a linear gradient
  object, or a blur or image backdrop) and is used when the recipe omits
  its own. An image backdrop in a style resolves against the project's
  own `assets/` directory when the recipe renders.
- `frame` accepts `corner_radius`, `border` and `shadow` only; the recipe's fields
  win field-wise, and a recipe without `frame` gets the style's.
- `spotlight` accepts `opacity`, `color`, `blur_radius` only; the values
  fill in what a recipe's own spotlight omits. A recipe without a
  spotlight gets none.
- `texts`, `arrows`, `badges`, `shapes` each map a preset name (1 through
  40 characters of `a-z`, `0-9`, `_`, `-`) to a partial entry of that
  layer: any subset of the fields that layer's recipe entry (or, for
  `arrows`, the arrow `style` object) accepts, except position and content
  fields (`text`, `at`, `x`, `y`, `width`, `height`, `tail`, `tip`,
  `from`, `to`, `note`, `target`, `gap`, `avoid`), which reject in a
  style. A shape preset may carry `blend` inside its `fill` (the
  highlighter blend is styling, not position); line presets carry
  `type: "line"` with `stroke` and `cap`, while `from` and `to` stay in
  the recipe.

The file is checked structurally when loaded (a JSON object, known keys,
the preset name pattern, preset values are objects, no forbidden field,
`version` is 1, `name` is a string, and the file's own `name` equals the
requested name). Field values are validated by the existing recipe parser
after expansion, so a bad colour or an out-of-range size rejects with the
recipe parser's own message.

### Scale

`scale` (0.25 through 4, default 1) multiplies every pixel dimension the
style supplies before merging: text `size`, `tracking`, glow `radius`,
plate `padding` and `corner_radius`, underline `width`; arrow
`shaft_width`, `head_size`, `bend`, `rounding`, `border_width`,
`glow_sigma`; badge `diameter` and border `width`; shape `corner_radius`
and stroke `width`; frame `corner_radius`, border `width`, shadow
`offset_x`, `offset_y`, `blur`; spotlight `blur_radius`; and a blur
backdrop's `radius`. Integer-typed fields round half up and never fall
below the field's minimum; float fields scale unchanged; every upper
bound stays the parser's own rule. Recipe-authored values are never
scaled.

## Bundled presets

Every bundled arrow preset carries `template` `tapered-v1` and `bend` 0;
where the house style allows a curved arrow, the recipe overrides `bend`
per arrow.

### editorial

Calm and precise: a cool grey gradient, quiet greys, a sans headline,
titled note pairs, and restrained red arrows with a white edge.

| Layer | Preset | Values |
| --- | --- | --- |
| background | - | linear gradient `#F6F7F9` to `#E4E8EF`, angle 0 |
| frame | - | `corner_radius` 14; shadow `0, 14`, blur 34, `#000000`, opacity 0.24 |
| spotlight | - | opacity 0.35 |
| texts | `headline` | sans 48/700 `#111827` |
| texts | `note_title` | sans 30/650 `#111827` |
| texts | `note_body` | sans 26/400 `#4B5563`, line height 1.35 |
| arrows | `default` | `#E5484D`, shaft 14, head 42, rounding 3, border 2, glow 0 |

### marker

Playful and warm: a cream background, a soft dark shadow, handwriting for
the headline with a waved accent underline, warm red handwriting notes,
and bold red arrows with a white edge. Curved arrows take `bend` 60 to 70
of either sign.

| Layer | Preset | Values |
| --- | --- | --- |
| background | - | `#FBF7F0` |
| frame | - | `corner_radius` 18; shadow `0, 10`, blur 28, `#000000`, opacity 0.28 |
| spotlight | - | opacity 0.4 |
| texts | `headline` | hand 84/700 `#1F1F28`, line height 1.05, `wave` underline `#E5484D` width 6 |
| texts | `note` | hand 46/600 `#B01822`, line height 1.1 |
| arrows | `default` | `#E5484D`, shaft 18, head 48, rounding 3, border 3, glow 0 |

### midnight

Dark and striking: a near-black gradient, a white handwriting headline
with a golden glow, soft light sans notes, and golden arrows with a soft
glow.

| Layer | Preset | Values |
| --- | --- | --- |
| background | - | linear gradient `#1B1F2E` to `#0D1018`, angle 0 |
| frame | - | `corner_radius` 16; shadow `0, 18`, blur 40, `#000000`, opacity 0.6 |
| spotlight | - | opacity 0.55 |
| texts | `headline` | hand 80/700 `#FFFFFF`, glow `#FFC440` radius 10 |
| texts | `note` | sans 28/550 `#F0F2F8`, glow `#0D1018` radius 8 |
| arrows | `default` | `#FFC440`, shaft 18, head 48, rounding 3, border 0, glow 4 |

### studio

Editorial and warm: a warm paper gradient with a warm brown shadow, a
white spotlight wash, a serif headline under a tracked mono eyebrow, note
labels and titles with numbered badges, an accent-outlined focus group,
and terracotta arrows with a muted secondary variant. The browser chrome
and its tall top padding stay recipe fields: add `frame.chrome` (browser,
light, height 56, the page's host and path as the title) and top padding
of at least 220 yourself, so the headline sits above the bar.

| Layer | Preset | Values |
| --- | --- | --- |
| background | - | linear gradient `#F7F3EC` to `#EDE6DA`, angle 0 |
| frame | - | `corner_radius` 16; shadow `0, 18`, blur 40, `#3B2F20`, opacity 0.22 |
| spotlight | - | opacity 0.55, `color` `#FFFFFF` (a light wash) |
| texts | `eyebrow` | mono 22/500 `#E4572E`, `transform` upper, tracking 3 |
| texts | `headline` | serif 64/600 `#1E1A16`, line height 1.1 |
| texts | `subhead` | sans 26/400 `#5B544B` |
| texts | `note_label` | mono 20/500 `#E4572E`, tracking 3 |
| texts | `note_title` | sans 30/650 `#1E1A16` |
| texts | `note_body` | sans 24/400 `#5B544B`, line height 1.35 |
| arrows | `default` | `#E4572E`, shaft 14, head 42, rounding 3, border 0, glow 0 |
| arrows | `secondary` | `#6B645A`, shaft 14, head 42, rounding 3, border 0, glow 0 |
| badges | `step` | diameter 40, `#E4572E`, text `#FFFFFF`, sans 700 |
| shapes | `focus` | rect, `corner_radius` 14, stroke `#E4572E` width 4, layer canvas |
| shapes | `key` | rect, fill `#E4572E` opacity 0.12 |

Secondary notes use `#6B645A` for the label, the text and the arrow: take
`secondary` for the arrow and override the label and body colours with
`#6B645A` where a quieter note is wanted.

A plate (`plate` with the accent colour and white text) suits a single
callout label in any style; plates stay recipe fields, per note.

## Frames, backdrops and arrow templates

A style can carry a `border` in its `frame` and either backdrop as its
`background`, so one article keeps the frame treatment everywhere. Judge
them per article, with facts in hand:

- A `border` earns its place when the screenshot is light on a light
  background and the pane edge would otherwise dissolve; a quiet colour
  near the background beats a loud accent for that job. It needs its
  padding: every side at least the border width, the top also holding
  the chrome bar when one is present.
- A blur or image backdrop sets a mood behind the whole frame and is
decoration only: the blurred copy is built from the cropped, redacted
pane, it never hides anything the pane itself does not hide, and a plain
colour or gradient stays the right choice whenever the backdrop does not
serve the brief. A style's blur `radius` scales with the style `scale`.
- Read `framecraft colors PROJECT` before choosing a background or an
accent: the reported shares and edge colours say what the pane and its
rim actually hold, so a background can sit away from them on purpose.
- Both arrow templates take the same fields: `tapered-v1` for the
default hand-drawn look, `straight-v1` when the uniform shaft reads
better on diagrams and dense UI. One article may mix them, though a
house style usually keeps one.

## Customizing

Copy a bundled style into the project and edit it:

```sh
mkdir -p my-project/styles
uv run --locked python -m framecraft styles studio > my-project/styles/studio.json
```

The printed object is already a valid style file. A project style of the
same name replaces the bundled one everywhere, and the render report says
which one was used:

```json
"style": { "name": "studio", "scale": 1, "origin": "project", "sha256": "..." }
```

`origin` is `"project"` or `"bundled"`, and `sha256` is of the style
file's bytes. `framecraft validate my-project --expanded` prints the exact
expanded recipe the parser accepted, which is the quickest way to see what
a style and its presets supplied.
