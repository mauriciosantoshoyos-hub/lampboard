"""Draw the app icon at every size macOS wants. Usage: make_icon.py <svg> <folder.iconset>"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QRectF
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer


def draw(svg: str, folder: Path) -> None:
    """Write icon_16x16.png and the rest into an .iconset folder."""
    folder.mkdir(parents=True, exist_ok=True)
    picture = QSvgRenderer(svg)
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            pixels = size * scale
            image = QImage(pixels, pixels, QImage.Format.Format_ARGB32)
            image.fill(0)
            painter = QPainter(image)
            picture.render(painter, QRectF(0, 0, pixels, pixels))
            painter.end()
            image.save(str(folder / f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"))


if __name__ == "__main__":
    app = QGuiApplication(sys.argv[:1])
    draw(sys.argv[1], Path(sys.argv[2]))
