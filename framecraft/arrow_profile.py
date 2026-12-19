"""Authoritative packaged arrow profiles: each bundled SVG asset is its source.

Every template the CLI admits ships as an asset under ``assets`` that
carries the profile contract as machine readable metadata plus a rendered
canonical instance. ``PROFILES`` is the registry: a template name maps to
its parsed :class:`ArrowProfile` and its asset file's SHA-256. Schema
validation and raster geometry both consume the facts parsed here, so the
packaged files, not a parallel set of hardcoded numbers, define the arrow
silhouettes, and a render reports the hash of the template it used.
"""

from __future__ import annotations

import hashlib
import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from importlib import resources

# The packaged templates, sorted: the default `tapered-v1` and the
# uniform-width `straight-v1`.
TEMPLATES = ("straight-v1", "tapered-v1")
TEMPLATE_NAME = "tapered-v1"
PROFILE_VERSION = 1
_PROFILE_ELEMENT_ID = "framecraft-profile"


class ProfileError(RuntimeError):
    """A packaged arrow profile asset is missing or malformed."""


@dataclass(frozen=True)
class ArrowProfile:
    """Normalized profile facts consumed by schema fit rules and geometry."""

    template: str
    version: int
    tail_width_ratio: float
    taper_exponent: float
    head_length_ratio: float
    head_half_ratio: float

    @property
    def head_width_ratio(self) -> float:
        """Full head base width as a share of head size (2 x head_half_ratio)."""
        return 2.0 * self.head_half_ratio


@dataclass(frozen=True)
class ProfileAsset:
    """One packaged template: its parsed profile and its asset's hash."""

    profile: ArrowProfile
    sha256: str


def _read_asset(template: str) -> bytes:
    name = f"assets/{template}.svg"
    try:
        return (resources.files("framecraft") / name).read_bytes()
    except (FileNotFoundError, OSError, ModuleNotFoundError) as exc:
        raise ProfileError(f"bundled arrow profile asset is missing: {name}") from exc


def _parse_profile(data: bytes, template: str) -> ArrowProfile:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ProfileError(f"bundled arrow profile asset is not valid XML: {exc}") from exc
    node = None
    for element in root.iter():
        local_name = element.tag.rsplit("}", 1)[-1]
        if local_name == "metadata" and element.get("id") == _PROFILE_ELEMENT_ID:
            node = element
            break
    if node is None or node.text is None:
        raise ProfileError("bundled arrow profile asset lacks its profile metadata")
    try:
        raw = json.loads(node.text)
    except json.JSONDecodeError as exc:
        raise ProfileError(f"bundled arrow profile metadata is not valid JSON: {exc}") from exc
    try:
        profile = ArrowProfile(
            template=str(raw["template"]),
            version=int(raw["version"]),
            tail_width_ratio=float(raw["tail_width_ratio"]),
            taper_exponent=float(raw["taper_exponent"]),
            head_length_ratio=float(raw["head_length_ratio"]),
            head_half_ratio=float(raw["head_half_ratio"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ProfileError(f"bundled arrow profile metadata is incomplete: {exc}") from exc
    if profile.template != template or profile.version != PROFILE_VERSION:
        raise ProfileError(f"bundled arrow profile must be {template} version {PROFILE_VERSION}")
    if not 0.0 < profile.tail_width_ratio <= 1.0:
        raise ProfileError("tail_width_ratio must lie in (0, 1]")
    if profile.taper_exponent < 1.0:
        raise ProfileError("taper_exponent must be at least 1")
    if not 0.0 < profile.head_length_ratio <= 1.0:
        raise ProfileError("head_length_ratio must lie in (0, 1]")
    if not 0.0 < profile.head_half_ratio < 0.5:
        raise ProfileError("head_half_ratio must lie in (0, 0.5)")
    return profile


def _load_asset(template: str) -> ProfileAsset:
    data = _read_asset(template)
    digest = hashlib.sha256(data).hexdigest()
    return ProfileAsset(profile=_parse_profile(data, template), sha256=digest)


PROFILES: dict[str, ProfileAsset] = {template: _load_asset(template) for template in TEMPLATES}


def profile_for(template: str) -> ArrowProfile:
    """The parsed profile of one template; an unknown name is an error."""
    asset = PROFILES.get(template)
    if asset is None:
        raise ProfileError(f'unknown arrow template: "{template}"')
    return asset.profile


def template_sha256(template: str) -> str:
    """The SHA-256 of the template asset an arrow renders from."""
    asset = PROFILES.get(template)
    if asset is None:
        raise ProfileError(f'unknown arrow template: "{template}"')
    return asset.sha256


# The historical single-template names stay pointed at the default
# `tapered-v1` asset for callers that have not named a template.
ASSET_BYTES = _read_asset(TEMPLATE_NAME)
TEMPLATE_SHA256 = PROFILES[TEMPLATE_NAME].sha256
PROFILE = PROFILES[TEMPLATE_NAME].profile
