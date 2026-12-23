"""Headless screenshot renderer for EnkelPC views at 1280x820 (uses a temporary pinned-shortcuts file)."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ["ENKELPC_MOCK"] = "1"
os.environ["GEMINI_API_KEY"] = ""

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import config.settings as settings
from PySide6.QtGui import QCursor, QPixmap, QColor
from PySide6.QtWidgets import QApplication

from platform_layer.mock_backend import MockBackend
from ui.main_window import MainWindow


def flush(app: QApplication, win: MainWindow) -> None:
    win.wait_for_workers(timeout_ms=3000)
    for _ in range(12):
        app.processEvents()


def main() -> int:
    out_dir = PROJECT_ROOT / "screenshots"
    out_dir.mkdir(parents=True, exist_ok=True)

    app = QApplication(sys.argv)
    app.setApplicationName("EnkelPC")
    QCursor.setPos(0, 0)

    tmp_dir = tempfile.TemporaryDirectory()
    settings.PINNED_SHORTCUTS_PATH = Path(tmp_dir.name) / "pinned_shortcuts.json"

    backend = MockBackend()
    win = MainWindow(backend=backend)
    win.resize(1280, 820)
    win.show()
    flush(app, win)

    # 1. Home clean default state (no reply, no pins: just a quiet hint)
    win._update_prefs({"theme": "light", "large_text": False})
    win.switch_tab(0)
    win.home_view.clear_conversation()
    win.home_view.set_pinned([])
    flush(app, win)
    win.grab().save(str(out_dir / "01_home_standard_light.png"))

    # 1b. Home with a reply, the «Fest på Hjem» button, and two pinned items
    win.handle_user_command("Sjekk Wi-Fi")
    win._pin_query("Sjekk Wi-Fi")
    win._pin_query("Hvor er bildene mine?")
    win.handle_user_command("Sjekk skriveren")
    flush(app, win)
    win.grab().save(str(out_dir / "01b_home_reply_and_pinned.png"))

    # 1c. Home screen-explanation consent card (mock screenshot, nothing is sent)
    win.home_view.clear_conversation()
    fake = QPixmap(1280, 720)
    fake.fill(QColor("#3B82F6"))
    win.home_view.show_screen_preview(fake)
    flush(app, win)
    win.grab().save(str(out_dir / "01c_home_screen_preview.png"))
    from ai.screen_risk import parse_screen_risk
    sev, cleaned = parse_screen_risk(
        "RISIKO: SVINDEL\n**Ikke klikk** på annonsen, og ikke oppgi BankID eller kortinfo. Lukk fanen trygt.\n\n"
        "Annonsen på Facebook lover at 2 500 kr blir til 53 500 kr etter et «lekket Elon Musk-intervju». Dette er kjendissvindel."
    )
    win.home_view._screen_card.setVisible(False)
    win.home_view.append_message("EnkelPC", cleaned, pinnable=False, risk=sev)
    app.processEvents()
    win.grab().save(str(out_dir / "01d_home_scam_warning.png"))
    win.home_view.hide_screen_preview()

    # 1e. Multi-turn chat thread (Light + Dark): earlier turns above, latest reply marked «Siste svar»
    def build_chat() -> None:
        hv = win.home_view
        hv.clear_conversation()
        win._clear_conversation_memory()
        hv.append_message("Du", "kan jeg koble til webcam på pc?")
        win._say(
            "Ja! De fleste webkameraer kobles rett til PC-en med en **USB-ledning**.\n\n"
            "1. Sett ledningen i en ledig USB-port.\n"
            "2. Vent noen sekunder mens Windows gjør kameraet klart.\n"
            "3. Åpne appen **Kamera** for å teste."
        )
        hv.append_message("Du", "hvor plugger jeg det inn?")
        hv.show_pending()
        win._say(
            "På din HP OMEN finner du **USB-porter foran på kabinettet** (øverst) og flere **bak på PC-en**.\n\n"
            "- Bruk gjerne en port foran – den er lettest å nå.\n"
            "- Den rektangulære pluggen (USB-A) passer bare én vei; snu den hvis den ikke går inn."
        )
        hv._end_pulse()

    win._update_prefs({"theme": "light", "large_text": False})
    win.switch_tab(0)
    build_chat()
    flush(app, win)
    win.grab().save(str(out_dir / "07_home_chat_light.png"))
    win._update_prefs({"theme": "dark", "large_text": False})
    flush(app, win)
    win.grab().save(str(out_dir / "08_home_chat_dark.png"))
    win._update_prefs({"theme": "light", "large_text": True})
    flush(app, win)
    win.grab().save(str(out_dir / "09_home_chat_stor_tekst.png"))
    win._update_prefs({"theme": "light", "large_text": False})
    win.home_view.clear_conversation()

    # 2. Home Stor tekst (145% larger text, clean layout)
    win._update_prefs({"theme": "light", "large_text": True})
    win.switch_tab(0)
    flush(app, win)
    win.grab().save(str(out_dir / "02_home_stor_tekst.png"))

    # 3. Home Dark Mode
    win._update_prefs({"theme": "dark", "large_text": False})
    win.switch_tab(0)
    flush(app, win)
    win.grab().save(str(out_dir / "03_home_dark_mode.png"))

    # 4. Safety View (Posten scam check + safe official-site card)
    win._update_prefs({"theme": "light", "large_text": False})
    win.switch_tab(1)
    sample_sms = "Posten: Pakken din er stoppet i tollen. Betal 29 kr på https://posten-no.help/betal innen 24 timer."
    win.safety_view.set_pasted_text(sample_sms)
    win.run_safety_text_check(sample_sms)
    flush(app, win)
    win.grab().save(str(out_dir / "04_safety_view.png"))

    # 5. Files View (all 3 drives + scope dropdown + rendered Markdown AI explanation)
    win.switch_tab(2)
    flush(app, win)
    sample_md = (
        "### Sammendrag av strømregningen\n\n"
        "Dette er en vanlig **strømregning fra Lyse Energi AS** for desember 2026.\n\n"
        "- **Beløp å betale:** 1 482,00 kr\n"
        "- **Forfallsdato:** 28.12.2026\n"
        "- **AvtaleGiro:** Beløpet trekkes automatisk hvis du allerede har AvtaleGiro\n\n"
        "---\n"
        "Du trenger ikke å betale manuelt dersom du har aktiv AvtaleGiro i nettbanken."
    )
    win.files_view.show_ai_explanation("Strømregning_Desember_2026.pdf", sample_md)
    flush(app, win)
    win.grab().save(str(out_dir / "05_files_view.png"))

    # 6. Settings View (with Stor tekst checkbox)
    win.switch_tab(3)
    flush(app, win)
    win.grab().save(str(out_dir / "06_settings_view.png"))

    win._update_prefs({"theme": "light", "large_text": False})
    win.close()
    tmp_dir.cleanup()
    print("Captured 11 screenshots in", out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
