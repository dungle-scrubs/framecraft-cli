"""Parameterized native SVG overlays for styled arrows.

The arrow's named packaged profile (see ``arrow_profile``) is swept along
a derived
quadratic shaft from the tail to the rigid head's actual base: a rounded-cap
tapered shaft subpath plus a rigid rounded head subpath that rides the exact
tip-minus-control tangent with its apex pinned at the tip. The shaft is
derived from the nominal tail-tip guide by pulling the guide control back by
half the head-axis vector and the endpoint by the full vector, so the shaft
ends exactly at the rigid base with its end tangent parallel to the head
axis, and a short joining overlap extends the sweep straight along that axis
just inside the head. Cutting a curved shaft off by straight arc length
instead would end it far outside the rigid base for admitted large heads and
strong bends, which is why the derivation is structural, not a clamped
special case. Optional white border and Gaussian glow layers paint beneath
the fill from the same path data; treatments are parameter combinations,
never new shapes.

Rasterization happens in fixed source-origin canonical cells (1024 native
pixels) with a conservative effect overscan, exactly as the settled spec and
the native backend probe require: each cell is rendered whole in its own frame
regardless of the current crop, so crop and padding revisions translate the
visible window without ever changing a cell's raster, and only cells that
intersect the visible window are rendered. Geometry stays structured native
Python floats (one immutable command per M/L/Q/Z operation) until each cell's
serialization, where the tile origin is subtracted from the floats before any
number is formatted, so the rasterizer receives coordinates local to the
cell's own frame and never a group translation. A long arrow's far-offscreen
commands can still carry large native coordinates in every tile; the fixed
cell frame is the guarantee, because the commands near the visible ink are
small local values and the cell's raster is identical at any admitted source
origin, however large. The SVG filter region is named in the same local
frame, so a very long arrow never allocates a full-span intermediate
bitmap.
"""

from __future__ import annotations

import bisect
import io
import math
from dataclasses import dataclass

import resvg_py
from PIL import Image, ImageChops

from .arrow_profile import ArrowProfile, profile_for
from .schema import (
    ARROW_CANONICAL_CELL,
    Arrow,
    ArrowStyle,
    Recipe,
    arrow_effect_overscan,
    arrow_window,
    padding_sides,
)

# Sweep resolution, mirroring the approved prototype profile math.
_SPINE_SAMPLES = 160
_SHAFT_SAMPLES = 26
_CAP_SEGMENTS = 9
# The shaft sweeps slightly past its own endpoint, straight along the head
# heading inside the rigid head, so the shared fill has no seam; there its
# half-width is additionally bounded by the rigid head's own outline so
# extreme admitted shaft widths cannot poke out as ears.
_HEAD_JOIN_OVERLAP = 6.0
_HEAD_JOIN_OVERLAP_SHARE = 0.2
_JOIN_MARGIN = 0.35
# Rounded-corner trim along each adjacent edge (prototype roundedPolyPath).
_CORNER_EDGE_SHARE = 2.2
_GLOW_STROKE_SIGMAS = 2.8
_GLOW_OPACITY = "0.9"


def _f2(value: float) -> str:
    """Format one float with exactly two fractional digits."""
    return f"{value:.2f}"


@dataclass(frozen=True, slots=True)
class MoveTo:
    """Path command M: move the pen to (x, y)."""

    x: float
    y: float


@dataclass(frozen=True, slots=True)
class LineTo:
    """Path command L: line the pen to (x, y)."""

    x: float
    y: float


@dataclass(frozen=True, slots=True)
class QuadTo:
    """Path command Q: quadratic curve to (x, y) with control (cx, cy)."""

    cx: float
    cy: float
    x: float
    y: float


@dataclass(frozen=True, slots=True)
class ClosePath:
    """Path command Z: close the current subpath."""


PathCommand = MoveTo | LineTo | QuadTo | ClosePath


def svg_path_d(commands: tuple[PathCommand, ...], origin: tuple[float, float] = (0.0, 0.0)) -> str:
    """Serialize commands into an SVG path ``d`` string, translated by ``-origin``.

    The origin is subtracted from the native Python floats before any number
    is formatted, so the text handed to the rasterizer carries coordinates
    local to the tile's own frame with full double-precision differences
    intact (commands whose ink lies far offscreen can still carry large
    native values; locality near the tile is what the fixed cell frame
    guarantees). This is the one serialization of arrow path data; geometry
    never caches a global ``d`` string beside the structured commands.
    """
    ox, oy = origin
    parts: list[str] = []
    for command in commands:
        match command:
            case MoveTo(x=x, y=y):
                parts.append(f"M {_f2(x - ox)} {_f2(y - oy)}")
            case LineTo(x=x, y=y):
                parts.append(f"L {_f2(x - ox)} {_f2(y - oy)}")
            case QuadTo(cx=cx, cy=cy, x=x, y=y):
                parts.append(f"Q {_f2(cx - ox)} {_f2(cy - oy)} {_f2(x - ox)} {_f2(y - oy)}")
            case ClosePath():
                parts.append("Z")
            case _:
                raise TypeError(f"unsupported path command: {command!r}")
    return " ".join(parts)


@dataclass(frozen=True)
class _ShaftGuide:
    """Renderer-owned guide of one styled arrow: derived shaft plus head axis.

    Built from the nominal tail-tip guide by the structural derivation the
    spec settles: the rigid head rides the exact tip-minus-control tangent
    with its base at ``tip - head_length * heading``, and the actual shaft
    quadratic is the nominal guide with the control pulled back half the
    head-axis vector and the endpoint pulled back the full vector, so the
    shaft ends exactly at the rigid base with its end tangent parallel to
    the head axis. ``at`` interpolates that derived shaft by arc length over
    the renderer's 160-segment sampling and continues straight along the
    heading beyond it; both the painted sweep and the palette facts consume
    this one construction so they cannot drift.
    """

    spine: tuple[tuple[float, float], ...]
    cumulative: tuple[float, ...]
    heading: tuple[float, float]
    head_length: float
    head_half: float
    base: tuple[float, float]

    @property
    def length(self) -> float:
        return self.cumulative[-1]

    def at(self, s: float) -> tuple[float, float, float, float]:
        """Point and unit tangent at arc length s along the derived shaft.

        s within [0, length] interpolates the derived quadratic by arc
        length; s beyond length continues straight along the exact head
        heading: the short joining overlap inside the rigid head.
        """
        length = self.length
        if s > length:
            extra = s - length
            return (
                self.base[0] + self.heading[0] * extra,
                self.base[1] + self.heading[1] * extra,
                self.heading[0],
                self.heading[1],
            )
        s = max(s, 0.0)
        i = min(max(bisect.bisect_left(self.cumulative, s), 1), _SPINE_SAMPLES)
        segment = (self.cumulative[i] - self.cumulative[i - 1]) or 1.0
        t = (s - self.cumulative[i - 1]) / segment
        mx = self.spine[i][0] - self.spine[i - 1][0]
        my = self.spine[i][1] - self.spine[i - 1][1]
        norm = math.hypot(mx, my) or 1.0
        return (
            self.spine[i - 1][0] + mx * t,
            self.spine[i - 1][1] + my * t,
            mx / norm,
            my / norm,
        )


def _shaft_guide(arrow: Arrow, style: ArrowStyle, profile: ArrowProfile) -> _ShaftGuide:
    """Derive the guide exactly as the painted sweep does, arithmetic verbatim."""
    tail = (float(arrow.tail.x), float(arrow.tail.y))
    tip = (float(arrow.tip.x), float(arrow.tip.y))
    dx = tip[0] - tail[0]
    dy = tip[1] - tail[1]
    distance = math.hypot(dx, dy)
    # Nominal full tail-tip guide control: the endpoint midpoint displaced
    # by bend along the left-of-travel normal in screen coordinates,
    # (dy, -dx) / distance.
    ctrl = (
        (tail[0] + tip[0]) / 2 + dy / distance * style.bend,
        (tail[1] + tip[1]) / 2 - dx / distance * style.bend,
    )

    # Exact head heading, computed before any shaft sampling: the
    # tip-minus-control tangent of the nominal guide. The rigid head, its
    # base, and the derived shaft all hang off this one direction.
    hx, hy = tip[0] - ctrl[0], tip[1] - ctrl[1]
    head_norm = math.hypot(hx, hy) or 1.0
    hx, hy = hx / head_norm, hy / head_norm
    head_length = style.head_size * profile.head_length_ratio
    head_half = style.head_size * profile.head_half_ratio

    # Head-axis vector V = head_length * heading. The rigid head's actual
    # base is tip - V. The shaft's quadratic is derived from the nominal
    # guide by pulling the control back V/2 and the endpoint back the full V,
    # so its endpoint IS the rigid base and its end derivative
    # 2 * (tip - control) - V is positive parallel to the heading for every
    # admitted head (head_size <= 72% of the endpoint distance keeps
    # |tip - control| >= distance/2 > head_length/2). Subtracting straight
    # head length from the curved arc length cannot reach the rigid base,
    # which is why the shaft is derived, never truncated.
    shaft_ctrl = (ctrl[0] - hx * head_length / 2.0, ctrl[1] - hy * head_length / 2.0)
    base = (tip[0] - hx * head_length, tip[1] - hy * head_length)

    spine = _quadratic_samples(tail, shaft_ctrl, base, _SPINE_SAMPLES)
    cumulative = [0.0]
    for i in range(1, _SPINE_SAMPLES + 1):
        cumulative.append(
            cumulative[i - 1]
            + math.hypot(spine[i][0] - spine[i - 1][0], spine[i][1] - spine[i - 1][1])
        )
    return _ShaftGuide(
        spine=tuple(spine),
        cumulative=tuple(cumulative),
        heading=(hx, hy),
        head_length=head_length,
        head_half=head_half,
        base=base,
    )


@dataclass(frozen=True)
class CenterlineSample:
    """One arc-length position and unit tangent on an arrow's centerline."""

    x: float
    y: float
    tx: float
    ty: float


def arrow_centerline_samples(arrow: Arrow, steps: int) -> tuple[CenterlineSample, ...]:
    """Sample the arrow's actual painted guide at uniform arc length.

    A legacy arrow's guide is the straight tail-tip segment. A styled arrow's
    guide is the renderer's actual derived shaft centerline ending at the
    rigid head's base, followed by the straight head axis to the tip: at each
    i/steps of that total length the sample carries the point and its unit
    tangent, reusing ``_ShaftGuide.at`` so analysis facts follow painted
    geometry rather than a second curve convention.
    """
    if steps < 1:
        raise ValueError("steps must be a positive integer")
    tail = (float(arrow.tail.x), float(arrow.tail.y))
    tip = (float(arrow.tip.x), float(arrow.tip.y))
    if arrow.style is None:
        dx = tip[0] - tail[0]
        dy = tip[1] - tail[1]
        distance = math.hypot(dx, dy)
        ux, uy = dx / distance, dy / distance
        return tuple(
            CenterlineSample(tail[0] + dx * (i / steps), tail[1] + dy * (i / steps), ux, uy)
            for i in range(steps + 1)
        )
    guide = _shaft_guide(arrow, arrow.style, profile_for(arrow.style.template))
    total = guide.length + guide.head_length
    samples: list[CenterlineSample] = []
    for i in range(steps + 1):
        s = total * (i / steps)
        if s <= guide.length:
            x, y, tx, ty = guide.at(s)
        else:
            extra = s - guide.length
            x = guide.base[0] + guide.heading[0] * extra
            y = guide.base[1] + guide.heading[1] * extra
            tx, ty = guide.heading
        samples.append(CenterlineSample(x, y, tx, ty))
    return tuple(samples)


@dataclass(frozen=True)
class StyledArrowGeometry:
    """Structured path commands and fill ink extent of one styled arrow.

    Commands hold source-coordinate floats; the ink extent bounds the cells
    that must rasterize. Tile-local text is derived only at serialization time
    (``svg_path_d``), never cached here.
    """

    path: tuple[PathCommand, ...]
    x0: float
    y0: float
    x1: float
    y1: float
    head_length: float
    head_half: float
    tail_half: float


def _quadratic_samples(
    tail: tuple[float, float], ctrl: tuple[float, float], tip: tuple[float, float], count: int
) -> list[tuple[float, float]]:
    points = []
    for i in range(count + 1):
        t = i / count
        o = t * (1.0 - t)
        points.append(
            (
                (1 - t) * (1 - t) * tail[0] + 2 * o * ctrl[0] + t * t * tip[0],
                (1 - t) * (1 - t) * tail[1] + 2 * o * ctrl[1] + t * t * tip[1],
            )
        )
    return points


def _rounded_polygon_path(vertices: list[tuple[float, float]], radius: float) -> list[PathCommand]:
    """Closed polygon path with each corner replaced by a quadratic arc."""
    count = len(vertices)
    commands: list[PathCommand] = []
    for i in range(count):
        px, py = vertices[i]
        qx, qy = vertices[(i + count - 1) % count]
        rx, ry = vertices[(i + 1) % count]
        prev_len = math.hypot(px - qx, py - qy) or 1.0
        next_len = math.hypot(rx - px, ry - py) or 1.0
        trim = min(radius, prev_len / _CORNER_EDGE_SHARE, next_len / _CORNER_EDGE_SHARE)
        ax, ay = px + (qx - px) * (trim / prev_len), py + (qy - py) * (trim / prev_len)
        bx, by = px + (rx - px) * (trim / next_len), py + (ry - py) * (trim / next_len)
        commands.append(MoveTo(ax, ay) if i == 0 else LineTo(ax, ay))
        commands.append(QuadTo(px, py, bx, by))
    commands.append(ClosePath())
    return commands


def build_styled_arrow_geometry(
    arrow: Arrow, style: ArrowStyle, profile: ArrowProfile
) -> StyledArrowGeometry:
    """Sweep the named template's profile along the derived shaft, tip pinned."""
    tip = (float(arrow.tip.x), float(arrow.tip.y))
    guide = _shaft_guide(arrow, style, profile)
    hx, hy = guide.heading
    hnx, hny = -hy, hx
    head_length = guide.head_length
    head_half = guide.head_half
    base = guide.base

    length = guide.length
    at = guide.at
    overlap = min(_HEAD_JOIN_OVERLAP, head_length * _HEAD_JOIN_OVERLAP_SHARE)

    def half_at(u: float) -> float:
        return (style.shaft_width / 2.0) * (
            profile.tail_width_ratio + (1.0 - profile.tail_width_ratio) * u**profile.taper_exponent
        )

    left: list[tuple[float, float]] = []
    right: list[tuple[float, float]] = []
    for i in range(_SHAFT_SAMPLES + 1):
        u = i / _SHAFT_SAMPLES
        s = u * (length + overlap)
        qx, qy, _tx, _ty = at(s)
        half_width = half_at(u)
        if s > length:
            # Keep the joining sweep inside the rigid head: bound the local
            # half-width by the head outline's own allowance at this depth.
            depth = (tip[0] - qx) * hx + (tip[1] - qy) * hy
            offset = abs((qx - tip[0]) * hnx + (qy - tip[1]) * hny)
            allowance = head_half * (depth / head_length) - offset - _JOIN_MARGIN
            half_width = min(half_width, max(0.0, allowance))
        left.append((qx - _ty * half_width, qy + _tx * half_width))
        right.append((qx + _ty * half_width, qy - _tx * half_width))

    tail_half = half_at(0.0)
    q0x, q0y, t0x, t0y = at(0.0)
    n0x, n0y = -t0y, t0x
    # Rounded tail cap: a semicircle behind the first spine sample, from the
    # right edge point around the back to the left edge point.
    a_start = math.atan2(-n0y, -n0x)
    a_end = math.atan2(n0y, n0x)
    a_behind = math.atan2(-t0y, -t0x)

    def normalized(angle: float) -> float:
        return math.atan2(math.sin(angle), math.cos(angle))

    sweep = normalized(a_end - a_start)
    behind = normalized(a_behind - a_start)
    same_sign = math.copysign(1.0, behind) == math.copysign(1.0, sweep)
    if not (same_sign and abs(behind) <= abs(sweep) + 1e-9):
        sweep = -sweep
    cap: list[tuple[float, float]] = []
    for k in range(1, _CAP_SEGMENTS):
        angle = a_start + sweep * (k / _CAP_SEGMENTS)
        cap.append(
            (
                guide.spine[0][0] + math.cos(angle) * tail_half,
                guide.spine[0][1] + math.sin(angle) * tail_half,
            )
        )

    path: list[PathCommand] = [MoveTo(*left[0])]
    for x, y in left[1:]:
        path.append(LineTo(x, y))
    for x, y in reversed(right):
        path.append(LineTo(x, y))
    for x, y in cap:
        path.append(LineTo(x, y))
    path.append(ClosePath())

    # Rigid head on the exact heading, apex pinned at the tip anchor.
    corner_a = (base[0] + hnx * head_half, base[1] + hny * head_half)
    corner_b = (base[0] - hnx * head_half, base[1] - hny * head_half)
    corner_radius = min(style.rounding, head_half * 0.55, head_length * 0.4)
    path.extend(_rounded_polygon_path([corner_a, tip, corner_b], corner_radius))

    xs = [p[0] for p in left + right + cap] + [corner_a[0], corner_b[0], tip[0]]
    ys = [p[1] for p in left + right + cap] + [corner_a[1], corner_b[1], tip[1]]
    return StyledArrowGeometry(
        path=tuple(path),
        x0=min(xs),
        y0=min(ys),
        x1=max(xs),
        y1=max(ys),
        head_length=head_length,
        head_half=head_half,
        tail_half=tail_half,
    )


def _styled_tile_svg(
    geometry: StyledArrowGeometry, style: ArrowStyle, origin: tuple[int, int], side: int
) -> str:
    """One self-contained transparent SVG for a single canonical cell's frame.

    The path is serialized with the tile origin already subtracted from the
    float commands (``svg_path_d``), so the coordinates near this cell's ink
    are local and small and no group translation ever reaches the
    rasterizer, whose single-precision path space cannot carry sub-pixel
    position at large source origins (far-offscreen commands of a long arrow
    can still carry large native values; the fixed local cell frame is the
    guarantee).
    """
    d = svg_path_d(geometry.path, (float(origin[0]), float(origin[1])))
    defs = ""
    glow = ""
    if style.glow_sigma > 0.0:
        # The filter region resolves in the referencing path's own user space,
        # which is the tile's local frame now that no transform is involved.
        # userSpaceOnUse over the whole tile keeps the intermediate bitmap
        # bounded to the overscanned cell even when the arrow's own bounding
        # box is enormous.
        defs = (
            f'<defs><filter id="glow" filterUnits="userSpaceOnUse" '
            f'x="0" y="0" width="{side}" height="{side}" '
            f'color-interpolation-filters="sRGB">'
            f'<feGaussianBlur stdDeviation="{_f2(style.glow_sigma)}"/></filter></defs>'
        )
        glow = (
            f'<path d="{d}" fill="#FFFFFF" stroke="#FFFFFF" '
            f'stroke-width="{_f2(style.glow_sigma * _GLOW_STROKE_SIGMAS)}" '
            f'stroke-linejoin="round" filter="url(#glow)" opacity="{_GLOW_OPACITY}"/>'
        )
    border = ""
    if style.border_width > 0.0:
        border = (
            f'<path d="{d}" fill="#FFFFFF" stroke="#FFFFFF" '
            f'stroke-width="{_f2(style.border_width * 2.0)}" stroke-linejoin="round"/>'
        )
    fill = f'<path d="{d}" fill="{style.color}"/>'
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{side}" height="{side}" '
        f'viewBox="0 0 {side} {side}">{defs}{glow}{border}{fill}</svg>'
    )


def paint_styled_arrow(
    canvas: Image.Image, recipe: Recipe, arrow: Arrow, clip: Image.Image | None = None
) -> None:
    """Paint one styled arrow above the screenshot and spotlight, clipped to the pane.

    Called in recipe order from the render loop. All ink, including border and
    glow, is rasterized in fixed canonical cells of the arrow's own
    source-coordinate grid; each cell's SVG serializes the path with the cell
    origin already subtracted (local coordinates, no group transform), so the
    current crop selects and clips cells but never changes any cell's raster,
    and aligned source pixels are stable across crop and padding revisions
    at any admitted source position. Cells outside the visible window are
    never rendered, so a hidden styled arrow paints nothing while remaining
    valid recipe data. A rounded pane clips the ink to the pane's rounded
    shape by intersecting each pasted piece's alpha with the clip mask.
    """
    style = arrow.style
    if style is None:  # the render loop dispatches legacy arrows elsewhere
        return
    overscan = arrow_effect_overscan(style.border_width, style.glow_sigma, "arrows")
    geometry = build_styled_arrow_geometry(arrow, style, profile_for(style.template))
    reach = overscan + 2.0
    side = ARROW_CANONICAL_CELL + 2 * overscan
    window = arrow_window(recipe.crop, recipe.padding, arrow.layer)
    visible = (
        max(geometry.x0 - reach, float(window[0])),
        max(geometry.y0 - reach, float(window[1])),
        min(geometry.x1 + reach, float(window[2])),
        min(geometry.y1 + reach, float(window[3])),
    )
    if visible[2] <= visible[0] or visible[3] <= visible[1]:
        return
    cell = ARROW_CANONICAL_CELL
    first_x = int(visible[0]) // cell * cell
    first_y = int(visible[1]) // cell * cell
    for cell_y in range(first_y, int(visible[3]), cell):
        for cell_x in range(first_x, int(visible[2]), cell):
            origin = (cell_x - overscan, cell_y - overscan)
            svg = _styled_tile_svg(geometry, style, origin, side)
            png = resvg_py.svg_to_bytes(svg_string=svg, skip_system_fonts=True)
            with Image.open(io.BytesIO(png)) as raw:
                tile = raw.convert("RGBA")
            if tile.size != (side, side):
                from .render import RenderError

                raise RenderError(
                    f"styled arrow rasterizer returned {tile.size}, expected {(side, side)}"
                )
            part = (
                max(cell_x, window[0]),
                max(cell_y, window[1]),
                min(cell_x + cell, window[2]),
                min(cell_y + cell, window[3]),
            )
            if part[2] <= part[0] or part[3] <= part[1]:
                continue
            piece = tile.crop(
                (part[0] - origin[0], part[1] - origin[1], part[2] - origin[0], part[3] - origin[1])
            )
            if clip is not None:
                with clip.crop(
                    (
                        part[0] - recipe.crop.x,
                        part[1] - recipe.crop.y,
                        part[2] - recipe.crop.x,
                        part[3] - recipe.crop.y,
                    )
                ) as clip_part:
                    piece.putalpha(ImageChops.multiply(piece.getchannel("A"), clip_part))
            pad = padding_sides(recipe.padding)
            canvas.alpha_composite(
                piece,
                (part[0] - recipe.crop.x + pad.left, part[1] - recipe.crop.y + pad.top),
            )
