# Capture a web page

`framecraft capture` turns a web page into a project in one step: it loads
the URL in a private headless Chrome, takes a PNG screenshot, and creates
the project `framecraft create` would create from that image, with the
page's element boxes recorded as the recipe's `targets` so later edits
reference controls by name instead of by hand-typed coordinates.

```sh
uv run --locked python -m framecraft capture URL PROJECT --brief "Why this page."
    [--viewport WxH] [--scale N] [--full-page] [--expand CSS] [--wait MS]
    [--timeout S] [--target NAME=CSS ...] [--auto-targets] [--chrome PATH]
    [--style NAME] [--profile DIR]
```

## What it does

- Loads `URL` (schemes `http`, `https` and `file` only) in a headless
  Chrome with a fresh temporary profile, `--hide-scrollbars`, the given
  `--viewport` (default `1200x900`, each side 200 through 8000) and
  `--scale` as the device pixel ratio (default 2, integer 1 through 4).
- Waits for the page's load event plus `--wait` milliseconds (default 500,
  0 through 60000), reads the element boxes, and takes a PNG screenshot.
  With `--full-page` the screenshot covers the document's full scroll
  width and height instead of the viewport.
- Creates the project exactly as `create` would: the same `source`, the
  same identity `recipe.json`, the same JSON on stdout, the same
  admission rules (a screenshot over the 40-million-pixel limit rejects).
  `--style NAME` behaves as on `create`.
- Writes `capture.json` into the project: `version` (1), `url`,
  `viewport` as `[width, height]`, `scale`, `full_page`, `chrome_version`
  (the browser's own product string), `document_size` in CSS pixels as
  `[width, height]`, and `captured_at` as a UTC ISO 8601 timestamp.
  Render ignores this file. With `--expand` the file gains one more key,
  `expand`, described below.

Chrome is found in this order, first hit wins: `--chrome`, the
`FRAMECRAFT_CHROME` environment variable,
`/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`,
`/Applications/Chromium.app/Contents/MacOS/Chromium`, then
`google-chrome`, `chromium`, `chromium-browser`, `chrome` on `PATH`.
The whole capture is bounded by `--timeout` seconds (default 30, 1 through
600). The one Chrome process this command started is terminated on every
exit path; the temporary profile is deleted with it, while a kept profile
named by `--profile` is never deleted, though Chrome may have written to
it.

## Target names

`--target NAME=CSS` records the first element matching the CSS selector
whose clipped box has positive area, under `NAME`. `NAME` follows the
target name pattern (1 through 40 characters of `a-z`, `0-9`, `_`, `-`)
and may not repeat. A selector that matches nothing rejects with exit 2,
naming the target.

`--auto-targets` adds a target for every visible element matching

```css
a, button, input, select, textarea, summary, label, h1, h2, h3,
[role=button], [role=link], [role=tab], [role=menuitem],
[role=checkbox], [role=switch]
```

that has a positive-area clipped box and a nonempty name: the first
nonempty of `aria-label`, trimmed `innerText`, `placeholder`, `value`,
`name`, `id`. The target's name is `<tag or role>-<slug>`, where the tag
name is used for tag matches and the ARIA role for role matches, and the
slug is the element's name lowercased with every run of characters outside
`a-z0-9` replaced by `-` and trimmed of `-`; the whole name cuts to 40
characters, a repeat gets `-2`, `-3` and so on, and the target's `label`
is the element's name cut to 200 characters. Elements are taken in
document order, at most 300. Explicit `--target` names win over an
automatic target of the same name.

Chrome reports element boxes in CSS pixels relative to the viewport.
Viewport captures use those coordinates directly. For `--full-page` and
`--expand`, Framecraft adds the page's scroll offset, including fractional
pixels, to locate each box in the document.

Framecraft multiplies the coordinates by the device pixel ratio, rounds
the edges outward, and clips the box to the image. At 3x scale, a single
device pixel spans a third of a CSS pixel. To avoid adding a pixel from
rounding error, Framecraft snaps nearly whole coordinates to the nearest
integer on spans at least one device pixel long. The tolerance grows with
the coordinate and stays below 0.003 device pixels.

After capture, `framecraft preview PROJECT WORK.png --targets` outlines every
target with its name. Recipe layers can [reference targets by name](recipe.md#named-targets).

## Expand a scrolling panel

Many pages never scroll the document: the page is a fixed shell and one
panel inside it scrolls, a chat log, a settings list, a table. For such a
page a full-page capture returns one screenful, because the document is
no taller than the viewport. `--expand CSS` captures that panel in full:

```sh
uv run --locked python -m framecraft capture URL PROJECT --brief "Why" \
    --expand "#log"
```

The flag may be given once. The first element matching the CSS selector
is the expand target. The command lays the page out so that the target
shows all of its vertical content with nothing left to scroll, then takes
one screenshot of the whole document. The image is the whole page with
the panel at full height, not the panel alone, so the caller crops in the
recipe. Horizontal overflow is left as it is. `--expand` implies the
full-document clip that `--full-page` uses, and `--full-page` may be
given with it and changes nothing.

The procedure runs after the load event and the first `--wait` pause, and
before the page's element boxes are read, so every `--target` and
`--auto-targets` box is a position in the expanded image.

Two methods can open the target. The viewport method raises the emulated
viewport height by the target's overflow, which grows a panel whose size
follows the viewport, such as an app shell's flexible grid row. The style
method sets `height: auto`, `max-height: none` and `overflow: visible` as
inline important styles on the target, which opens a box that has a fixed
height of its own.

`capture.json` gains one key when the flag was given:

```json
"expand": { "selector": "#log", "methods": ["viewport"], "viewport_height": 2360 }
```

`methods` lists the distinct methods that changed something, in the order
`viewport`, `style`, and is empty when the target had nothing to scroll.
`viewport_height` is the final emulated viewport height in CSS pixels,
while `viewport` keeps the size that was asked for. `full_page` is true
whenever the capture is the whole document, so `--expand` alone records
it as well.

The limits of the expansion:

- Content the panel loads only when it is scrolled, an infinite list, is
  not loaded: the image holds what the page had rendered.
- The style method changes the element's own layout rules, so a panel
  whose look depends on its fixed height can render differently from the
  live page. `capture.json` records which method ran.
- Sticky elements inside the panel sit where the expanded layout puts
  them.
- Horizontal overflow is not expanded.

A selector that matches nothing, and a panel that cannot be shown whole,
both reject with exit 2.

## Capture a page behind a sign-in

By default the page is loaded logged out, in a fresh temporary profile,
so content behind a sign-in is not captured. To capture such a page, sign
in once into a profile framecraft keeps, then name that profile on every
capture:

```sh
uv run --locked python -m framecraft signin ~/.framecraft-profiles/work \
    https://example.com/login
uv run --locked python -m framecraft capture https://example.com/settings \
    my-project --brief "Where the setting lives." \
    --profile ~/.framecraft-profiles/work
```

`signin PROFILE URL` opens one ordinary, visible Chrome window on that
profile. It is an ordinary browser on purpose: no headless flag, no
debugging pipe, no automation flag, because sites refuse sign-in to a
browser that reports automation. Sign in in the window, then quit that
Chrome (Cmd+Q on macOS); the command, which waited with no deadline,
finishes and prints one JSON object naming the profile, whether this call
created it, and the URL. `--chrome PATH` chooses the executable exactly
as on capture, and Ctrl-C and SIGTERM terminate the window and still exit
0, so a backgrounded sign-in never leaves its Chrome running. After it
starts Chrome, the command requires Chrome's lock in the profile to name
that Chrome. A window that handed itself to an already-running Chrome, or
a managed Chrome sent to another directory, ends with exit 4 instead of a
success, and so does a sign-in stopped before the command had seen its
Chrome hold the profile.

`capture --profile DIR` and `record --profile DIR` run Chrome on the kept
profile, so the requests carry the sessions signed in there: Chrome's
arguments do not change except that `--user-data-dir` names the kept
profile. `capture.json` records `"profile": "kept"` immediately
before `chrome_version` when the flag was given, and never records the
path; `record`'s `.report.json` does the same.

One command uses a profile at a time. capture, record and signin each
reserve the profile, with a lock on the marker file, from just before
they start Chrome until that Chrome is gone, and a second framecraft
command on the same profile exits 4 saying the profile is in use by
another framecraft command.

A Chrome started any other way shows in the profile's `SingletonLock`, a
symlink naming the pid of the Chrome that holds the directory. The lock
blocks only while that pid is a running process named like a Chrome
(`Google Chrome`, `chromium`, `chrome`); the three commands refuse such a
profile with exit 4, because a second Chrome on the same directory exits
at once. A lock naming a pid that is not running, or running under
another name, is a leftover or another process, and is ignored. When the
process cannot be looked up at all, a lock whose pid is still alive
refuses the profile.

Each command also requires the lock to name the Chrome it started:
capture and record before they load the page; signin must see it within
ten seconds of starting Chrome. When it does not, that Chrome is not on the profile,
and the command exits 4 saying `Chrome did not open the profile <path>;
another Chrome may hold it, or a managed UserDataDir policy may override
--user-data-dir`.

The profile contract:

- A framecraft profile is a directory holding the marker file
  `framecraft-profile.json`, a regular file with exactly `{"version": 1}`
  and a newline: a symlink to another profile's marker, or a FIFO, is not
  a marker. `signin` creates a missing directory (parents included) or
  adopts an empty one, at mode 0700, writing a `.gitignore` holding `*`
  so the directory ignores its own contents in git, and the marker; a
  failure partway removes what it wrote. A directory that already holds
  the marker is returned as it stands, with its mode set back to 0700 and
  a missing `.gitignore` written again. A `.gitignore` that is anything
  else (other content, a directory, a symlink) is never replaced:
  `signin` exits 2 naming it. The JSON's `created` is true when this call
  wrote the marker.
- Anything else is refused with exit 2, naming the path and saying it is
  not a framecraft profile: a file, a nonempty directory without the
  marker, a marker with any other content. `--profile` never creates
  anything; a missing path or a directory without the marker rejects the
  same way, pointing at `signin`. `capture` and `record` also refuse,
  with exit 2, a profile whose mode lets group or other users in, naming
  the `chmod 700` command that closes it; `signin` instead sets the mode
  back to 0700. They refuse the same way a profile whose `.gitignore` is
  missing, pointing at `signin`, which puts it back, or changed, saying
  to remove it first.
- These checks catch mistakes, not other people. framecraft is a
  single-user tool and does not defend a profile against another account
  on the same machine: keep the profile under a directory only you can
  write to.
- No framecraft command reads, lists or prints anything inside a profile
  beyond the marker, the `.gitignore` and `SingletonLock`.
- A kept profile is never deleted on any exit path: not on success, not
  on usage failure, not when Chrome exits early or times out. Chrome may
  have written to it; that is the point of keeping it.

The privacy of a kept profile, stated plainly:

- The profile directory holds the session cookies of every site signed
  in there. Treat it as a credential: whoever can use the directory as
  your user account can act as you on those sites. Keep it out of
  repositories and project folders; the `.gitignore` framecraft writes
  covers only the profile directory itself.
- Deleting the directory removes those sessions from this machine. To
  end a session on the site too, sign out in the `signin` window first.
- A signed-in page shows account details, so redact with `fill` before
  sharing a render.
- With `--auto-targets`, the recipe's target labels are text copied from
  the signed-in page, and `fill` covers pixels only, so a project folder
  holds that text; `fill` does not apply to a recording at all.

## Exit codes

- 0: the project was created.
- 2: usage and validation errors. A bad flag value, a URL scheme other
  than `http`, `https` or `file`, a selector that matches nothing, an
  image that fails the 40-million-pixel admission limit, a blank brief, an
  unknown style, an existing project directory, or a `--profile` path
  that is not a framecraft profile.
- 4: environment failures. Chrome not found, Chrome exiting early, a
  navigation error, the capture timing out, the profile being in use by
  another framecraft command or open in another Chrome, or Chrome not
  opening the profile.

Any failure leaves no project directory and no temporary profile behind;
a kept profile named by `--profile` is never deleted, though Chrome may
have written to it.

## Limits, stated plainly

- `capture` and `record` are the only framecraft commands that use the
  network and run a browser headless; `signin` opens a visible one a
  person drives. Every other command stays offline. If the URL is public
  and no `--profile` is given, this
  command makes the same requests a logged-out visitor's browser makes;
  with `--profile`, the requests carry that profile's sessions.
- The page is loaded logged out, in a fresh temporary profile: no
  cookies, no sessions, no extensions, no saved passwords. Content behind
  a sign-in is not captured, unless `--profile` names a kept profile
  signed in through `framecraft signin`; then the requests carry that
  profile's sessions. See
  [Capture a page behind a sign-in](#capture-a-page-behind-a-sign-in)
  for the profile contract and its privacy.
- Headless Chrome reports itself in its user agent, so a site can refuse
  the capture even when the sign-in worked.
- A site whose sign-in cookie lasts only for the browser session loses it
  when the sign-in window is quit.
- Full-page capture scrolls the document into one image: sticky headers
  and footers can repeat at each screenful and lazily loaded content may
  never load. An inner scroll container (a scrolling panel inside the
  page) is captured as it currently sits, unless `--expand` names it and
  opens it. Check a full-page capture in `preview` before framing it.
