"""A PDF of the setup, one page per Layer, to print and keep next to the controller."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QBuffer, QIODevice, QLocale, QMarginsF, QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPageLayout, QPageSize, QPainter, QPdfWriter
from PySide6.QtWidgets import QWidget

from .controller_view import HEIGHT, WIDTH, ControllerView
from .layout import Layout
from .theme import PAPER
from .view_rules import Look

DOTS = 300  # per inch
VIEW = 900  # how wide the controller is drawn before it's scaled to the page


@dataclass(frozen=True, slots=True)
class Page:
    """One Layer: its name, how its Controls look, and a line of explanation."""

    title: str
    looks: Mapping[str, Look]
    note: str = ""


def pdf(pages: Sequence[Page], layout: Layout, day: str) -> bytes:
    """Return a PDF with one page per Layer.

    Args:
        pages: The Layers, in order.
        layout: The controller.
        day: Today's date, for the bottom of each page.
    """
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QPdfWriter(buffer)
    writer.setTitle(f"Lampboard: {layout.name}")
    writer.setResolution(DOTS)
    inches = QLocale().measurementSystem() == QLocale.MeasurementSystem.ImperialUSSystem
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.Letter if inches else QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(12, 12, 12, 12), QPageLayout.Unit.Millimeter)
    painter = QPainter(writer)
    try:
        for number, page in enumerate(pages):
            if number:
                writer.newPage()
            _draw(painter, page, layout, f"{layout.name} \u00b7 {day} \u00b7 page {number + 1} of {len(pages)}")
    finally:
        painter.end()  # Qt crashes if a painter outlives its writer
    return bytes(buffer.data().data())


def _draw(painter: QPainter, page: Page, layout: Layout, foot: str) -> None:
    whole = QRectF(painter.viewport())
    line = DOTS * 0.22

    def write(text: str, top: float, points: int, *, bold: bool = False) -> None:
        font = QFont(painter.font())
        font.setPointSize(points)
        font.setBold(bold)
        painter.setFont(font)
        painter.setPen(QColor(PAPER.text))
        painter.drawText(QRectF(0, top, whole.width(), line * 2), Qt.AlignmentFlag.AlignHCenter, text)

    write(page.title, 0, 20, bold=True)
    write(page.note, line * 1.9, 10)
    write(foot, whole.height() - line, 9)
    view = ControllerView(layout)
    view.set_theme(PAPER)
    view.set_state(connected=True, dim=False)
    view.show_looks(page.looks, {})
    view.resize(VIEW, round(VIEW * (HEIGHT + 0.6) / (WIDTH + 0.6)))
    room = QRectF(0, line * 3, whole.width(), whole.height() - line * 4.5)
    scale = min(room.width() / view.width(), room.height() / view.height())
    painter.save()
    painter.translate(room.center().x() - view.width() * scale / 2, room.top())
    painter.scale(scale, scale)
    view.render(painter, QPoint(), renderFlags=QWidget.RenderFlag.DrawChildren)
    painter.restore()
