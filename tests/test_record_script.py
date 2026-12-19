"""Unit tests for the record script parser and its timeline, browser-free.

Every rejection must name the failing path in its message, the timeline of a
mixed script must equal hand-computed start and end times, the 120 second
ceiling and the caption width rejection are parse-time rules, and the frame
clock is derived, not sampled. These tests import the pure module directly;
the Chrome session is exercised in test_record_cli.py.
"""

from __future__ import annotations

import json
import unittest

from framecraft.record.script import (
    CHAR_MS,
    KEY_CODES,
    RING_MS,
    SCROLL_MS,
    TAIL_MS,
    TRAVEL_MS,
    RecordError,
    ease_in_out,
    parse_script,
)

LABEL = "script.json"


def _script_bytes(script: dict) -> bytes:
    return json.dumps(script).encode("utf-8")


def _base(**overrides: object) -> bytes:
    script: dict = {"version": 1, "url": "file:///page.html", "steps": [{"wait": 100}]}
    script.update(overrides)
    return _script_bytes(script)


class TestParseRejections(unittest.TestCase):
    """Every rejection names the failing field path."""

    def reject(self, data: bytes, fragment: str) -> None:
        with self.assertRaises(RecordError) as caught:
            parse_script(data, LABEL)
        self.assertIn(fragment, str(caught.exception))

    def test_decode_failures(self) -> None:
        self.reject(b"{", f"{LABEL} is not valid JSON")
        self.reject(b"[1, 2]", f"{LABEL} must be a JSON object")
        self.reject(b'{"version": 1, "version": 1}', "duplicate key")
        self.reject(
            b'{"version": 1, "url": "file:///p", "steps": [], "pad": "' + b" " * 70000 + b'"}',
            "exceeds",
        )

    def test_top_level_rules(self) -> None:
        self.reject(_base(version=2), f"{LABEL}.version must be 1")
        self.reject(_base(version=True), f"{LABEL}.version must be 1")
        self.reject(
            _base(url="ftp://example.com/x"), "must start with http://, https:// or file://"
        )
        self.reject(_base(extra=1), f"{LABEL} has unknown fields: ['extra']")
        self.reject(_script_bytes({"version": 1, "steps": []}), "missing required fields: ['url']")
        self.reject(_base(steps=[]), f"{LABEL}.steps must be an array of 1 through 100 steps")
        self.reject(
            _base(steps=[{"wait": 1}] * 101),
            f"{LABEL}.steps must be an array of 1 through 100 steps",
        )

    def test_optional_field_rules(self) -> None:
        self.reject(_base(viewport=[100, 800]), f"{LABEL}.viewport[0] must be an integer from 200")
        self.reject(_base(viewport=[800]), f"{LABEL}.viewport must be [WIDTH, HEIGHT]")
        self.reject(_base(viewport="800x600"), f"{LABEL}.viewport must be [WIDTH, HEIGHT]")
        self.reject(_base(scale=3), f"{LABEL}.scale must be an integer from 1 through 2")
        self.reject(_base(fps=1), f"{LABEL}.fps must be an integer from 2 through 30")
        self.reject(_base(fps=True), f"{LABEL}.fps must be an integer from 2 through 30")

    def test_pointer_rules(self) -> None:
        self.reject(_base(pointer={"color": "#E4572E"}), "must have exactly color and diameter")
        self.reject(
            _base(pointer={"color": "#E4572E", "diameter": 7}),
            f"{LABEL}.pointer.diameter must be an integer from 8 through 120",
        )
        self.reject(
            _base(pointer={"color": "orange", "diameter": 28}),
            f"{LABEL}.pointer.color must be a six-digit #RRGGBB string",
        )

    def test_captions_rules(self) -> None:
        self.reject(_base(captions={"font": "comic"}), f"{LABEL}.captions.font must be one of")
        self.reject(
            _base(captions={"size": 9}),
            f"{LABEL}.captions.size must be an integer from 10 through 120",
        )
        self.reject(_base(captions={"big": True}), f"{LABEL}.captions has unknown fields: ['big']")
        self.reject(
            _base(captions={"color": "#FFF"}),
            f"{LABEL}.captions.color must be a six-digit #RRGGBB string",
        )

    def test_export_rules(self) -> None:
        self.reject(_base(export={"scale": 0.5}), "export.scale is not accepted by record")
        self.reject(
            _base(export={"quality": 0}), "export.quality must be an integer from 1 through 100"
        )
        self.reject(
            _base(export={"max_width": 10}), "export.max_width must be an integer from 16 through"
        )

    def test_step_rules(self) -> None:
        self.reject(
            _base(steps=[{"wait": 1, "click": "#a"}]),
            f"{LABEL}.steps[0] must be an object with exactly one key",
        )
        self.reject(_base(steps=[{}]), f"{LABEL}.steps[0] must be an object with exactly one key")
        self.reject(_base(steps=[{"jump": 1}]), f"{LABEL}.steps[0] has an unknown step kind: jump")
        self.reject(_base(steps=[{"wait": -1}]), f"{LABEL}.steps[0].wait must be an integer from 0")
        self.reject(_base(steps=[{"wait": 30001}]), f"{LABEL}.steps[0].wait must be an integer")
        self.reject(_base(steps=[{"wait": True}]), f"{LABEL}.steps[0].wait must be an integer")
        self.reject(
            _base(steps=[{"click": ""}]), f"{LABEL}.steps[0].click must be a nonempty string"
        )
        self.reject(
            _base(steps=[{"hover": 3}]), f"{LABEL}.steps[0].hover must be a nonempty string"
        )
        self.reject(
            _base(steps=[{"type": {"selector": "#a"}}]),
            f"{LABEL}.steps[0].type must have exactly selector and text",
        )
        self.reject(
            _base(steps=[{"type": {"selector": "#a", "text": ""}}]),
            f"{LABEL}.steps[0].type.text must be a string of 1 through 500 characters",
        )
        self.reject(
            _base(steps=[{"type": {"selector": "#a", "text": "x" * 501}}]),
            f"{LABEL}.steps[0].type.text must be a string of 1 through 500 characters",
        )
        self.reject(_base(steps=[{"press": "ctrl-a"}]), f"{LABEL}.steps[0].press must be one of")
        self.reject(
            _base(steps=[{"scroll": {"y": 20001}}]),
            f"{LABEL}.steps[0].scroll.y must be an integer from -20000 through 20000",
        )
        self.reject(
            _base(steps=[{"scroll": {"y": 0, "x": 0}}]),
            f"{LABEL}.steps[0].scroll must have exactly y",
        )
        self.reject(
            _base(steps=[{"caption": "x" * 121}]),
            f"{LABEL}.steps[0].caption must be a string of at most 120 characters",
        )

    def test_scripted_duration_ceiling(self) -> None:
        # 120500 ms of steps: over the ceiling by one small wait, with a
        # zero-duration press summed in too.
        waits = [*[{"wait": 30000}] * 4, {"press": "Enter"}, {"wait": 500}]
        self.reject(_base(steps=waits), "exceeds the 120000 ms limit")
        # Exactly 120 seconds of waits parses; the tail is on top of it.
        parsed = parse_script(_base(steps=[{"wait": 30000}] * 4), LABEL)
        self.assertEqual(parsed.script_ms, 120000)
        self.assertEqual(parsed.total_ms, 120000 + TAIL_MS)


class TestTimeline(unittest.TestCase):
    """Step durations, starts and ends are hand-computed for a mixed script."""

    SCRIPT = {
        "version": 1,
        "url": "https://example.com/settings",
        "viewport": [1200, 800],
        "scale": 1,
        "fps": 12,
        "pointer": {"color": "#E4572E", "diameter": 28},
        "steps": [
            {"caption": "Open the embed settings"},
            {"wait": 800},
            {"click": "#app-embeds"},
            {"type": {"selector": "#search", "text": "Reviewsion"}},
            {"press": "Enter"},
            {"scroll": {"y": 400}},
            {"hover": ".result:first-child"},
            {"wait": 1200},
        ],
    }

    def test_hand_computed_starts_and_ends(self) -> None:
        parsed = parse_script(_script_bytes(self.SCRIPT), LABEL)
        expected = [
            (0, 0),  # caption: no duration
            (0, 800),  # wait
            (800, 1600),  # click: 400 travel + 400 ring
            (1600, 3000),  # type: 800 click + 60 ms per character (10)
            (3000, 3000),  # press: no duration
            (3000, 3500),  # scroll: 500 ms
            (3500, 3900),  # hover: travel only
            (3900, 5100),  # wait
        ]
        self.assertEqual([(t.start_ms, t.end_ms) for t in parsed.timings], expected)
        self.assertEqual(parsed.script_ms, 5100)
        self.assertEqual(parsed.total_ms, 5600)

    def test_frame_clock(self) -> None:
        parsed = parse_script(_script_bytes(self.SCRIPT), LABEL)
        times = parsed.frame_times_ms()
        # floor(5600 * 12 / 1000) + 1 = 68 frames, last at or below 5600.
        self.assertEqual(len(times), 68)
        self.assertEqual(times[0], 0.0)
        self.assertLessEqual(times[-1], 5600.0)
        self.assertGreater(times[-1], 5600.0 - parsed.frame_period_ms())
        self.assertEqual(parsed.frame_period_ms(), 1000.0 / 12)
        # An aligned total lands its last frame exactly on the end.
        aligned = parse_script(_base(fps=10, steps=[{"click": "#a"}]), LABEL)
        self.assertEqual(aligned.total_ms, 1300)
        self.assertEqual(len(aligned.frame_times_ms()), 14)
        self.assertEqual(aligned.frame_times_ms()[-1], 1300.0)

    def test_deadline_is_scripted_duration_plus_sixty_seconds(self) -> None:
        parsed = parse_script(_script_bytes(self.SCRIPT), LABEL)
        self.assertEqual(parsed.deadline_seconds(), 66)
        quick = parse_script(_base(fps=10, steps=[{"press": "Enter"}]), LABEL)
        self.assertEqual(quick.deadline_seconds(), 60)

    def test_fixed_durations(self) -> None:
        self.assertEqual(
            (TRAVEL_MS, RING_MS, CHAR_MS, SCROLL_MS, TAIL_MS), (400, 400, 60, 500, 500)
        )

    def test_ease_in_out_curve(self) -> None:
        self.assertEqual(ease_in_out(0.0), 0.0)
        self.assertEqual(ease_in_out(1.0), 1.0)
        self.assertEqual(ease_in_out(0.5), 0.5)
        self.assertEqual(ease_in_out(0.25), 0.15625)
        self.assertEqual(ease_in_out(-1.0), 0.0)
        self.assertEqual(ease_in_out(2.0), 1.0)

    def test_press_key_set(self) -> None:
        self.assertEqual(
            sorted(KEY_CODES),
            sorted(
                [
                    "Enter",
                    "Tab",
                    "Escape",
                    "Backspace",
                    "ArrowUp",
                    "ArrowDown",
                    "ArrowLeft",
                    "ArrowRight",
                    "Space",
                ]
            ),
        )
        self.assertEqual(KEY_CODES["Enter"], ("Enter", 13))
        self.assertEqual(KEY_CODES["Space"], ("Space", 32))


class TestCaptionWidth(unittest.TestCase):
    """A caption wider than 90 percent of the frame rejects at parse time."""

    def test_wide_caption_rejects(self) -> None:
        script = {
            "version": 1,
            "url": "file:///page.html",
            "viewport": [400, 300],
            "captions": {"font": "sans", "size": 80},
            "steps": [{"caption": "WWWWWWWWWW"}],
        }
        with self.assertRaises(RecordError) as caught:
            parse_script(_script_bytes(script), LABEL)
        self.assertIn(f"{LABEL}.steps[0].caption is wider than 90%", str(caught.exception))

    def test_the_same_caption_fits_a_wider_frame_at_scale(self) -> None:
        from framecraft.fonts import load_font

        text = "WWWWWWWWWW"
        width = load_font("sans", 80 * 2, 400).getlength(text)
        script = {
            "version": 1,
            "url": "file:///page.html",
            "viewport": [400, 300],
            "scale": 2,
            "captions": {"font": "sans", "size": 80},
            "steps": [{"caption": text}],
        }
        # The measurement scales with the frame; make the frame wide enough
        # that this text fits, proving the check measures at size times scale.
        script["viewport"] = [int(width / (2 * 0.9)) + 10, 300]
        parsed = parse_script(_script_bytes(script), LABEL)
        self.assertEqual(parsed.captions.size, 80)

    def test_empty_caption_never_measures(self) -> None:
        script = {
            "version": 1,
            "url": "file:///page.html",
            "viewport": [200, 200],
            "captions": {"font": "mono", "size": 120},
            "steps": [{"caption": ""}],
        }
        parsed = parse_script(_script_bytes(script), LABEL)
        self.assertEqual(parsed.steps[0].as_given(), {"caption": ""})


class TestDefaultsAndAcceptance(unittest.TestCase):
    def test_defaults(self) -> None:
        parsed = parse_script(_base(), LABEL)
        self.assertEqual(parsed.viewport, (1200, 800))
        self.assertEqual(parsed.scale, 1)
        self.assertEqual(parsed.fps, 12)
        self.assertIsNone(parsed.pointer)
        self.assertEqual(
            (
                parsed.captions.font,
                parsed.captions.size,
                parsed.captions.color,
                parsed.captions.plate,
            ),
            ("sans", 26, "#FFFFFF", "#1E1A16"),
        )
        self.assertIsNone(parsed.export)

    def test_partial_captions_keep_field_defaults(self) -> None:
        parsed = parse_script(_base(captions={"size": 40, "plate": "#101010"}), LABEL)
        self.assertEqual(parsed.captions.font, "sans")
        self.assertEqual(parsed.captions.size, 40)
        self.assertEqual(parsed.captions.color, "#FFFFFF")
        self.assertEqual(parsed.captions.plate, "#101010")

    def test_every_url_scheme_in_the_contract_parses(self) -> None:
        for url in ("http://example.com/a", "https://example.com/b", "file:///tmp/c.html"):
            parsed = parse_script(_base(url=url), LABEL)
            self.assertEqual(parsed.url, url)

    def test_export_quality_and_max_width_together(self) -> None:
        parsed = parse_script(_base(export={"max_width": 800, "quality": 75}), LABEL)
        assert parsed.export is not None
        self.assertEqual(parsed.export.max_width, 800)
        self.assertEqual(parsed.export.quality, 75)


if __name__ == "__main__":
    unittest.main()
