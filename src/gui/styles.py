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

LIGHT_THEME = {
    "bg_primary": "#ffffff",
    "bg_secondary": "#f5f5f5",
    "bg_tertiary": "#e8e8e8",
    "bg_overlay": "rgba(255, 255, 255, 0.90)",
    "text_primary": "#1a1a2e",
    "text_secondary": "#666666",
    "accent": "#e94560",
    "accent_hover": "#c0392b",
    "success": "#27ae60",
    "warning": "#f39c12",
    "error": "#e74c3c",
    "border": "#dddddd",
    "highlight": "rgba(233, 69, 96, 0.15)",
}

# Fonts
FONT_FAMILY = "Microsoft YaHei, Segoe UI, sans-serif"
FONT_MONO = "Cascadia Code, Consolas, monospace"


def get_theme(is_dark: bool = True) -> dict:
    """Get the current theme colors."""
    return DARK_THEME if is_dark else LIGHT_THEME


def get_main_stylesheet(is_dark: bool = True) -> str:
    """Get the main application QSS stylesheet."""
    t = DARK_THEME if is_dark else LIGHT_THEME

    return f"""
    QMainWindow {{
        background-color: {t["bg_primary"]};
        color: {t["text_primary"]};
    }}

    /* Only apply font to text-capable widgets */
    QMainWindow, QDialog, QLabel, QPushButton, QLineEdit,
    QTextEdit, QPlainTextEdit, QComboBox, QCheckBox, QRadioButton,
    QGroupBox, QTabBar::tab, QHeaderView::section,
    QMenu, QMenuBar, QToolTip, QStatusBar {{
        font-family: "{FONT_FAMILY}";
        font-size: 14px;
    }}

    QPushButton {{
        background-color: {t["accent"]};
        color: white;
        border: none;
        border-radius: 6px;
        padding: 10px 22px;
        font-weight: bold;
        font-size: 14px;
    }}

    QPushButton:hover {{
        background-color: {t["accent_hover"]};
    }}

    QPushButton:pressed {{
        background-color: {t["accent"]};
    }}

    QPushButton:disabled {{
        background-color: {t["bg_tertiary"]};
        color: {t["text_secondary"]};
    }}

    QPushButton#secondary {{
        background-color: transparent;
        color: {t["text_primary"]};
        border: 1px solid {t["border"]};
    }}

    QPushButton#secondary:hover {{
        background-color: {t["bg_secondary"]};
    }}

    QPushButton#startBtn {{
        background-color: {t["accent"]};
        color: white;
        border: none;
        border-radius: 10px;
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
        border-radius: 8px;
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
        border-radius: 10px;
        padding: 8px;
        font-size: 16px;
        min-width: 40px;
        min-height: 40px;
    }}

    QPushButton#toggleBtn:checked {{
        border-color: {t["accent"]};
        background-color: {t["bg_tertiary"]};
    }}

    QPushButton#toolbarBtn {{
        background-color: transparent;
        color: {t["text_secondary"]};
        border: 1px solid {t["border"]};
        border-radius: 4px;
        padding: 4px 8px;
        font-size: 12px;
    }}

    QPushButton#toolbarBtn:hover {{
        background-color: {t["bg_secondary"]};
        color: {t["text_primary"]};
    }}

    QComboBox#toolbarCombo {{
        background-color: {t["bg_secondary"]};
        color: {t["text_primary"]};
        border: 1px solid {t["border"]};
        border-radius: 4px;
        padding: 3px 8px;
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
        border-radius: 4px;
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
        border-radius: 3px;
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
        padding: 4px 8px;
        border-radius: 4px;
    }}

    QGroupBox {{
        border: 1px solid {t["border"]};
        border-radius: 6px;
        margin-top: 12px;
        padding-top: 16px;
    }}

    QGroupBox::title {{
        subcontrol-origin: margin;
        left: 12px;
        padding: 0 6px;
        color: {t["text_primary"]};
    }}

    QLineEdit {{
        background-color: {t["bg_secondary"]};
        color: {t["text_primary"]};
        border: 1px solid {t["border"]};
        border-radius: 4px;
        padding: 6px 12px;
    }}

    QLineEdit:focus {{
        border-color: {t["accent"]};
    }}
    """
