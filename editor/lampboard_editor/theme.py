"""The Editor's colors and style sheet, in a dark and a light version."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

PICTURES = Path(__file__).resolve().parent.as_posix()


@dataclass(frozen=True, slots=True)
class Theme:
    """One set of colors."""

    back: str
    bar: str
    panel: str
    raised: str
    field: str
    line: str
    edge: str
    text: str
    soft: str
    faint: str
    accent: str
    on_accent: str
    warn_back: str
    warn_line: str
    bad_back: str
    danger: str
    body: str
    unlit: str
    unlit_text: str
    groove: str
    cap: str
    on_body: str
    """Words written straight on the controller's body."""
    on_faded: str
    """Words on a Pad whose color is faded."""


DARK = Theme(
    back="#101215", bar="#14161A", panel="#16181C", raised="#1B1E23", field="#101215", line="#23262C", edge="#3A3E46",
    text="#E6E7EA", soft="#B9BDC5", faint="#A0A5AE", accent="#F5A524", on_accent="#1A1206", warn_back="#2B2314",
    warn_line="#5A4417", bad_back="#3A1B1E", danger="#FF6B61", body="#1A1C20", unlit="#2A2D33", unlit_text="#A0A5AE",
    groove="#0E1013", cap="#C9CCD2", on_body="#C9CCD2", on_faded="#FFFFFF",
)  # fmt: skip

LIGHT = Theme(
    back="#F3F4F6", bar="#FFFFFF", panel="#FFFFFF", raised="#F7F8FA", field="#FFFFFF", line="#DDE0E5", edge="#B8BDC6",
    text="#1B1E23", soft="#454A53", faint="#5C626C", accent="#C77700", on_accent="#FFFFFF", warn_back="#FFF3DC",
    warn_line="#E3B968", bad_back="#FDE4E5", danger="#C62828", body="#26292F", unlit="#3A3E46", unlit_text="#C9CCD2",
    groove="#0E1013", cap="#C9CCD2", on_body="#C9CCD2", on_faded="#FFFFFF",
)  # fmt: skip

PAPER = replace(
    LIGHT,
    body="#FFFFFF",
    unlit="#FFFFFF",
    unlit_text="#454A53",
    groove="#D5D8DD",
    edge="#8B9099",
    on_body="#1B1E23",
    on_faded="#1B1E23",
)
"""Little ink, and dark words on white, for printing."""

LIGHTS = {"red": "#F0484E", "amber": "#F5A524", "green": "#3FCF8E", "grey": "#8B9099"}


def style_sheet(t: Theme) -> str:
    """Return the Qt style sheet for a theme."""
    return f"""
    QWidget {{ background: {t.back}; color: {t.text}; font-size: 14px; }}
    QLabel, QCheckBox, QRadioButton {{ background: transparent; }}
    #bar {{ background: {t.bar}; border-bottom: 1px solid {t.line}; }}
    #bar QWidget {{ background: transparent; }}
    #brand {{ font-size: 16px; font-weight: 600; }}
    #quiet {{ color: {t.faint}; font-size: 13px; }}
    #soft {{ color: {t.soft}; font-size: 13px; }}
    #title {{ font-size: 20px; font-weight: 600; }}
    #heading {{ font-size: 18px; font-weight: 600; }}
    #mode {{ color: {t.accent}; border: 1px solid {t.warn_line}; border-radius: 6px; padding: 3px 8px; font-size: 12px; }}
    #panel, #panel QScrollArea, #panelBody {{ background: {t.panel}; }}
    #panel {{ border: 1px solid {t.line}; border-radius: 14px; }}
    #panelBody QWidget {{ background: transparent; }}
    #pill {{ background: {t.raised}; border: 1px solid {t.line}; border-radius: 17px; }}
    #pill QWidget {{ background: transparent; }}
    #note {{ background: {t.raised}; border-radius: 8px; padding: 12px; color: {t.soft}; font-size: 13px; }}
    #note[bad="true"] {{ background: {t.bad_back}; }}
    #banner {{ background: {t.warn_back}; border-bottom: 1px solid {t.warn_line}; }}
    #banner QLabel {{ background: transparent; }}
    #rule, #panelBody #rule {{ background: {t.line}; }}
    QPushButton#section, #panelBody QPushButton#section {{ background: transparent; border: none; border-radius: 6px; padding: 4px 0; text-align: left; color: {t.accent}; font-size: 16px; font-weight: 700; }}
    QPushButton#section:focus, #panelBody QPushButton#section:focus {{ color: {t.text}; }}
    QPushButton {{ background: {t.raised}; border: 1px solid {t.edge}; border-radius: 8px; padding: 7px 14px; min-height: 20px; }}
    #panelBody QPushButton {{ background: {t.raised}; }}
    QPushButton:hover {{ border-color: {t.accent}; }}
    QPushButton:focus {{ border: 2px solid {t.accent}; padding: 6px 13px; }}
    QPushButton:disabled {{ color: {t.edge}; border-color: {t.line}; }}
    QPushButton#primary, #panelBody QPushButton#primary {{ background: {t.accent}; color: {t.on_accent}; border: none; font-weight: 600; padding: 9px 16px; }}
    QPushButton#primary:focus {{ border: 2px solid {t.text}; padding: 7px 14px; }}
    QPushButton#primary:disabled, #panelBody QPushButton#primary:disabled {{ background: {t.line}; color: {t.faint}; }}
    QPushButton:checked {{ border-color: {t.accent}; }}
    QPushButton#tab {{ color: {t.soft}; border-color: {t.line}; }}
    QPushButton#tab:checked {{ color: {t.text}; border: 2px solid {t.accent}; padding: 6px 13px; }}
    QPushButton#tab[dragging="true"] {{ background: {t.line}; border-color: {t.accent}; color: {t.text}; }}
    QPushButton#add {{ background: transparent; border: 1px dashed {t.edge}; color: {t.faint}; }}
    QPushButton[recording="true"] {{ background: {t.warn_back}; border-color: {t.accent}; }}
    QListWidget::item {{ padding: 6px 8px; border-radius: 6px; }}
    QListWidget::item:selected {{ background: {t.accent}; color: {t.on_accent}; }}
    QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QListWidget {{ background: {t.field}; border: 1px solid {t.edge}; border-radius: 8px; padding: 8px; selection-background-color: {t.accent}; selection-color: {t.on_accent}; }}
    #panelBody QLineEdit, #panelBody QComboBox, #panelBody QSpinBox {{ background: {t.field}; }}
    QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-color: {t.accent}; }}
    QLineEdit:read-only {{ color: {t.faint}; }}
    QComboBox::drop-down {{ border: none; width: 30px; }}
    QComboBox::down-arrow {{ image: url("{PICTURES}/chevron.png"); width: 16px; height: 16px; }}
    QComboBox QAbstractItemView {{ background: {t.field}; border: 1px solid {t.edge}; selection-background-color: {t.accent}; selection-color: {t.on_accent}; }}
    QSlider {{ min-height: 24px; }}
    QSlider::groove:horizontal {{ height: 6px; background: {t.edge}; border-radius: 3px; }}
    QSlider::sub-page:horizontal {{ background: {t.accent}; border-radius: 3px; }}
    QSlider::handle:horizontal {{ width: 16px; margin: -5px 0; background: {t.text}; border-radius: 8px; }}
    QSlider::handle:horizontal:focus {{ background: {t.accent}; border: 2px solid {t.text}; }}
    QPlainTextEdit {{ font-family: monospace; font-size: 12px; }}
    QCheckBox, QRadioButton {{ spacing: 10px; }}
    QRadioButton::indicator {{ width: 16px; height: 16px; border: 1px solid {t.edge}; border-radius: 9px; background: {t.field}; }}
    QRadioButton::indicator:checked {{ background: {t.accent}; border: 4px solid {t.field}; width: 10px; height: 10px; }}
    QCheckBox::indicator {{ width: 18px; height: 18px; border: 1px solid {t.edge}; border-radius: 5px; background: {t.field}; }}
    QCheckBox::indicator:checked {{ background: {t.accent}; border-color: {t.accent}; image: url("{PICTURES}/check.png"); }}
    QCheckBox:focus {{ color: {t.accent}; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; }}
    QScrollBar::handle:vertical {{ background: {t.edge}; border-radius: 5px; min-height: 30px; }}
    QScrollBar:horizontal {{ background: transparent; height: 6px; }}
    QScrollBar::handle:horizontal {{ background: {t.edge}; border-radius: 3px; min-width: 30px; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; width: 0; background: transparent; }}
    QMenu {{ background: {t.raised}; border: 1px solid {t.edge}; padding: 6px; }}
    QMenu::item {{ padding: 7px 28px 7px 14px; border-radius: 6px; }}
    QMenu::item:default {{ color: {t.danger}; font-weight: 400; }}
    QMenu::item:selected {{ background: {t.accent}; color: {t.on_accent}; }}
    QMenu::item:default:selected {{ background: {t.danger}; color: #FFFFFF; }}
    QMenu::item:disabled {{ color: {t.edge}; background: transparent; }}
    QMenu::separator {{ height: 1px; background: {t.line}; margin: 6px 8px; }}
    QToolTip {{ background: {t.raised}; color: {t.text}; border: 1px solid {t.edge}; padding: 6px; }}
    """  # noqa: E501 - style rules read better on one line each
