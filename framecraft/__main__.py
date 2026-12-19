"""Command-line entry point for framecraft.

Subcommands:
  create  PROJECT_DIR from IMAGE with a nonblank brief and an optional style
  capture PROJECT_DIR from a URL in a private headless Chrome, with targets
  record  SCRIPT to OUTPUT (.webp, .gif, .mp4) from a scripted Chrome session
  signin  PROFILE URL in a visible Chrome on the kept profile, to sign in once
  ocr     INPUT (a project or an image) recognized locally into named targets
  render  PROJECT_DIR to OUTPUT (.png, .jpg, .jpeg, .webp) with paired report
  batch   MANIFEST renders every project it names, with paired reports
  compose COMPOSITION joins finished images into one OUTPUT with a report
  palette PROJECT_DIR --arrow INDEX [--color HEX] facts to stdout
  colors  PROJECT_DIR [--count N] colour facts of the redacted crop
  validate PROJECT_DIR geometry facts to stdout, read-only
  measure  PROJECT_DIR label bounds in source pixels to stdout, read-only
  preview  PROJECT_DIR to a gridded OUTPUT.png working aid
  styles  the bundled style names, or one bundled style's JSON object
  edit    PROJECT_DIR serves the local preview editor until interrupted

Successful commands print one JSON object on stdout. User errors print a
concise diagnostic to stderr, exit with code 2, and omit tracebacks. A
valid batch manifest whose renders partly fail prints its JSON summary,
one stderr line per failure, and exits with code 3. capture, record and
signin run a browser and use the network; capture and record run it
headless, loading the URL logged out unless --profile names a kept profile
made by signin. Their environment failures (Chrome not found or exited,
navigation errors, timeouts, ffmpeg missing for record's .mp4) exit with
code 4, as do ocr's environment failures (no helper available, the helper
failing, timing out).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .batch import BatchError, render_batch
from .colors import ColorsError, color_facts
from .compose import ComposeError, compose_images
from .inspection import InspectionError, measure_project, validate_project
from .palette import PaletteError, palette_facts
from .preview import PreviewError, preview_project
from .project import ProjectError, create_project
from .render import RenderError, render_project
from .styles import (
    StyleError,
    bundled_style_object,
    styles_overview,
)


def _add_profile_argument(parser: argparse.ArgumentParser) -> None:
    """The one ``--profile`` flag capture and record share."""
    parser.add_argument(
        "--profile",
        type=Path,
        metavar="DIR",
        help=(
            'Run Chrome on the kept profile that "framecraft signin" made at '
            "DIR, so its requests carry the sessions signed in there "
            "(default: a fresh temporary profile, logged out)."
        ),
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="framecraft",
        description="Local CLI for editable still-image framing.",
    )
    parser.add_argument("--version", action="version", version=f"framecraft {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create", help="Create a project from an image and a brief.")
    create.add_argument("image", type=Path, help="Path to a PNG or JPEG screenshot.")
    create.add_argument("project", type=Path, help="Path to a new project directory.")
    create.add_argument(
        "--brief",
        required=True,
        help="Nonblank description of why this image is being framed.",
    )
    create.add_argument(
        "--style",
        metavar="NAME",
        help="Name a bundled style in the new recipe (see `framecraft styles`).",
    )
    create.add_argument(
        "--targets",
        metavar="FILE",
        type=Path,
        help="JSON file with version 1 and named target rectangles, validated against the image.",
    )

    render = sub.add_parser("render", help="Render a project to a new PNG, JPEG or WebP output.")
    render.add_argument("project", type=Path, help="Path to an existing project directory.")
    render.add_argument(
        "output",
        type=Path,
        help="Path to a new .png, .jpg, .jpeg or .webp output. The .report.json is alongside.",
    )
    render.add_argument(
        "--force",
        action="store_true",
        help="Replace an existing output and report instead of refusing to overwrite them.",
    )

    batch = sub.add_parser(
        "batch",
        help="Render every project a manifest names, in one call.",
        epilog=(
            "Exit status:\n"
            "  0  every entry rendered\n"
            "  3  the manifest was valid but at least one entry failed; the JSON\n"
            "      summary still prints on stdout and each failure prints one\n"
            "      'framecraft: PROJECT: ERROR' line on stderr\n"
            "  2  malformed manifest or usage error"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    batch.add_argument(
        "manifest",
        type=Path,
        help="Path to a batch manifest: JSON with version 1 and a renders array.",
    )
    batch.add_argument(
        "--force",
        action="store_true",
        help="Replace existing outputs and reports instead of refusing to overwrite them.",
    )

    compose = sub.add_parser("compose", help="Join finished images into one composition.")
    compose.add_argument(
        "composition",
        type=Path,
        help="Path to a composition JSON file naming 2 through 12 finished images.",
    )
    compose.add_argument(
        "output",
        type=Path,
        help="Path to a new .png, .jpg, .jpeg or .webp output. The .report.json is alongside.",
    )
    compose.add_argument(
        "--force",
        action="store_true",
        help="Replace an existing output and report instead of refusing to overwrite them.",
    )

    palette = sub.add_parser("palette", help="Print read-only palette facts for one saved arrow.")
    palette.add_argument("project", type=Path, help="Path to an existing project directory.")
    palette.add_argument(
        "--arrow",
        required=True,
        type=int,
        metavar="INDEX",
        help="Zero-based index into the recipe's saved arrows array.",
    )
    palette.add_argument(
        "--color",
        default="#E5484D",
        metavar="HEX",
        help="Candidate color as six-digit #RRGGBB (default: the preferred red #E5484D).",
    )

    colors = sub.add_parser(
        "colors", help="Print read-only colour facts of the cropped, redacted pane."
    )
    colors.add_argument("project", type=Path, help="Path to an existing project directory.")
    colors.add_argument(
        "--count",
        type=int,
        default=8,
        metavar="N",
        help="How many colours to report, integer 1 through 32 (default 8).",
    )

    validate = sub.add_parser(
        "validate", help="Print the resolved canvas, pane and output geometry, read-only."
    )
    validate.add_argument("project", type=Path, help="Path to an existing project directory.")
    validate.add_argument(
        "--expanded",
        action="store_true",
        help="Also print the expanded recipe object the parser accepted.",
    )

    measure = sub.add_parser(
        "measure", help="Print where every label paints, in source pixels, read-only."
    )
    measure.add_argument("project", type=Path, help="Path to an existing project directory.")

    preview = sub.add_parser(
        "preview", help="Write a gridded working-aid PNG of the project, never an export."
    )
    preview.add_argument("project", type=Path, help="Path to an existing project directory.")
    preview.add_argument(
        "output",
        type=Path,
        help="Path to a new .png preview. No report file is written.",
    )
    preview.add_argument(
        "--max-width",
        type=int,
        default=1600,
        metavar="N",
        help=(
            "Downscale to at most this many pixels wide, never upscaled "
            "(integer 200 through 8000, default 1600)."
        ),
    )
    preview.add_argument(
        "--grid",
        type=int,
        metavar="STEP",
        help="Grid step in source pixels (integer 1 through 100000, default: automatic).",
    )
    preview.add_argument(
        "--source",
        action="store_true",
        help="Show the whole redacted source instead of the full composition.",
    )
    preview.add_argument(
        "--targets",
        action="store_true",
        help="Outline every named target that intersects the shown area, with its name.",
    )
    preview.add_argument(
        "--force",
        action="store_true",
        help="Replace an existing preview instead of refusing to overwrite it.",
    )

    styles = sub.add_parser("styles", help="List the bundled styles, or print one bundled style.")
    styles.add_argument(
        "name",
        nargs="?",
        metavar="NAME",
        help="Optional bundled style name; print its JSON object to edit as a project style.",
    )

    capture = sub.add_parser(
        "capture",
        help="Capture a web page in a private headless Chrome into a new project.",
        epilog=(
            "Exit status:\n"
            "  0  the project was created\n"
            "  2  usage or validation error: a bad flag value, a URL scheme other than\n"
            "      http, https or file, a selector that matches nothing, or an image that\n"
            "      fails the 40-million-pixel admission limit\n"
            "  4  environment failure: Chrome not found, Chrome exited early, a navigation\n"
            "      error, the capture timed out, or a --profile that is in use, open in\n"
            "      another Chrome, or not the profile Chrome opened\n"
            "\n"
            "capture uses the network and runs a browser, as record does.\n"
            "See docs/capture.md for the flags, naming rules and limits."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    capture.add_argument("url", help="http, https or file URL to capture.")
    capture.add_argument("project", type=Path, help="Path to a new project directory.")
    capture.add_argument(
        "--brief",
        required=True,
        help="Nonblank description of why this page is being framed.",
    )
    capture.add_argument(
        "--viewport",
        default="1200x900",
        metavar="WxH",
        help="Viewport size, each side 200 through 8000 (default: 1200x900).",
    )
    capture.add_argument(
        "--scale",
        type=int,
        default=2,
        metavar="N",
        help="Device pixel ratio, integer 1 through 4 (default: 2).",
    )
    capture.add_argument(
        "--full-page",
        action="store_true",
        help="Capture the whole document instead of the viewport.",
    )
    capture.add_argument(
        "--expand",
        action="append",
        default=[],
        metavar="CSS",
        help="Capture an inner scrolling panel in full: lay the page out so the first "
        "element matching CSS shows all of its content.",
    )
    capture.add_argument(
        "--wait",
        type=int,
        default=500,
        metavar="MS",
        help="Milliseconds to wait after the load event, 0 through 60000 (default: 500).",
    )
    capture.add_argument(
        "--timeout",
        type=int,
        default=30,
        metavar="S",
        help="Seconds for the whole capture, 1 through 600 (default: 30).",
    )
    capture.add_argument(
        "--target",
        action="append",
        default=[],
        metavar="NAME=CSS",
        help="Name a target rectangle from the first element matching the CSS selector.",
    )
    capture.add_argument(
        "--auto-targets",
        action="store_true",
        help="Add a target for every visible control the page names (at most 300).",
    )
    capture.add_argument(
        "--chrome",
        metavar="PATH",
        help="Path to the Chrome executable (default: FRAMECRAFT_CHROME, then the usual places).",
    )
    capture.add_argument(
        "--style",
        metavar="NAME",
        help="Name a bundled style in the new recipe, as on create.",
    )
    _add_profile_argument(capture)

    record = sub.add_parser(
        "record",
        help="Record a scripted page session to a short animation.",
        epilog=(
            "Exit status:\n"
            "  0  the recording was written\n"
            "  2  usage or script error: a bad flag value, an unreadable or invalid\n"
            "      script, an output suffix other than .webp, .gif or .mp4, or an\n"
            "      existing output or report\n"
            "  4  environment failure: Chrome not found or failing, a selector that\n"
            "      never appears, the recording deadline, ffmpeg missing for .mp4, or a\n"
            "      --profile that is in use, open in another Chrome, or not the profile\n"
            "      Chrome opened\n"
            "\n"
            "record uses the network and runs a browser, like capture.\n"
            "See docs/record.md for the script fields, the timeline and the limits."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    record.add_argument(
        "script",
        type=Path,
        help="Path to a record script JSON (version 1, one URL and its steps).",
    )
    record.add_argument(
        "output",
        type=Path,
        help="Path to a new .webp, .gif or .mp4 output. The .report.json is alongside.",
    )
    record.add_argument(
        "--force",
        action="store_true",
        help="Replace an existing output and report instead of refusing to overwrite them.",
    )
    record.add_argument(
        "--chrome",
        metavar="PATH",
        help="Path to the Chrome executable (default: FRAMECRAFT_CHROME, then the usual places).",
    )
    _add_profile_argument(record)

    signin = sub.add_parser(
        "signin",
        help="Open a visible Chrome on a kept profile, to sign in once.",
        epilog=(
            "Exit status:\n"
            "  0  that Chrome was quit (Ctrl-C and SIGTERM finish it too)\n"
            "  2  usage error: a URL scheme other than http, https or file, or a\n"
            "      profile path that is not a framecraft profile\n"
            "  4  environment failure: Chrome not found, the profile being in use\n"
            "      by another framecraft command or open in another Chrome, Chrome\n"
            "      not opening the profile, a stop before signin saw that it had,\n"
            "      or Chrome exiting nonzero\n"
            "\n"
            "signin opens a visible Chrome and waits for you to quit it. The\n"
            "profile keeps the sessions of every site signed in there.\n"
            "See docs/capture.md for the profile contract."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    signin.add_argument(
        "profile",
        type=Path,
        help="Path to the kept Chrome profile directory; created when missing.",
    )
    signin.add_argument("url", help="http, https or file URL to open for the sign-in.")
    signin.add_argument(
        "--chrome",
        metavar="PATH",
        help="Path to the Chrome executable (default: FRAMECRAFT_CHROME, then the usual places).",
    )

    ocr = sub.add_parser(
        "ocr",
        help="Recognize text locally in a project or image, as named targets.",
        epilog=(
            "Exit status:\n"
            "  0  one JSON object printed\n"
            "  2  usage or input error: a bad flag value, an input that is neither a\n"
            "      project nor an admissible image, a recipe or source a validate run\n"
            "      would reject, an existing --output file, or an --output export that\n"
            "      found nothing or is too large for a recipe\n"
            "  4  environment failure: no helper available (not macOS, no xcrun, a\n"
            "      compile failure), the helper exiting nonzero, invalid JSON, or a\n"
            "      timeout\n"
            "\n"
            "Recognition runs on this machine through Apple's Vision framework and\n"
            "uses no network. See docs/ocr.md for the output shape and the limits."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ocr.add_argument(
        "input",
        type=Path,
        help="A project directory or a PNG or JPEG image file.",
    )
    ocr.add_argument(
        "--output",
        metavar="FILE",
        type=Path,
        help="Also write a create --targets JSON file (version 1 and targets) to FILE.",
    )
    ocr.add_argument(
        "--min-confidence",
        type=float,
        default=0.3,
        metavar="X",
        help="Drop lines with confidence below X, 0 through 1 (default 0.3).",
    )
    ocr.add_argument(
        "--timeout",
        type=int,
        default=120,
        metavar="S",
        help="Seconds for the helper run, 1 through 600 (default 120).",
    )

    edit = sub.add_parser(
        "edit",
        help="Serve a local preview editor for a project's positions.",
        epilog=(
            "Serves the real render on 127.0.0.1 with a token-gated page, lets a\n"
            "person drag the positioned things, and writes only those positions\n"
            "back into recipe.json. Runs until interrupted (Ctrl-C exits 0).\n"
            "See docs/editor.md for the API and the page's contract."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    edit.add_argument("project", type=Path, help="Path to an existing project directory.")
    edit.add_argument(
        "--port",
        type=int,
        default=0,
        metavar="N",
        help="Port to bind on 127.0.0.1, 0 through 65535 (default 0: a free port).",
    )
    edit.add_argument(
        "--no-open",
        action="store_true",
        help="Do not open the printed URL in the default browser.",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    failure_lines: list[str] = []
    exit_code = 0
    try:
        if args.command == "create":
            result = create_project(
                args.image, args.project, args.brief, style=args.style, targets_file=args.targets
            )
        elif args.command == "capture":
            # Imported here so the render path never imports the browser
            # client or the capture command.
            from .capture import (
                CaptureEnvironmentError,
                CaptureError,
                capture_project,
            )

            try:
                result = capture_project(
                    args.url,
                    args.project,
                    args.brief,
                    viewport=args.viewport,
                    scale=args.scale,
                    full_page=args.full_page,
                    expand=args.expand,
                    wait=args.wait,
                    timeout=args.timeout,
                    named_targets=args.target,
                    auto_targets=args.auto_targets,
                    chrome_path=args.chrome,
                    style=args.style,
                    profile=args.profile,
                )
            except (CaptureError, ProjectError) as exc:
                print(f"framecraft: {exc}", file=sys.stderr)
                return 2
            except CaptureEnvironmentError as exc:
                print(f"framecraft: {exc}", file=sys.stderr)
                return 4
        elif args.command == "record":
            # Imported here so the render path never imports the browser
            # client or the record command either.
            from .record import RecordEnvironmentError, RecordError, record_media

            try:
                result = record_media(
                    args.script,
                    args.output,
                    force=args.force,
                    chrome_path=args.chrome,
                    profile=args.profile,
                )
            except RecordError as exc:
                print(f"framecraft: {exc}", file=sys.stderr)
                return 2
            except RecordEnvironmentError as exc:
                print(f"framecraft: {exc}", file=sys.stderr)
                return 4
        elif args.command == "signin":
            # Imported here so the render path never imports the browser
            # modules, as with capture and record.
            from .browser import BrowserError, ProfileError
            from .signin import SigninError, signin_profile

            try:
                result = signin_profile(args.profile, args.url, chrome_path=args.chrome)
            except (SigninError, ProfileError) as exc:
                print(f"framecraft: {exc}", file=sys.stderr)
                return 2
            except BrowserError as exc:
                print(f"framecraft: {exc}", file=sys.stderr)
                return 4
        elif args.command == "ocr":
            # Imported here so the render path never imports the capture
            # command or the OCR helper discovery either.
            from .ocr import OcrEnvironmentError, OcrError, ocr_project

            try:
                result = ocr_project(
                    args.input,
                    output=args.output,
                    min_confidence=args.min_confidence,
                    timeout=args.timeout,
                )
            except OcrError as exc:
                print(f"framecraft: {exc}", file=sys.stderr)
                return 2
            except OcrEnvironmentError as exc:
                print(f"framecraft: {exc}", file=sys.stderr)
                return 4
        elif args.command == "edit":
            # The editor prints its own one JSON line and runs until it is
            # interrupted, so it returns before the shared result print.
            from .editor.server import EditorError, run_editor

            try:
                return run_editor(args.project, port=args.port, open_browser=not args.no_open)
            except EditorError as exc:
                print(f"framecraft: {exc}", file=sys.stderr)
                return 2
        elif args.command == "render":
            result = render_project(args.project, args.output, force=args.force).result
        elif args.command == "batch":
            outcome = render_batch(args.manifest, force=args.force)
            result = outcome.result
            failure_lines = [
                f"framecraft: {entry['project']}: {entry['error']}" for entry in outcome.failed
            ]
            exit_code = 3 if outcome.failed else 0
        elif args.command == "compose":
            result = compose_images(args.composition, args.output, force=args.force)
        elif args.command == "validate":
            result = validate_project(args.project, expanded=args.expanded)
        elif args.command == "measure":
            result = measure_project(args.project)
        elif args.command == "preview":
            result = preview_project(
                args.project,
                args.output,
                max_width=args.max_width,
                grid_step=args.grid,
                source=args.source,
                force=args.force,
                targets=args.targets,
            )
        elif args.command == "styles":
            result = styles_overview() if args.name is None else bundled_style_object(args.name)
        elif args.command == "colors":
            result = color_facts(args.project, args.count)
        else:  # argparse admits only the registered subcommands.
            result = palette_facts(args.project, args.arrow, args.color)
    except (
        ProjectError,
        RenderError,
        BatchError,
        ComposeError,
        PaletteError,
        ColorsError,
        InspectionError,
        PreviewError,
        StyleError,
    ) as exc:
        print(f"framecraft: {exc}", file=sys.stderr)
        return 2
    for line in failure_lines:
        print(line, file=sys.stderr)
    print(json.dumps(result, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
