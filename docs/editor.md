# The local preview editor

`framecraft edit` serves one project's real render on a local page so a
person can drag the things that have positions and see the result
immediately. It is a positioning aid, not an image editor: it creates no
layers, changes no styling, and writes only position numbers into
`recipe.json`, in place, after validating the result exactly as `validate`
does. An agent does not need it; it exists for adjusting positions by
hand.

## Command

```sh
uv run --locked python -m framecraft edit my-project
uv run --locked python -m framecraft edit my-project --port 4173 --no-open
```

- Serves on `127.0.0.1` only. `--port` defaults to 0, so the operating
  system picks a free port; `--port N` names one (0 through 65535).
- Prints one JSON line on stdout once it is listening, then runs until
  interrupted (Ctrl-C exits 0):

  ```json
  {"url": "http://127.0.0.1:51749/?token=2f0a...e1", "project": "my-project"}
  ```

- Opens the URL in the default browser unless `--no-open` is passed.
- A directory that is not a project, or a port outside 0 through 65535,
  exits 2 with one stderr line and no traceback.

Every request must carry the session's random token, 32 hex characters
fresh per run: the page through its `token` query parameter, the API
through its `X-Framecraft-Token` header. A missing or wrong token gets
403, as does any request whose `Host` header is not
`127.0.0.1:<port>` or `localhost:<port>`. Nothing on the machine, and
nothing off it, can drive the editor without the printed URL. The server
uses no network beyond its own loopback socket, and the page makes no
request to anything but that server.

## The page

A fixed 48 pixel top bar holds the project name, a pointer readout
(`x 1603  y 178` in source pixels), an Undo button and a one-line status
slot of fixed width (`Saved`, or `Invalid: <message>` truncated with an
ellipsis and a `title` attribute). The render below is scaled to fit the
window and centred, with its aspect ratio reserved before the image
loads, so nothing on the page moves while it loads, polls or reports.

Every positioned thing has an outline over the image: 1 pixel `#00C2FF`
for movable items, dashed `#8A8F98` for fixed ones, with the item's id in
a floating label on hover. Dragging a movable outline moves it with the
pointer, snapped to whole source pixels; the arrow keys nudge the focused
outline by 1 source pixel, or by 10 with Shift. The move is posted on
release, or 300 ms after the last key press, and the new render swaps in
only once it has loaded, so the old one stays visible in place until
then. A rejected move snaps the outline back and shows the message in the
status slot. Items are focusable in order and show a visible focus ring,
so the page works with the keyboard alone; the text is plain and literal,
and no external font or asset is loaded.

The page polls `/api/state` every second and refreshes when
`recipe_sha256` changes, so edits made by an agent or a text editor
appear on their own. An invalid recipe keeps the last render on screen
and shows the validation message.

## Items

`GET /api/state` returns, as JSON:

```json
{
  "recipe_sha256": "...",
  "native_size": [388, 248],
  "canvas": {"x": -64, "y": -24, "width": 388, "height": 248},
  "pane": {"x": 0, "y": 0, "width": 300, "height": 200},
  "items": [],
  "error": null
}
```

`canvas` and `pane` are the same source-pixel rectangles `validate`
prints, and `native_size` is the output canvas before export scaling.
`items` lists everything draggable, in source-pixel bounds, in order:
text notes, badges, image overlays, rect and ellipse shapes, each direct
arrow's `tail` and `tip` (1 by 1 point bounds), each spotlight region and
each redaction. Text, badge and image bounds are the same complete ink
extents `measure` prints.

Each item is `{"id", "kind", "label", "bounds", "movable"}` with a
`reason` string when it is fixed. Ids name the authored position:
`texts[0]`, `badges[1]`, `images[0]`, `shapes[0]`, `arrows[0].tail`,
`arrows[0].tip`, `spotlight.regions[0]`, `redactions[0]`. An item is
fixed when its position in the authored recipe is a target reference
(reason: "its position is a target reference") or when the arrow is
linked (reason: "the arrow is linked and follows its note group"; a
linked arrow's two point items show its resolved endpoints, and moving
its note re-aims it). Line shapes have no rectangle and no item.

When the recipe does not load or validate, `error` holds the message
`validate` would print, `items` is empty and the other fields are null.

## Renders, moves and undo

- `GET /api/render.png?v=<recipe_sha256>` returns the composition as PNG
  at native size, before export scaling; `v` only busts caches. An
  invalid recipe gets 409 with a JSON error.

- `POST /api/move` with
  `{"recipe_sha256", "id", "dx", "dy"}` (integers in source pixels) adds
  the delta to that item's authored position in the authored recipe JSON
  - never the expanded one - leaving every other value untouched, and
  writes the file back with two-space indentation and a trailing newline
  through the same sibling-temporary replacement render uses. The result
  is validated exactly as `validate` does first: an invalid result
  changes nothing and returns 422 with the message. A stale
  `recipe_sha256` returns 409. Malformed bodies, unknown ids and
  positions that are not authored numbers return 400 or 422 with a JSON
  error and write nothing. Success returns the new state.

- `POST /api/undo` restores the recipe bytes from before the last
  successful move made in this session (a stack of at most 100). It
  returns 409 when the file changed on disk since that move, and 404 when
  the stack is empty. Success returns the new state.

## Exit codes

0 after Ctrl-C or another clean shutdown; 2 for a usage error (a
directory that is not a project, a bad port). Unexpected failures print
one `framecraft:` line to stderr.
