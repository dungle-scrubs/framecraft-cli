"""Linked straight-arrow placement: aim a measured note group at a target.

A linked arrow is a deterministic note-to-target relationship. The recipe
names a note group (text notes and badges by index), a source target
rectangle, a required clear gap and an explicit style; the renderer
measures the group, aims the straight line from the group's centre to the
target's centre, trims both ends so the painted ink keeps the requested
gap, and verifies the result against every protected region.

Everything is resolved on every render and every palette call, from the
recipe and the bundled fonts alone. No endpoint is ever written back to
the recipe, so moving a note and rendering again re-aims the arrow while
the target, the style and the binding stay fixed.

The measurements are painted facts, not estimates. A note group's bounds
come from the alpha of the real text and badge painters, so trailing
whitespace, badge antialias, plates, underlines and glows count exactly
as they are drawn, and the group is measured whole: a note the canvas
clips is rejected, never measured as the fragment that survives. The
arrow's clearance comes from the alpha of the real styled-arrow
rasterizer, so the reported clearances are the distances the painted
pixels have. A conservative analytic envelope only seeds the search for
candidate endpoints; it never certifies a placement, a clearance or a
collision.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from PIL import Image, ImageChops, ImageDraw

from .arrow_profile import profile_for
from .arrow_svg import paint_styled_arrow
from .badges import badge_extent, paint_badges
from .schema import (
    MAX_PIXELS,
    Arrow,
    ArrowStyle,
    Badge,
    CropBox,
    LinkedArrow,
    PaddingSides,
    Point,
    Recipe,
    TextNote,
    output_size,
    padding_sides,
)
from .texts import note_extent, paint_texts

# Rectangles are half-open (x0, y0, x1, y1) in source-anchored pixels.
Box = tuple[float, float, float, float]
Point2 = tuple[float, float]

# The head may take at most this share of the tail-tip distance, the same
# ceiling the recipe boundary applies to an authored arrow.
HEAD_MAX_DISTANCE_SHARE = 0.72
# Integer endpoints may miss a center by at most this many perpendicular
# pixels, the tolerance the settled contract allows.
MAX_PERPENDICULAR_MISS = 2.0
# The visible glow reaches this many sigma beyond the fill edge: the glow
# stroke is 1.4 sigma wide on each side and its blur spreads 3 sigma.
GLOW_REACH_SIGMAS = 4.4
# How far the integer endpoints may search around the intended line.
ENDPOINT_SEARCH_RADIUS = 2
# Bisection steps for the endpoint searches and the clearance boundaries.
_BISECTION_STEPS = 80
# The analytic envelope only seeds the search. Painted ink runs a little
# wider than the model's fill, so the seed aims this much beyond the
# requested gap and the rasterizer certifies the real distance.
SEED_SLACK = 1.5
# How many painted measurements one placement may take while it corrects
# the seeded endpoints against the real rasterizer.
MAX_MEASURED_ATTEMPTS = 12
# The slack a measurement window keeps around a label's conservative
# extent, so the window's own edge never clips the label's ink.
WINDOW_PAD = 2


class CalloutError(RuntimeError):
    """A linked arrow cannot be placed for a user-visible reason."""


@dataclass(frozen=True)
class PlacementFacts:
    """The measured facts behind one resolved linked arrow."""

    note_bounds: Box
    note_center: Point2
    target_center: Point2
    source_perpendicular_miss: float
    target_perpendicular_miss: float
    note_clearance: float
    target_clearance: float

    def as_dict(self) -> dict[str, object]:
        return {
            "note_bounds": {
                "x": _fact(self.note_bounds[0]),
                "y": _fact(self.note_bounds[1]),
                "width": _fact(self.note_bounds[2] - self.note_bounds[0]),
                "height": _fact(self.note_bounds[3] - self.note_bounds[1]),
            },
            "note_center": {
                "x": _fact(self.note_center[0]),
                "y": _fact(self.note_center[1]),
            },
            "target_center": {
                "x": _fact(self.target_center[0]),
                "y": _fact(self.target_center[1]),
            },
            "source_perpendicular_miss": _fact(self.source_perpendicular_miss),
            "target_perpendicular_miss": _fact(self.target_perpendicular_miss),
            "note_clearance": _fact(self.note_clearance),
            "target_clearance": _fact(self.target_clearance),
        }


@dataclass(frozen=True)
class ResolvedCallout:
    """One linked arrow resolved into concrete endpoints and its facts."""

    arrow: Arrow
    facts: PlacementFacts


@dataclass(frozen=True)
class PaintedGroup:
    """The complete painted ink of one linked arrow's note group.

    The bounds are the alpha bounds of the real text and badge painters:
    what those labels actually paint, antialias and faint glow included.
    """

    bounds: Box
    center: Point2


@dataclass(frozen=True)
class _Measured:
    """The painted facts of one candidate endpoint pair."""

    tail: Point2
    tip: Point2
    note_clearance: float
    target_clearance: float
    source_miss: float
    target_miss: float
    collision: bool


def _fact(value: float) -> float:
    """Round one measured fact for the report, keeping it reproducible."""
    return round(value + 0.0, 3)


def _union(first: Box, second: Box) -> Box:
    return (
        min(first[0], second[0]),
        min(first[1], second[1]),
        max(first[2], second[2]),
        max(first[3], second[3]),
    )


def _center(box: Box) -> Point2:
    return ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)


def _rect(box: CropBox) -> Box:
    return (float(box.x), float(box.y), float(box.x + box.width), float(box.y + box.height))


def _point_in_box(point: Point2, box: Box) -> bool:
    return box[0] <= point[0] <= box[2] and box[1] <= point[1] <= box[3]


def _boxes_overlap(first: Box, second: Box) -> bool:
    """Positive-area overlap of two half-open rectangles."""
    return min(first[2], second[2]) > max(first[0], second[0]) and min(first[3], second[3]) > max(
        first[1], second[1]
    )


def _point_box_distance(point: Point2, box: Box) -> float:
    """Distance from a point to a half-open rectangle; 0 inside it."""
    dx = max(box[0] - point[0], point[0] - box[2], 0.0)
    dy = max(box[1] - point[1], point[1] - box[3], 0.0)
    return math.hypot(dx, dy)


def _ray_box_interval(box: Box, origin: Point2, direction: Point2) -> tuple[float, float] | None:
    """The parameter interval where the ray meets the rectangle, or None."""
    low, high = -math.inf, math.inf
    for index in (0, 1):
        start = origin[index]
        step = direction[index]
        if step == 0.0:
            if start < box[index] or start > box[index + 2]:
                return None
            continue
        near = (box[index] - start) / step
        far = (box[index + 2] - start) / step
        if near > far:
            near, far = far, near
        low = max(low, near)
        high = min(high, far)
    if low > high:
        return None
    return (low, high)


def _orientation(a: Point2, b: Point2, c: Point2) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _segments_cross(a: Point2, b: Point2, c: Point2, d: Point2) -> bool:
    first = _orientation(c, d, a)
    second = _orientation(c, d, b)
    third = _orientation(a, b, c)
    fourth = _orientation(a, b, d)
    return ((first > 0) != (second > 0)) and ((third > 0) != (fourth > 0))


def _point_segment_distance(point: Point2, a: Point2, b: Point2) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    if length2 == 0.0:
        return math.hypot(point[0] - a[0], point[1] - a[1])
    position = ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length2
    position = max(0.0, min(1.0, position))
    return math.hypot(point[0] - (a[0] + position * dx), point[1] - (a[1] + position * dy))


def _segment_distance(a: Point2, b: Point2, c: Point2, d: Point2) -> float:
    if _segments_cross(a, b, c, d):
        return 0.0
    return min(
        _point_segment_distance(a, c, d),
        _point_segment_distance(b, c, d),
        _point_segment_distance(c, a, b),
        _point_segment_distance(d, a, b),
    )


def _point_in_polygon(point: Point2, polygon: tuple[Point2, ...]) -> bool:
    inside = False
    count = len(polygon)
    for index in range(count):
        x0, y0 = polygon[index]
        x1, y1 = polygon[(index + 1) % count]
        if (y0 > point[1]) != (y1 > point[1]):
            crossing = (point[1] - y0) / (y1 - y0)
            if point[0] < x0 + crossing * (x1 - x0):
                inside = not inside
    return inside


def _box_polygon_distance(box: Box, polygon: tuple[Point2, ...]) -> float:
    """Distance from a rectangle to a convex polygon; 0 when they touch."""
    corners = (
        (box[0], box[1]),
        (box[2], box[1]),
        (box[2], box[3]),
        (box[0], box[3]),
    )
    if any(_point_in_box(vertex, box) for vertex in polygon):
        return 0.0
    if _point_in_polygon(corners[0], polygon):
        return 0.0
    best = math.inf
    count = len(polygon)
    for index in range(count):
        first = polygon[index]
        second = polygon[(index + 1) % count]
        for corner in range(4):
            start = corners[corner]
            end = corners[(corner + 1) % 4]
            best = min(best, _segment_distance(first, second, start, end))
    return best


@dataclass(frozen=True)
class Ink:
    """The painted ink of one straight arrow head, as a convex primitive.

    The head's fill plus the border and the glow the style adds around it.
    This envelope only seeds the endpoint search: the rasterizer decides
    every clearance and collision the placement keeps.
    """

    head: tuple[Point2, ...]
    effect_reach: float = 0.0

    def distance_to(self, box: Box) -> float:
        """Clear distance from the painted ink to a rectangle; 0 when they touch."""
        return max(0.0, _box_polygon_distance(box, self.head) - self.effect_reach)


def _effect_reach(style: ArrowStyle) -> float:
    """How far the style's border and glow reach beyond the fill, per side."""
    return max(style.border_width, style.glow_sigma * GLOW_REACH_SIGMAS)


def _head_ink(tip: Point2, style: ArrowStyle, direction: Point2) -> Ink:
    """The ink model of the head alone, for the tip's clearance search.

    The head is the closest part of a straight arrow to a target beyond its
    tip: the shaft lies behind the head, so it is never nearer.
    """
    normal_x, normal_y = -direction[1], direction[0]
    profile = profile_for(style.template)
    head_length = style.head_size * profile.head_length_ratio
    base = (tip[0] - direction[0] * head_length, tip[1] - direction[1] * head_length)
    head_half = style.head_size * profile.head_half_ratio
    return Ink(
        head=(
            (base[0] + normal_x * head_half, base[1] + normal_y * head_half),
            tip,
            (base[0] - normal_x * head_half, base[1] - normal_y * head_half),
        ),
        effect_reach=_effect_reach(style),
    )


def _round_half_up(value: float) -> int:
    """Round to the nearest integer, halves up, like the renderer's pixels."""
    return int(math.floor(value + 0.5))


def _miss(center: Point2, tail: Point2, tip: Point2) -> float:
    """Perpendicular distance from a center to the arrow's own axis."""
    axis_x, axis_y = tip[0] - tail[0], tip[1] - tail[1]
    length = math.hypot(axis_x, axis_y)
    if length == 0.0:
        return math.inf
    return abs(axis_x * (center[1] - tail[1]) - axis_y * (center[0] - tail[0])) / length


def _projection(center: Point2, tail: Point2, tip: Point2) -> float:
    """Signed distance from the tail to a center along the arrow's axis."""
    axis_x, axis_y = tip[0] - tail[0], tip[1] - tail[1]
    length = math.hypot(axis_x, axis_y)
    if length == 0.0:
        return math.inf
    return ((center[0] - tail[0]) * axis_x + (center[1] - tail[1]) * axis_y) / length


def _largest_feasible(clearance, high: float, threshold: float) -> float:
    """The largest parameter whose clearance still reaches the threshold.

    The clearance falls as the parameter grows, so the boundary is found by
    bisection between a feasible and an infeasible parameter.
    """
    span = 64.0
    low = high - span
    while clearance(low) < threshold:
        span *= 2.0
        low = high - span
    for _ in range(_BISECTION_STEPS):
        middle = (low + high) / 2.0
        if clearance(middle) >= threshold:
            low = middle
        else:
            high = middle
    return low


def _smallest_feasible(clearance, low: float, threshold: float) -> float:
    """The smallest parameter whose clearance still reaches the threshold.

    The clearance rises as the parameter grows, so the boundary is found by
    bisection between an infeasible and a feasible parameter.
    """
    span = 64.0
    high = low + span
    while clearance(high) < threshold:
        span *= 2.0
        high = low + span
    for _ in range(_BISECTION_STEPS):
        middle = (low + high) / 2.0
        if clearance(middle) >= threshold:
            high = middle
        else:
            low = middle
    return high


def _candidate_points(ideal: Point2) -> list[Point2]:
    """Integer points around the intended endpoint, nearest first."""
    base_x = _round_half_up(ideal[0])
    base_y = _round_half_up(ideal[1])
    offsets = sorted(
        (dx * dx + dy * dy, dx, dy)
        for dx in range(-ENDPOINT_SEARCH_RADIUS, ENDPOINT_SEARCH_RADIUS + 1)
        for dy in range(-ENDPOINT_SEARCH_RADIUS, ENDPOINT_SEARCH_RADIUS + 1)
    )
    return [(base_x + dx, base_y + dy) for _, dx, dy in offsets]


def _ranked_endpoints(
    note_center: Point2, target_center: Point2, ideal_tail: Point2, ideal_tip: Point2
) -> list[tuple[float, float, Point2, Point2]]:
    """Integer endpoint pairs near the intended line, best first.

    A pair is better when it misses either center less, and when it stays
    nearer the intended endpoints. The miss is what the contract bounds, so
    it ranks first.
    """
    ranked: list[tuple[float, float, Point2, Point2]] = []
    for tail in _candidate_points(ideal_tail):
        for tip in _candidate_points(ideal_tip):
            miss = max(_miss(note_center, tail, tip), _miss(target_center, tail, tip))
            cost = (tail[0] - ideal_tail[0]) ** 2 + (tail[1] - ideal_tail[1]) ** 2
            cost += (tip[0] - ideal_tip[0]) ** 2 + (tip[1] - ideal_tip[1]) ** 2
            ranked.append((miss, cost, tail, tip))
    ranked.sort(key=lambda entry: (entry[0], entry[1]))
    return ranked


# --- painted ink -------------------------------------------------------


def _painted_labels(recipe: Recipe, texts: tuple, badges: tuple) -> Image.Image:
    """The alpha mask of the given labels, painted on the output canvas.

    The labels go through the same painters the renderer uses, so the mask
    holds exactly the ink those labels paint: antialiased edges and faint
    glow included.
    """
    canvas = Image.new("RGBA", output_size(recipe.crop, recipe.padding), (0, 0, 0, 0))
    if texts:
        paint_texts(canvas, replace(recipe, texts=tuple(texts)))
    if badges:
        paint_badges(canvas, replace(recipe, badges=tuple(badges)))
    return canvas.getchannel("A")


def _painted_arrow(recipe: Recipe, arrow: Arrow) -> Image.Image:
    """The alpha mask of one arrow's painted ink, on the output canvas.

    The arrow is rasterized by the renderer's own rasterizer, so the mask
    is the coverage the output carries, antialias and effects included.
    """
    canvas = Image.new("RGBA", output_size(recipe.crop, recipe.padding), (0, 0, 0, 0))
    paint_styled_arrow(canvas, recipe, arrow, None)
    return canvas.getchannel("A")


def _label_extent(label: TextNote | Badge, recipe: Recipe, sides: PaddingSides) -> Box:
    """The conservative canvas box one label of a note group can paint into.

    The extent comes from the painters' own layout, so it covers every
    line, plate, underline, glow and badge disc the label draws. It only
    sizes a measurement window: the painted alpha decides the real bounds.
    """
    if isinstance(label, TextNote):
        return note_extent(label, recipe.crop, sides)
    return badge_extent(label, recipe.crop, sides)


def _label_window(extent: Box, index: int) -> tuple[int, int, int, int]:
    """The local painting window that holds one label's complete ink.

    The window is sized from the label's conservative extent, so a line or
    a component that lies beyond the visible canvas is still measured and
    never mistaken for a complete note. It is a local window, so it never
    enlarges the output canvas, and it is admitted against the shared
    pixel budget before it is allocated.
    """
    left = math.floor(extent[0]) - WINDOW_PAD
    top = math.floor(extent[1]) - WINDOW_PAD
    right = math.ceil(extent[2]) + WINDOW_PAD
    bottom = math.ceil(extent[3]) + WINDOW_PAD
    width = right - left
    height = bottom - top
    if width <= 0 or height <= 0:
        return (0, 0, 0, 0)
    if width * height > MAX_PIXELS:
        raise CalloutError(
            f"arrows[{index}]: the note group is too large to measure "
            f"within the {MAX_PIXELS} pixel budget"
        )
    return (left, top, right, bottom)


def _painted_window(
    recipe: Recipe, label: TextNote | Badge, window: tuple[int, int, int, int]
) -> Image.Image:
    """The alpha mask of one label, painted in its own local window.

    The label is painted by the renderer's own painter, shifted into the
    window, so the mask holds exactly the ink that label paints: antialiased
    edges and faint glow included.
    """
    left, top, right, bottom = window
    canvas = Image.new("RGBA", (right - left, bottom - top), (0, 0, 0, 0))
    shifted = replace(label, at=Point(label.at.x - left, label.at.y - top))
    if isinstance(label, TextNote):
        paint_texts(canvas, replace(recipe, texts=(shifted,)))
    else:
        paint_badges(canvas, replace(recipe, badges=(shifted,)))
    return canvas.getchannel("A")


def _overlaps(alpha: Image.Image, protected: Image.Image) -> bool:
    """Whether the painted ink and the protected mask share any pixel.

    Collision is membership, not opacity: two faint coverages that share a
    pixel still overlap, and rounding their product to zero would hide the
    collision. Both masks are thresholded to their nonzero pixels before
    they are intersected, which keeps faint antialias and glow in force.
    """
    ink = alpha.point(lambda value: 255 if value else 0)
    blocked = protected.point(lambda value: 255 if value else 0)
    return ImageChops.multiply(ink, blocked).getbbox() is not None


def _ink_pixels(alpha: Image.Image):
    """Every painted pixel of a mask, as (x, y) pairs."""
    bbox = alpha.getbbox()
    if bbox is None:
        return
    left, top, _, _ = bbox
    region = alpha.crop(bbox)
    width = region.width
    for index, value in enumerate(region.get_flattened_data()):
        if value:
            yield left + index % width, top + index // width


def _clearances(pixels, box: Box) -> float:
    """The clear distance from painted pixels to a rectangle.

    A painted pixel is a square of one pixel, so the distance is measured
    from the square to the rectangle, and touching counts as no clearance.
    """
    best = math.inf
    for x, y in pixels:
        dx = max(box[0] - (x + 1), x - box[2], 0.0)
        dy = max(box[1] - (y + 1), y - box[3], 0.0)
        distance = math.hypot(dx, dy)
        if distance < best:
            best = distance
    return best


def _measure_group(recipe: Recipe, linked: LinkedArrow, index: int) -> PaintedGroup:
    """Measure the complete painted ink of one linked arrow's note group.

    The group is measured whole: every selected label is painted by the
    renderer's own painter in a local window sized from that label's
    conservative extent, so a line or a component that lies beyond the
    visible canvas is still measured. The bounds are the painted alpha's
    bounds, never the extent's, and a group the canvas clips is rejected.
    """
    texts = tuple((recipe.texts or ())[reference] for reference in linked.note.texts)
    badges = tuple((recipe.badges or ())[reference] for reference in linked.note.badges)
    sides = padding_sides(recipe.padding)
    shift_x = recipe.crop.x - sides.left
    shift_y = recipe.crop.y - sides.top
    visible = (
        recipe.crop.x - sides.left,
        recipe.crop.y - sides.top,
        recipe.crop.x + recipe.crop.width + sides.right,
        recipe.crop.y + recipe.crop.height + sides.bottom,
    )
    bounds: Box | None = None
    for label in (*texts, *badges):
        window = _label_window(_label_extent(label, recipe, sides), index)
        if window == (0, 0, 0, 0):
            continue
        mask = _painted_window(recipe, label, window)
        bbox = mask.getbbox()
        if bbox is None:
            continue
        box = (
            bbox[0] + window[0] + shift_x,
            bbox[1] + window[1] + shift_y,
            bbox[2] + window[0] + shift_x,
            bbox[3] + window[1] + shift_y,
        )
        bounds = box if bounds is None else _union(bounds, box)
    if bounds is None:
        raise CalloutError(f"arrows[{index}]: the note group has no visible ink")
    if not _boxes_overlap(bounds, visible):
        raise CalloutError(f"arrows[{index}]: the note group is not visible in the current canvas")
    if (
        bounds[0] < visible[0]
        or bounds[1] < visible[1]
        or bounds[2] > visible[2]
        or bounds[3] > visible[3]
    ):
        raise CalloutError(f"arrows[{index}]: the note group is clipped by the canvas edge")
    return PaintedGroup(bounds=bounds, center=_center(bounds))


def _canvas_rect(recipe: Recipe, box: CropBox) -> Box:
    """One source rectangle in output-canvas coordinates."""
    sides = padding_sides(recipe.padding)
    return (
        float(box.x - recipe.crop.x + sides.left),
        float(box.y - recipe.crop.y + sides.top),
        float(box.x + box.width - recipe.crop.x + sides.left),
        float(box.y + box.height - recipe.crop.y + sides.top),
    )


def _protected_mask(
    recipe: Recipe,
    groups: dict[int, PaintedGroup],
    skip: int,
    linked: LinkedArrow,
) -> Image.Image:
    """Every region this arrow's painted ink may not touch, as one mask.

    The mask holds the painted ink of the other labels, the boxes of the
    other linked note groups, the other linked targets, the declared avoid
    rectangles, and this arrow's own note group and target.
    """
    size = output_size(recipe.crop, recipe.padding)
    mask = Image.new("L", size, 0)
    referenced_texts = set(linked.note.texts)
    referenced_badges = set(linked.note.badges)
    other_texts = tuple(
        note for position, note in enumerate(recipe.texts or ()) if position not in referenced_texts
    )
    other_badges = tuple(
        badge
        for position, badge in enumerate(recipe.badges or ())
        if position not in referenced_badges
    )
    if other_texts or other_badges:
        mask = ImageChops.lighter(mask, _painted_labels(recipe, other_texts, other_badges))
    draw = ImageDraw.Draw(mask)

    def fill(box: Box) -> None:
        draw.rectangle((box[0], box[1], box[2] - 1, box[3] - 1), fill=255)

    sides = padding_sides(recipe.padding)
    shift_x = recipe.crop.x - sides.left
    shift_y = recipe.crop.y - sides.top
    for position, group in groups.items():
        if position != skip:
            fill(
                (
                    group.bounds[0] - shift_x,
                    group.bounds[1] - shift_y,
                    group.bounds[2] - shift_x,
                    group.bounds[3] - shift_y,
                )
            )
    for arrow in recipe.arrows or ():
        if isinstance(arrow, LinkedArrow) and arrow is not linked:
            fill(_canvas_rect(recipe, arrow.target))
    for rect in linked.avoid:
        fill(_canvas_rect(recipe, rect))
    group = groups[skip]
    fill(
        (
            group.bounds[0] - shift_x,
            group.bounds[1] - shift_y,
            group.bounds[2] - shift_x,
            group.bounds[3] - shift_y,
        )
    )
    fill(_canvas_rect(recipe, linked.target))
    return mask


def _place(
    index: int,
    linked: LinkedArrow,
    group: PaintedGroup,
    protected: Image.Image,
    recipe: Recipe,
) -> ResolvedCallout:
    """Resolve one linked arrow into endpoints, facts and verified clearances.

    The conservative envelope seeds the endpoints; the rasterizer then
    certifies them. Every clearance the placement keeps and every clearance
    the report states comes from the painted pixels.
    """
    style = linked.style
    gap = linked.gap
    sides = padding_sides(recipe.padding)
    shift_x = recipe.crop.x - sides.left
    shift_y = recipe.crop.y - sides.top
    # Canvas coordinates: the painted pixels live there, and a translation
    # leaves every distance below unchanged.
    group_box = (
        group.bounds[0] - shift_x,
        group.bounds[1] - shift_y,
        group.bounds[2] - shift_x,
        group.bounds[3] - shift_y,
    )
    target_box = _canvas_rect(recipe, linked.target)
    note_center = _center(group_box)
    target_center = _center(target_box)
    crop = recipe.crop
    if not (
        crop.x <= linked.target.x
        and linked.target.x + linked.target.width <= crop.x + crop.width
        and crop.y <= linked.target.y
        and linked.target.y + linked.target.height <= crop.y + crop.height
    ):
        raise CalloutError(f"arrows[{index}]: the target must lie fully inside the current crop")
    if _boxes_overlap(group_box, target_box):
        raise CalloutError(f"arrows[{index}]: the note group overlaps the target")
    delta_x = target_center[0] - note_center[0]
    delta_y = target_center[1] - note_center[1]
    distance = math.hypot(delta_x, delta_y)
    if distance <= 0.0:
        raise CalloutError(f"arrows[{index}]: the note group and the target share one center")
    direction = (delta_x / distance, delta_y / distance)
    # The room an arrow has is the span of the centerline ray between the
    # note group and the target, because the arrow runs along that ray.
    # The minimum distance between the two rectangles is a lower bound on
    # that span, never an upper bound, so it cannot bound a gap.
    head_length = style.head_size * profile_for(style.template).head_length_ratio
    interval = _ray_box_interval(target_box, note_center, direction)
    if interval is None:
        raise CalloutError(f"arrows[{index}]: the target is not on the line from the note group")
    entry = interval[0]
    group_interval = _ray_box_interval(group_box, note_center, direction)
    exit_point = group_interval[1] if group_interval is not None else 0.0
    room = entry - exit_point
    if room < style.head_size / HEAD_MAX_DISTANCE_SHARE:
        raise CalloutError(
            f"arrows[{index}]: the note group and the target leave no room for the arrow head"
        )
    # A gap wider than the room can never fit. The bound is an integer, so
    # an enormous authored gap is rejected before any float conversion.
    if gap > math.floor((room - head_length) / 2.0):
        raise CalloutError(
            f"arrows[{index}]: the requested gap leaves no room "
            "between the note group and the target"
        )
    gap_value = float(gap)

    effect = _effect_reach(style)
    tail_half = (style.shaft_width / 2.0) * profile_for(style.template).tail_width_ratio
    threshold = gap_value + SEED_SLACK

    def tip_clearance(parameter: float) -> float:
        tip = (note_center[0] + parameter * direction[0], note_center[1] + parameter * direction[1])
        return _head_ink(tip, style, direction).distance_to(target_box)

    def tail_clearance(parameter: float) -> float:
        tail = (
            note_center[0] + parameter * direction[0],
            note_center[1] + parameter * direction[1],
        )
        return max(0.0, _point_box_distance(tail, group_box) - tail_half) - effect

    tip_parameter = _largest_feasible(tip_clearance, entry, threshold)
    tail_parameter = _smallest_feasible(tail_clearance, exit_point, threshold)
    if tip_parameter - tail_parameter < style.head_size / HEAD_MAX_DISTANCE_SHARE:
        raise CalloutError(
            f"arrows[{index}]: the note group and the target leave no room for the arrow head"
        )

    def arrow_for(tail: Point2, tip: Point2) -> Arrow:
        """One candidate arrow, with its endpoints in source coordinates."""
        return Arrow(
            tail=Point(
                int(_round_half_up(tail[0])) + shift_x,
                int(_round_half_up(tail[1])) + shift_y,
            ),
            tip=Point(
                int(_round_half_up(tip[0])) + shift_x,
                int(_round_half_up(tip[1])) + shift_y,
            ),
            style=style,
            layer="canvas",
        )

    def measure(tail: Point2, tip: Point2) -> _Measured:
        """The painted facts of one candidate endpoint pair."""
        alpha = _painted_arrow(recipe, arrow_for(tail, tip))
        pixels = tuple(_ink_pixels(alpha))
        note_clearance = _clearances(pixels, group_box)
        target_clearance = _clearances(pixels, target_box)
        collision = _overlaps(alpha, protected)
        return _Measured(
            tail=tail,
            tip=tip,
            note_clearance=note_clearance,
            target_clearance=target_clearance,
            source_miss=_miss(note_center, tail, tip),
            target_miss=_miss(target_center, tail, tip),
            collision=collision,
        )

    for _ in range(MAX_MEASURED_ATTEMPTS):
        ideal_tail = (
            note_center[0] + tail_parameter * direction[0],
            note_center[1] + tail_parameter * direction[1],
        )
        ideal_tip = (
            note_center[0] + tip_parameter * direction[0],
            note_center[1] + tip_parameter * direction[1],
        )
        ranked = _ranked_endpoints(note_center, target_center, ideal_tail, ideal_tip)
        chosen: tuple[Point2, Point2] | None = None
        for miss, _cost, tail, tip in ranked:
            if miss > MAX_PERPENDICULAR_MISS:
                break
            length = math.hypot(tip[0] - tail[0], tip[1] - tail[1])
            if length <= 0.0:
                continue
            # The authored head may take at most its share of the reach.
            # The check holds for the final rounded endpoints, not only for
            # the seeded ones, so a rounded or retreated candidate never
            # carries a head the style contract forbids.
            if style.head_size > HEAD_MAX_DISTANCE_SHARE * length:
                continue
            # The note's centre lies behind the tail and the target's
            # centre lies ahead of the tip: the arrow points at the target.
            if _projection(note_center, tail, tip) > 0.0:
                continue
            if _projection(target_center, tail, tip) < length:
                continue
            chosen = (tail, tip)
            break
        if chosen is None:
            break
        tail, tip = chosen
        measured = measure(tail, tip)
        if measured.collision:
            break
        if measured.note_clearance < gap_value:
            # The painted ink sits closer than the gap: move the tail on.
            tail_parameter += max(1.0, (gap_value - measured.note_clearance) * 1.25)
            continue
        if measured.target_clearance < gap_value:
            # The painted head sits closer than the gap: move the tip back.
            tip_parameter -= max(1.0, (gap_value - measured.target_clearance) * 1.25)
            continue
        return ResolvedCallout(
            arrow=arrow_for(tail, tip),
            facts=PlacementFacts(
                note_bounds=group.bounds,
                note_center=_center(group.bounds),
                target_center=_center(_rect(linked.target)),
                source_perpendicular_miss=measured.source_miss,
                target_perpendicular_miss=measured.target_miss,
                note_clearance=measured.note_clearance,
                target_clearance=measured.target_clearance,
            ),
        )
    raise CalloutError(
        f"arrows[{index}]: no straight link fits between the note group and the target"
    )


def resolve_callouts(recipe: Recipe) -> dict[int, ResolvedCallout]:
    """Resolve every linked arrow in the recipe.

    The resolution is read-only: it measures the recipe's own notes and
    badges, aims each linked arrow at its target and verifies the result
    against the painted pixels. A linked arrow that cannot be placed raises
    ``CalloutError`` with the index of the offending arrow.
    """
    arrows = recipe.arrows or ()
    linked = [
        (index, arrow) for index, arrow in enumerate(arrows) if isinstance(arrow, LinkedArrow)
    ]
    if not linked:
        return {}
    groups: dict[int, PaintedGroup] = {}
    for index, arrow in linked:
        groups[index] = _measure_group(recipe, arrow, index)
    resolved: dict[int, ResolvedCallout] = {}
    for index, arrow in linked:
        protected = _protected_mask(recipe, groups, index, arrow)
        resolved[index] = _place(index, arrow, groups[index], protected, recipe)
    return resolved
