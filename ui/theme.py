"""Scandinavian Light/Dark design system and Normal/Stor-tekst scaling for EnkelPC."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ThemePalette:
    bg_canvas: str
    bg_sidebar: str
    bg_card: str
    bg_subtle: str
    bg_input: str
    border: str
    border_strong: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_soft: str
    accent_text: str
    warn_bg: str
    warn_border: str
    warn_text: str
    danger_bg: str
    danger_border: str
    danger_text: str
    safe_bg: str
    safe_border: str
    safe_text: str
    safe_btn: str
    safe_btn_hover: str


LIGHT_PALETTE = ThemePalette(
    bg_canvas="#F5F7FA",
    bg_sidebar="#EBF0F6",
    bg_card="#FFFFFF",
    bg_subtle="#F1F5F9",
    bg_input="#FFFFFF",
    border="#DCE3EC",
    border_strong="#B8C5D6",
    text_primary="#0F172A",
    text_secondary="#334155",
    text_muted="#64748B",
    accent="#1D4ED8",
    accent_hover="#1E40AF",
    accent_soft="#DBEAFE",
    accent_text="#FFFFFF",
    warn_bg="#FEF3C7",
    warn_border="#D97706",
    warn_text="#78350F",
    danger_bg="#FEF2F2",
    danger_border="#DC2626",
    danger_text="#7F1D1D",
    safe_bg="#ECFDF5",
    safe_border="#059669",
    safe_text="#064E3B",
    safe_btn="#059669",
    safe_btn_hover="#047857",
)

DARK_PALETTE = ThemePalette(
    bg_canvas="#0F172A",
    bg_sidebar="#162032",
    bg_card="#1E293B",
    bg_subtle="#263348",
    bg_input="#0F172A",
    border="#334155",
    border_strong="#475569",
    text_primary="#F8FAFC",
    text_secondary="#CBD5E1",
    text_muted="#94A3B8",
    accent="#3B82F6",
    accent_hover="#2563EB",
    accent_soft="#1E3A5F",
    accent_text="#FFFFFF",
    warn_bg="#422006",
    warn_border="#F59E0B",
    warn_text="#FEF3C7",
    danger_bg="#450A0A",
    danger_border="#EF4444",
    danger_text="#FEE2E2",
    safe_bg="#064E3B",
    safe_border="#10B981",
    safe_text="#D1FAE5",
    safe_btn="#10B981",
    safe_btn_hover="#059669",
)


def get_palette(theme: str) -> ThemePalette:
    return DARK_PALETTE if theme == "dark" else LIGHT_PALETTE


def get_base_font_px(large_text: bool = False) -> int:
    """Return the base font size in pixels for Normal or Stor tekst."""
    return 19 if large_text else 14


def build_stylesheet(theme: str = "light", large_text: bool = False, simple_mode: bool | None = None) -> str:
    """Build the full Qt stylesheet for Light/Dark theme and Normal/Stor tekst scaling."""
    if simple_mode is not None:
        large_text = bool(simple_mode)
    p = get_palette(theme)
    base_px = get_base_font_px(large_text)
    small_px = 16 if large_text else 12
    title_px = 26 if large_text else 20
    section_px = 20 if large_text else 15
    brand_px = 24 if large_text else 20
    btn_pad_v = 10 if large_text else 7
    btn_pad_h = 16 if large_text else 13
    input_pad_v = 11 if large_text else 9

    return f"""
    QMainWindow, QDialog, QWidget#CentralRoot {{
        background-color: {p.bg_canvas};
        color: {p.text_primary};
        font-family: "Segoe UI", "Noto Sans", "DejaVu Sans", sans-serif;
        font-size: {base_px}px;
    }}

    QWidget {{
        color: {p.text_primary};
        font-family: "Segoe UI", "Noto Sans", "DejaVu Sans", sans-serif;
        font-size: {base_px}px;
    }}

    QScrollArea {{
        border: none;
        background-color: transparent;
    }}
    QScrollArea > QWidget > QWidget {{
        background-color: transparent;
    }}

    QFrame#Sidebar {{
        background-color: {p.bg_sidebar};
        border-right: 1px solid {p.border};
    }}

    QLabel#BrandTitle {{
        font-size: {brand_px}px;
        font-weight: 700;
        color: {p.text_primary};
    }}

    QLabel#BrandSubtitle {{
        font-size: {small_px}px;
        color: {p.text_muted};
    }}

    QLabel#PageTitle {{
        font-size: {title_px}px;
        font-weight: 700;
        color: {p.text_primary};
    }}

    QLabel#SectionTitle {{
        font-size: {section_px}px;
        font-weight: 700;
        color: {p.text_primary};
    }}

    QLabel#MutedText {{
        font-size: {small_px}px;
        color: {p.text_muted};
    }}

    QLabel#SecondaryText {{
        color: {p.text_secondary};
    }}

    QPushButton#NavButton {{
        text-align: left;
        padding: {btn_pad_v}px {btn_pad_h}px;
        border-radius: 10px;
        border: none;
        background-color: transparent;
        color: {p.text_secondary};
        font-weight: 600;
    }}
    QPushButton#NavButton:hover {{
        background-color: {p.bg_card};
        color: {p.text_primary};
    }}
    QPushButton#NavButton[active="true"] {{
        background-color: {p.accent};
        color: {p.accent_text};
    }}

    QPushButton#SimpleModeToggle {{
        text-align: center;
        padding: {btn_pad_v}px 12px;
        border-radius: 12px;
        border: 2px solid {p.border_strong};
        background-color: {p.bg_card};
        color: {p.text_primary};
        font-weight: 700;
    }}
    QPushButton#SimpleModeToggle[active="true"] {{
        background-color: {p.safe_btn};
        border-color: {p.safe_btn};
        color: #FFFFFF;
    }}

    QFrame#Card {{
        background-color: {p.bg_card};
        border: 1px solid {p.border};
        border-radius: 14px;
    }}

    QFrame#RoutineCard {{
        background-color: {p.bg_card};
        border: 1px solid {p.border};
        border-radius: 14px;
    }}
    QFrame#RoutineCard:hover {{
        border: 1px solid {p.accent};
    }}

    QFrame#WarnCard {{
        background-color: {p.warn_bg};
        border: 2px solid {p.warn_border};
        border-radius: 14px;
    }}
    QFrame#WarnCard QLabel {{
        color: {p.warn_text};
    }}

    QFrame#DangerCard {{
        background-color: {p.danger_bg};
        border: 2px solid {p.danger_border};
        border-radius: 14px;
    }}
    QFrame#DangerCard QLabel {{
        color: {p.danger_text};
    }}

    QFrame#PulseCard {{
        background-color: {p.accent_soft};
        border: 3px solid {p.accent};
        border-radius: 14px;
    }}
    QLabel#ReplyMeta {{
        color: {p.text_secondary};
        font-weight: 600;
        background: transparent;
    }}

    QFrame#DangerReplyCard {{
        background-color: {p.bg_card};
        border: 2px solid {p.danger_border};
        border-radius: 14px;
    }}
    QFrame QLabel#RiskBannerDanger, QLabel#RiskBannerDanger {{
        background-color: #B91C1C;
        color: #FFFFFF;
        font-weight: 800;
        border: 2px solid #7F1D1D;
        border-radius: 10px;
        padding: 12px 16px;
    }}
    QFrame QLabel#RiskBannerWarning, QLabel#RiskBannerWarning {{
        background-color: #FBBF24;
        color: #1F1300;
        font-weight: 800;
        border: 2px solid #B45309;
        border-radius: 10px;
        padding: 12px 16px;
    }}

    QFrame#ComposerCard {{
        background-color: {p.bg_card};
        border: 1px solid {p.border_strong};
        border-radius: 16px;
    }}
    QWidget#ChatCanvas, QScrollArea#ChatScroll, QWidget#ChatRow {{
        background: transparent;
    }}
    QLabel#ChatWelcome {{
        color: {p.text_muted};
        font-size: {section_px}px;
        padding: 40px 24px;
        background: transparent;
    }}
    QFrame#UserBubble {{
        background-color: {p.accent_soft};
        border: 1px solid {p.accent_soft};
        border-radius: 16px;
    }}
    QFrame#BotCard {{
        background-color: {p.bg_card};
        border: 1px solid {p.border};
        border-radius: 14px;
    }}
    QFrame#BotCardLatest {{
        background-color: {p.bg_card};
        border: 2px solid {p.accent};
        border-radius: 14px;
    }}
    QFrame#BotCardPulse {{
        background-color: {p.accent_soft};
        border: 3px solid {p.accent};
        border-radius: 14px;
    }}
    QFrame#WarnReplyCard {{
        background-color: {p.bg_card};
        border: 2px solid {p.warn_border};
        border-radius: 14px;
    }}
    QFrame#ThinkingBubble {{
        background-color: {p.bg_subtle};
        border: 1px dashed {p.border_strong};
        border-radius: 14px;
    }}
    QLabel#ThinkingText {{
        color: {p.text_secondary};
        font-style: italic;
        font-weight: 600;
        background: transparent;
    }}
    QFrame QLabel#BubbleMeta {{
        color: {p.text_muted};
        font-size: {small_px}px;
        font-weight: 600;
        background: transparent;
    }}
    QFrame QLabel#BubbleBody {{
        color: {p.text_primary};
        background: transparent;
    }}
    QFrame#WarnCard QLabel#BubbleBody {{
        color: {p.warn_text};
    }}
    QFrame QLabel#LatestBadge {{
        background-color: {p.accent};
        color: #FFFFFF;
        font-size: {small_px}px;
        font-weight: 700;
        border-radius: 9px;
        padding: 2px 10px;
    }}
    QScrollArea#ChatScroll QScrollBar:vertical {{
        background: transparent;
        width: 10px;
        margin: 2px 0px 2px 0px;
    }}
    QScrollArea#ChatScroll QScrollBar::handle:vertical {{
        background: {p.border_strong};
        border-radius: 5px;
        min-height: 36px;
    }}
    QScrollArea#ChatScroll QScrollBar::add-line:vertical, QScrollArea#ChatScroll QScrollBar::sub-line:vertical {{
        height: 0px;
    }}
    QScrollArea#ChatScroll QScrollBar::add-page:vertical, QScrollArea#ChatScroll QScrollBar::sub-page:vertical {{
        background: transparent;
    }}
    QFrame#PinPill {{
        background-color: {p.bg_subtle};
        border: 1px solid {p.border};
        border-radius: 12px;
    }}
    QPushButton#QuietButton {{
        background: transparent;
        border: 1px solid transparent;
        color: {p.text_muted};
        padding: 4px 10px;
        border-radius: 8px;
    }}
    QPushButton#QuietButton:hover {{
        background-color: {p.bg_subtle};
        color: {p.text_primary};
        border: 1px solid {p.border};
    }}

    QFrame#SafeCard {{
        background-color: {p.safe_bg};
        border: 2px solid {p.safe_border};
        border-radius: 14px;
    }}
    QFrame#SafeCard QLabel {{
        color: {p.safe_text};
    }}

    QPushButton#PrimaryButton {{
        background-color: {p.accent};
        color: {p.accent_text};
        border: none;
        border-radius: 10px;
        padding: {btn_pad_v}px {btn_pad_h}px;
        font-weight: 700;
    }}
    QPushButton#PrimaryButton:hover {{
        background-color: {p.accent_hover};
    }}

QPushButton#VoiceRecordButton {{
        background-color: #DC2626;
        color: #FFFFFF;
        border: none;
        border-radius: 10px;
        padding: {btn_pad_v}px {btn_pad_h}px;
        font-weight: 700;
    }}
    QPushButton#VoiceRecordButton:hover {{
        background-color: #B91C1C;
    }}

    QPushButton#ChipButton[danger="true"] {{
        background-color: #DC2626;
        border-color: #DC2626;
        color: #FFFFFF;
    }}
    QPushButton#ChipButton[danger="true"]:hover {{
        background-color: #B91C1C;
        border-color: #B91C1C;
        color: #FFFFFF;
    }}

    QLabel#VoiceStatusHint {{
        color: {p.text_secondary};
        background-color: {p.bg_subtle};
        border: 1px solid {p.border};
        border-radius: 10px;
        padding: 7px 12px;
        font-size: {small_px + 1}px;
        font-weight: 600;
    }}
    QLabel#VoiceStatusHint[state="recording"] {{
        background-color: {p.danger_bg};
        border-color: {p.danger_border};
        color: {p.danger_text};
    }}
    QLabel#VoiceStatusHint[state="error"] {{
        background-color: {p.warn_bg};
        border-color: {p.warn_border};
        color: {p.warn_text};
    }}

    QPushButton#SafeButton {{
        background-color: {p.safe_btn};
        color: #FFFFFF;
        border: none;
        border-radius: 10px;
        padding: {btn_pad_v}px {btn_pad_h}px;
        font-weight: 700;
    }}
    QPushButton#SafeButton:hover {{
        background-color: {p.safe_btn_hover};
    }}

    QPushButton#SecondaryButton {{
        background-color: {p.bg_subtle};
        color: {p.text_primary};
        border: 1px solid {p.border_strong};
        border-radius: 10px;
        padding: {btn_pad_v - 2}px {btn_pad_h - 2}px;
        font-weight: 600;
    }}
    QPushButton#SecondaryButton:hover {{
        border-color: {p.accent};
        background-color: {p.accent_soft};
    }}

    QPushButton#ChipButton {{
        background-color: {p.bg_subtle};
        color: {p.text_secondary};
        border: 1px solid {p.border};
        border-radius: 16px;
        padding: 6px 14px;
        font-size: {small_px + 1}px;
        font-weight: 600;
    }}
    QPushButton#ChipButton:hover {{
        background-color: {p.accent_soft};
        border-color: {p.accent};
        color: {p.text_primary};
    }}
    QPushButton#ChipButton[active="true"] {{
        background-color: {p.accent};
        border-color: {p.accent};
        color: {p.accent_text};
    }}

    QPushButton#StatusPill {{
        background-color: {p.bg_card};
        color: {p.text_primary};
        border: 1px solid {p.border};
        border-radius: 12px;
        padding: 8px 12px;
        font-size: {small_px + 1}px;
        font-weight: 600;
        text-align: left;
    }}
    QPushButton#StatusPill:hover {{
        border-color: {p.accent};
    }}

    QPushButton#IconButton {{
        background-color: transparent;
        color: {p.text_muted};
        border: 1px solid transparent;
        border-radius: 8px;
        padding: 4px 8px;
        font-size: {small_px + 1}px;
    }}
    QPushButton#IconButton:hover {{
        background-color: {p.bg_subtle};
        border-color: {p.border};
        color: {p.text_primary};
    }}

    QLineEdit, QPlainTextEdit, QTextEdit, QComboBox {{
        background-color: {p.bg_input};
        color: {p.text_primary};
        border: 1px solid {p.border_strong};
        border-radius: 10px;
        padding: {input_pad_v}px 12px;
    }}
    QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{
        border: 2px solid {p.accent};
    }}

    QComboBox QAbstractItemView {{
        background-color: {p.bg_card};
        color: {p.text_primary};
        selection-background-color: {p.accent};
        selection-color: #FFFFFF;
    }}

    QFrame#PhotoCard {{
        background-color: {p.bg_subtle};
        border: 1px solid {p.border};
        border-radius: 12px;
    }}
    QFrame#PhotoCard:hover {{
        border-color: {p.accent};
    }}
    QPushButton#PhotoThumbBtn {{
        background-color: {p.bg_card};
        color: {p.text_muted};
        border: 1px solid {p.border};
        border-radius: 8px;
        padding: 4px;
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QPushButton#PhotoThumbBtn:hover {{
        border-color: {p.accent};
        background-color: {p.accent_soft};
    }}
    QLabel#PhotoNameLabel {{
        color: {p.text_primary};
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QLabel#PhotoDateLabel {{
        color: {p.text_muted};
        font-size: {max(11, small_px - 1)}px;
    }}
    QPushButton#PhotoFolderBtn {{
        background-color: transparent;
        color: {p.accent};
        border: none;
        padding: 2px 0px;
        font-size: {max(11, small_px - 1)}px;
        font-weight: 600;
        text-align: left;
    }}
    QPushButton#PhotoFolderBtn:hover {{
        text-decoration: underline;
    }}

    QProgressBar {{
        background-color: {p.bg_subtle};
        border: 1px solid {p.border};
        border-radius: 8px;
        height: 0px;
    }}
    """
