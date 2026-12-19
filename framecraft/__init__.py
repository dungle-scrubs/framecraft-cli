"""Framecraft: local CLI for editable still-image framing.

Imports a PNG or JPEG, retains the exact original bytes in a portable project
directory together with an editable JSON recipe, and renders a native-pixel
crop on a solid background with deliberate padding. The CLI does not interpret
the article brief, capture a screen, or call a model.
"""

__all__ = ["__version__"]

__version__ = "0.1.0"
