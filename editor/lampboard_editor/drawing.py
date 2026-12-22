"""Drawing that the controller and the clipboard above it share."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter


def ink_on(rgb: str) -> str:
    """Return black or white, whichever reads better on a color."""
    c = QColor(rgb)
    bright = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
    return "#0E1013" if bright > 120 else "#FFFFFF"


def draw_words(painter: QPainter, family: QFont, rect: QRectF, words: str, ink: str, size: float) -> None:
    """Write words in the middle of a box, smaller if they don't fit, and cut short if that isn't enough.

    Args:
        painter: What to draw with.
        family: The font. Its size and weight are changed.
        rect: The box.
        words: What to write.
        ink: The color to write in.
        size: The size to start from, in pixels.
    """
    font = QFont(family)
    font.setWeight(QFont.Weight.DemiBold)
    painter.setPen(QColor(ink))
    inner = rect.adjusted(3, 3, -3, -4)
    smallest = max(int(size * 0.7), 8)
    for pixels in range(max(int(size), smallest), smallest - 1, -1):  # a long word gets smaller before it's cut
        font.setPixelSize(pixels)
        fits = QFontMetricsF(font)
        if all(fits.horizontalAdvance(w) <= inner.width() for w in words.split()):
            break
    painter.setFont(font)
    if any(fits.horizontalAdvance(w) > inner.width() for w in words.split()):
        words = fits.elidedText(words, Qt.TextElideMode.ElideRight, inner.width())
    painter.drawText(inner, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, words)
