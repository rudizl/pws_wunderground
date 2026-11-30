"""The brand images Home Assistant shows for the integration."""

from __future__ import annotations

from pathlib import Path
import struct

import pytest

BRAND = Path(__file__).parents[1] / "custom_components" / "pws_wunderground" / "brand"


@pytest.mark.parametrize(
    ("name", "size"),
    [
        ("icon.png", 256),
        ("icon@2x.png", 512),
        ("dark_icon.png", 256),
        ("dark_icon@2x.png", 512),
    ],
)
def test_brand_images(name: str, size: int) -> None:
    """Each image is a square PNG of the size Home Assistant expects."""
    data = (BRAND / name).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", data[16:24]) == (size, size)
