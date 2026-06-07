"""PyQt6 GUI styles and themes."""

# Color palettes
DARK_THEME = {
    "bg_primary": "#1a1a2e",
    "bg_secondary": "#1e2a4a",
    "bg_tertiary": "#0f3460",
    "bg_overlay": "rgba(20, 20, 40, 0.92)",
    "text_primary": "#f0f0f5",
    "text_secondary": "#c8c8d4",
    "accent": "#e94560",
    "accent_hover": "#ff6b81",
    "success": "#2ed573",
    "warning": "#ffa502",
    "error": "#ff4757",
    "border": "#3a3a5a",
    "highlight": "rgba(233, 69, 96, 0.3)",
}

# Warm "milky cream" healing palette — soft, low-contrast, easy on the eyes.
# Inspired by calm productivity apps (Sider / Tybeless): cream surfaces, a gentle
# sage-green accent, muted status colors and generous rounded corners.
LIGHT_THEME = {
    "bg_primary": "#F3ECDE",      # warm cream window (a touch deeper so white cards pop)
    "bg_secondary": "#FFFFFF",     # cards / input fields (clean white)
    "bg_tertiary": "#ECE3D3",      # deeper cream (hover / disabled / grooves)
    "bg_overlay": "rgba(249, 245, 237, 0.93)",
    "text_primary": "#544C40",     # warm dark taupe (soft, not pure black)
    "text_secondary": "#988E7E",   # muted taupe-grey
    "accent": "#8AA6B8",           # misty blue (calm, healing)
    "accent_hover": "#74909F",     # deeper misty blue on hover
    "success": "#8FBF9F",          # gentle green
    "warning": "#E2B469",          # warm amber
    "error": "#D98C83",            # muted coral (never harsh red)
    "border": "#E7DCC9",           # warm hairline border
    "highlight": "rgba(138, 166, 184, 0.22)",  # misty-blue tint for correction flash
}

# Fonts — list per-OS preferred families; Qt picks the first that exists.
# PingFang SC / Hiragino (macOS), Microsoft YaHei (Windows), Noto (Linux).
FONT_FAMILY = '"PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Segoe UI", "Noto Sans CJK SC", sans-serif'
FONT_MONO = '"SF Mono", "Menlo", "Cascadia Code", "Consolas", monospace'


def get_theme(is_dark: bool = True) -> dict:
    """Get the current theme colors."""
    return DARK_THEME if is_dark else LIGHT_THEME


def make_card(is_dark: bool = False):
    """Create an empty rounded 'card' QFrame with a soft drop shadow.

    Used to group the toolbar / actions / subtitle areas into distinct
    panels (Sider / Tybeless style). Returns the QFrame; add a layout to it.
    """
    from PyQt6.QtWidgets import QFrame, QGraphicsDropShadowEffect
    from PyQt6.QtGui import QColor

    card = QFrame()
    card.setObjectName("card")
    shadow = QGraphicsDropShadowEffect(card)
    shadow.setBlurRadius(20)
    shadow.setXOffset(0)
    shadow.setYOffset(3)
    # Soft, low-opacity shadow — barely-there lift, not a hard drop.
    shadow.setColor(QColor(0, 0, 0, 90 if is_dark else 30))
    card.setGraphicsEffect(shadow)
    return card


def get_main_stylesheet(is_dark: bool = True) -> str:
    """Get the main application QSS stylesheet."""
    t = DARK_THEME if is_dark else LIGHT_THEME

    return f"""
    QMainWindow {{
        background-color: {t["bg_primary"]};
        color: {t["text_primary"]};
    }}

    /* Rounded panel that groups a section of the UI (toolbar / actions / subtitle) */
    QFrame#card {{
        background-color: {t["bg_secondary"]};
        border: 1px solid {t["border"]};
        border-radius: 18px;
    }}

    /* Only apply font to text-capable widgets */
    QMainWindow, QDialog, QLabel, QPushButton, QLineEdit,
    QTextEdit, QPlainTextEdit, QComboBox, QCheckBox, QRadioButton,
    QGroupBox, QTabBar::tab, QHeaderView::section,
    QMenu, QMenuBar, QToolTip, QStatusBar {{
        font-family: {FONT_FAMILY};
        font-size: 14px;
    }}

    QPushButton {{
        background-color: {t["accent"]};
        color: white;
        border: none;
        border-radius: 12px;
        padding: 10px 22px;
        font-weight: bold;
        font-size: 14px;
    }}

    QPushButton:hover {{
        background-color: {t["accent_hover"]};
    }}

    QPushButton:pressed {{
        background-color: {t["accent_hover"]};
    }}

    QPushButton:disabled {{
        background-color: {t["bg_tertiary"]};
        color: {t["text_secondary"]};
    }}

    QPushButton#secondary {{
        background-color: {t["bg_secondary"]};
        color: {t["text_primary"]};
        border: 1px solid {t["border"]};
        border-radius: 12px;
    }}

    QPushButton#secondary:hover {{
        background-color: {t["bg_tertiary"]};
    }}

    QPushButton#startBtn {{
        background-color: {t["accent"]};
        color: white;
        border: none;
        border-radius: 18px;
        padding: 14px 48px;
        font-size: 18px;
        font-weight: bold;
        min-width: 160px;
    }}

    QPushButton#startBtn:hover {{
        background-color: {t["accent_hover"]};
    }}

    QPushButton#startBtn:disabled {{
        background-color: {t["bg_tertiary"]};
        color: {t["text_secondary"]};
    }}

    QPushButton#danger {{
        background-color: transparent;
        color: {t["error"]};
        border: 1px solid {t["error"]};
        border-radius: 14px;
        padding: 8px 18px;
        font-weight: bold;
    }}

    QPushButton#danger:hover {{
        background-color: {t["error"]};
        color: white;
    }}

    QPushButton#toggleBtn {{
        background-color: {t["bg_secondary"]};
        color: {t["text_primary"]};
        border: 2px solid {t["border"]};
        border-radius: 16px;
        padding: 8px;
        font-size: 16px;
        min-width: 42px;
        min-height: 42px;
    }}

    QPushButton#toggleBtn:hover {{
        border-color: {t["accent_hover"]};
    }}

    QPushButton#toggleBtn:checked {{
        border-color: {t["accent"]};
        background-color: {t["highlight"]};
    }}

    QPushButton#toolbarBtn {{
        background-color: {t["bg_primary"]};
        color: {t["text_secondary"]};
        border: 1px solid {t["border"]};
        border-radius: 10px;
        padding: 5px 10px;
        font-size: 12px;
    }}

    QPushButton#toolbarBtn:hover {{
        background-color: {t["bg_tertiary"]};
        color: {t["text_primary"]};
    }}

    QComboBox#toolbarCombo {{
        background-color: {t["bg_primary"]};
        color: {t["text_primary"]};
        border: 1px solid {t["border"]};
        border-radius: 10px;
        padding: 4px 10px;
        font-size: 12px;
    }}

    QComboBox#toolbarCombo::drop-down {{
        border: none;
        width: 16px;
    }}

    QComboBox {{
        background-color: {t["bg_secondary"]};
        color: {t["text_primary"]};
        border: 1px solid {t["border"]};
        border-radius: 10px;
        padding: 6px 12px;
    }}

    QComboBox::drop-down {{
        border: none;
    }}

    QComboBox QAbstractItemView {{
        background-color: {t["bg_secondary"]};
        color: {t["text_primary"]};
        selection-background-color: {t["accent"]};
    }}

    QLabel {{
        color: {t["text_primary"]};
    }}

    QCheckBox {{
        color: {t["text_primary"]};
    }}

    QCheckBox::indicator {{
        width: 18px;
        height: 18px;
        border: 2px solid {t["border"]};
        border-radius: 6px;
    }}

    QCheckBox::indicator:checked {{
        background-color: {t["accent"]};
        border-color: {t["accent"]};
    }}

    QSlider::groove:horizontal {{
        height: 6px;
        background: {t["bg_tertiary"]};
        border-radius: 3px;
    }}

    QSlider::handle:horizontal {{
        width: 16px;
        height: 16px;
        margin: -5px 0;
        background: {t["accent"]};
        border-radius: 8px;
    }}

    QScrollBar:vertical {{
        width: 10px;
        background: transparent;
    }}

    QScrollBar::handle:vertical {{
        background: {t["bg_tertiary"]};
        border-radius: 5px;
        min-height: 30px;
    }}

    QScrollBar::add-line:vertical,
    QScrollBar::sub-line:vertical {{
        height: 0px;
    }}

    QToolTip {{
        background-color: {t["bg_secondary"]};
        color: {t["text_primary"]};
        border: 1px solid {t["border"]};
        padding: 6px 10px;
        border-radius: 10px;
    }}

    QGroupBox {{
        border: 1px solid {t["border"]};
        border-radius: 14px;
        margin-top: 12px;
        padding-top: 16px;
    }}

    QGroupBox::title {{
        subcontrol-origin: margin;
        left: 14px;
        padding: 0 6px;
        color: {t["text_primary"]};
    }}

    QLineEdit {{
        background-color: {t["bg_secondary"]};
        color: {t["text_primary"]};
        border: 1px solid {t["border"]};
        border-radius: 10px;
        padding: 8px 12px;
    }}

    QLineEdit:focus {{
        border-color: {t["accent"]};
    }}
    """
