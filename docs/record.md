# Record a scripted page session

`framecraft record` plays a short script against a private headless Chrome
and writes an animated `.webp`, `.gif` or `.mp4`: the pointer moves, clicks,
types and scrolls through the page while a caption line narrates, and every
frame comes from the real page in a real browser.

```sh
uv run --locked python -m framecraft record SCRIPT OUTPUT [--force] [--chrome PATH]
    [--profile DIR]
```

OUTPUT ends in `.webp` (animated WebP), `.gif` or `.mp4`; a paired
`OUTPUT.report.json` is written alongside under the same exclusive-creation
and `--force` rules as render. Like capture, the command uses the network
and runs a browser: it loads the script's URL logged out, in a fresh
temporary profile, and makes the same requests a logged-out visitor's
browser makes, unless `--profile DIR` names a kept Chrome profile made by
`framecraft signin`, in which case the requests carry that profile's
sessions; see
[Capture a page behind a sign-in](capture.md#capture-a-page-behind-a-sign-in)
in the capture documentation for the profile contract and its privacy. The
temporary profile is deleted and the one Chrome process this command
started is terminated on every exit path; a kept profile is never
deleted, though Chrome may have written to it.

```json
{
  "version": 1,
  "url": "https://example.com/settings",
  "viewport": [1200, 800],
  "scale": 1,
  "fps": 12,
  "pointer": { "color": "#E4572E", "diameter": 28 },
  "captions": { "font": "sans", "size": 26, "color": "#FFFFFF", "plate": "#1E1A16" },
  "export": { "max_width": 1200, "quality": 80 },
  "steps": [
    { "caption": "Open the embed settings" },
    { "wait": 800 },
    { "click": "#app-embeds" },
    { "type": { "selector": "#search", "text": "Reviewsion" } },
    { "press": "Enter" },
    { "scroll": { "y": 400 } },
    { "hover": ".result:first-child" },
    { "wait": 1200 }
  ]
}
```

## The script

Strict JSON of at most 64 KiB (UTF-8, no duplicate keys, no nonfinite
numbers): exactly `version` (1), `url` (schemes `http`, `https` and `file`
only) and `steps` (1 through 100 entries), plus the optional `viewport`
(default `[1200, 800]`, each side 200 through 4000), `scale` (1 or 2,
default 1), `fps` (integer 2 through 30, default 12), `pointer`, `captions`
and `export`. Unknown fields reject; every rejection names the failing
path.

- `pointer`: omit for no visible pointer; present, it has exactly `color`
  (six-digit `#RRGGBB`) and `diameter` (8 through 120, CSS pixels). The
  pointer renders as a filled circle of that colour at 85 percent opacity
  with a 2 CSS pixel white edge, and starts at the viewport's centre.
- `captions`: styling for `caption` steps; any of `font` (a bundled font:
  `hand`, `sans`, `serif` or `mono`), `size` (10 through 120), `color` and
  `plate` (six-digit `#RRGGBB`), with the defaults shown above.
- `export`: `max_width` (16 through 100000) and `quality` (1 through 100)
  under the recipe rules those fields share; `scale` is not accepted here.
  The default quality is 80.

Each step is an object with exactly one key:

| Step | Value | Duration |
| --- | --- | --- |
| `wait` | milliseconds, 0 through 30000 | its value |
| `click` | a CSS selector | 800 ms: 400 travel, 400 click ring |
| `hover` | a CSS selector | 400 ms of travel |
| `type` | `selector` and `text` (1 through 500 characters) | 800 ms plus 60 ms per character |
| `press` | `Enter`, `Tab`, `Escape`, `Backspace`, `ArrowUp`, `ArrowDown`, `ArrowLeft`, `ArrowRight` or `Space` | none |
| `scroll` | `y` in CSS pixels, -20000 through 20000 | 500 ms |
| `caption` | text, 1 through 120 characters, or `""` to clear | none |

`click`, `hover` and `type` resolve their selector at the step's start: the
pointer travels from its current position to the element's centre over
400 ms with the smoothstep ease in-out curve, then a click presses and
releases through `Input.dispatchMouseEvent` and shows a ring in the
pointer colour that grows from the pointer diameter to twice it and fades
over 400 ms (the stroke is 8 percent of the diameter). `type` clicks the
element the same way, then inserts one character every 60 ms through
`Input.insertText`. `scroll` moves the page with `window.scrollBy` in equal
per-frame increments across its 500 ms. A caption shows from its step on,
centred on a rounded plate whose bottom edge sits 5 percent of the frame
height above the bottom, until a later caption clears it.

A selector that matches no visible element within 5 seconds fails the
recording with exit 4, naming the step's index. The total scripted
duration (every step's duration from the table above, summed) may not
exceed 120 seconds; a caption whose text would exceed 90 percent of the
frame width at the caption size times the scale rejects at parse time.

## The timeline

Frames are taken on a fixed clock, not from screencast events, so the
output is reproducible in length: the timeline is the scripted duration
plus a 500 ms tail, sampled every `1000 / fps` ms, and for each frame time
the recorder advances the script to that time (starting or finishing steps
whose time has come, interpolating pointer travel and scroll), then takes
one PNG screenshot of the viewport and waits for it before the next frame.
Wall-clock time may run slower than the timeline; frame durations in the
output follow the timeline. One overall deadline bounds the whole
recording: the scripted duration plus 60 seconds.

The pointer, its ring and the captions are drawn onto each captured frame
by this program, never injected into the page. Identical consecutive
frames are merged by the WebP and GIF encoders while their durations
accumulate, so a decoded animation can hold fewer frames than the report's
`frame_count`; the mp4 keeps every frame.

## Output

- `.webp`: Pillow animated WebP, `save_all`, per-frame duration, `loop=0`,
  `quality` from `export` (default 80), `method=4`.
- `.gif`: Pillow animated GIF with a single adaptive 255-colour palette
  built from every frame, `loop=0`, `disposal=1`, `optimize` on, no
  dithering.
- `.mp4`: frames piped as PNG to `ffmpeg` (found on `PATH`, or
  `FRAMECRAFT_FFMPEG`), H.264 `yuv420p` at a constant frame rate `fps`,
  with the CRF mapped from the quality as `round(51 - quality * 0.33)` and
  even dimensions (one pixel is cropped where a side is odd). Without
  ffmpeg, exit 4.
- `export.max_width` downsizes every frame once with LANCZOS, after the
  overlays are painted.

The paired report holds `version`, `script_sha256`, `output_sha256`, `url`,
`viewport`, `scale`, `fps`, `frame_count`, `duration_ms`, `output_size`,
`format`, `chrome_version`, `steps` (each step as given plus `start_ms` and
`end_ms`, and for `click`, `hover` and `type` the resolved element `box`),
and `captured_at` as a UTC ISO 8601 timestamp. With
`--profile` it also holds `"profile": "kept"` immediately before
`chrome_version`, and never the path.

The `box` uses frame pixels after resizing. Framecraft scales each axis
to the resized width or height, rounds the left and top edges down and
the right and bottom edges up. Boxes can extend outside the viewport.
The final MP4 crop removes an odd row or column without moving the box.

## Exit codes

- 0: the recording was written.
- 2: usage and script errors. A bad output suffix, an unreadable or
  invalid script, any parse rejection above, an existing output or
  report, or a `--profile` path that is not a framecraft profile.
- 4: environment failures. Chrome not found or failing, a selector that
  never appears, a step timing out or the overall deadline, ffmpeg
  missing for `.mp4`, the profile being in use by another framecraft
  command or open in another Chrome, or Chrome not opening the profile.

Any failure leaves no output, no report and no temporary profile behind;
a kept profile named by `--profile` is never deleted, though Chrome may
have written to it.

## Limits, stated plainly

- `record` uses the network and runs a browser, like `capture`; `signin`
  opens the URL in a visible Chrome. Every other framecraft command stays
  offline.
- Pages only: browser pages loaded logged out, in a fresh profile, unless
  `--profile` names a kept profile signed in through `framecraft signin`.
  No audio, no desktop or native-app recording, no timeline editor; the
  script is linear and every duration is fixed.
- Timing is scripted, not observed: a slow page needs longer `wait`
  steps, because the recorder samples the timeline rather than waiting for
  the page to settle. Content behind a sign-in is not recorded without
  `--profile`.
- Keep recordings short: a few seconds reads best in an article, the
  scripted ceiling is 120 seconds, and every frame is a full-viewport
  screenshot held in memory as PNG before encoding.
