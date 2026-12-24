"""Comprehensive automated test suite for EnkelPC."""

from __future__ import annotations

import ast
import json
import os
import socket
import tempfile
import pathlib
import unittest
import urllib.request
import zipfile
from pathlib import Path
from unittest import mock

from actions.base import ActionContext
from actions.file_explainer import MAX_EXCERPT_CHARS, inspect_file_for_explanation
from actions.registry import ActionRegistry
from actions.routines import run_safe_routine
from ai.local_router import is_explain_screen_request, route_command_locally
from config.settings import (
    MAX_PINNED_SHORTCUTS,
    PROJECT_ROOT,
    is_query_pinned,
    load_pinned_shortcuts,
    make_pin_label,
    pin_shortcut,
    save_pinned_shortcuts,
    unpin_shortcut,
    load_catalog,
    load_routines,
    load_user_prefs,
    save_routines,
    save_user_prefs,
    validate_routine,
)
from platform_layer.mock_backend import MockBackend
from platform_layer.windows_backend import (
    parse_netsh_interfaces,
    parse_netsh_networks,
    parse_netsh_profiles,
)
from safety.link_inspector import inspect_text_or_link, resolve_safe_official_site
from safety.remote_access_guard import check_remote_access_target, is_blocked_remote_access
from ui.markdown_utils import markdown_to_html
from ui.theme import DARK_PALETTE, LIGHT_PALETTE


def _create_minimal_pdf_with_text(path: Path, text: str) -> None:
    """Create a real, valid single-page PDF containing readable text using standard Type1 Helvetica."""
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET".encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(stream)} >> stream\n".encode("ascii")
        + stream
        + b"\nendstream endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    path.write_bytes(bytes(out))


def _create_empty_scanned_pdf(path: Path) -> None:
    """Create a valid PDF with a blank page (simulating a scanned image-only PDF with no text)."""
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    with path.open("wb") as fh:
        writer.write(fh)


def _create_minimal_docx(path: Path, paragraphs: list[str]) -> None:
    """Create a minimal valid .docx archive with word/document.xml."""
    p_xml = "".join(
        f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{p_xml}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", doc_xml)


class RemoteAccessGuardTests(unittest.TestCase):
    def test_blocks_remote_access_apps_and_subdomains(self) -> None:
        blocked_targets = [
            "anydesk",
            "teamviewer",
            "https://anydesk.com",
            "https://download.anydesk.com/win",
            "https://get.teamviewer.com/abc",
            "logmein.com",
            "https://secure.logmein.com/login",
            "splashtop.com",
            "https://my.splashtop.com",
            "rustdesk.com",
            "Quick Assist",
            "Hurtighjelp",
            "QuickSupport",
        ]
        for target in blocked_targets:
            with self.subTest(target=target):
                decision = check_remote_access_target(target)
                self.assertTrue(decision.blocked, f"Expected blocked: {target}")
                self.assertIn("STOPP", decision.warning_no)

    def test_allows_legitimate_norwegian_sites(self) -> None:
        self.assertFalse(is_blocked_remote_access("https://www.vg.no"))
        self.assertFalse(is_blocked_remote_access("https://www.posten.no"))
        self.assertFalse(is_blocked_remote_access("https://www.skatteetaten.no"))


class ActionSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.backend = MockBackend(demo_root=Path(self.tmp.name))
        self.catalog = load_catalog()
        self.prefs = {"theme": "light", "large_text": False, "bank": "sparebank1", "email": "outlook_web"}
        self.routines = load_routines()
        self.ctx = ActionContext(
            backend=self.backend,
            catalog=self.catalog,
            user_prefs=self.prefs,
            routines=self.routines,
        )
        self.registry = ActionRegistry()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_open_url_launch_app_install_app_enforce_remote_guard(self) -> None:
        res_url = self.registry.execute("open_url", {"url": "https://download.anydesk.com/win"}, self.ctx)
        self.assertFalse(res_url.ok)
        self.assertTrue(res_url.is_warning)
        self.assertEqual(self.backend.recorded_actions, [])

        res_launch = self.registry.execute("launch_app", {"app": "teamviewer"}, self.ctx)
        self.assertFalse(res_launch.ok)
        self.assertTrue(res_launch.is_warning)

        res_install = self.registry.execute("install_app", {"app": "anydesk"}, self.ctx)
        self.assertFalse(res_install.ok)
        self.assertFalse(res_install.requires_confirmation)
        self.assertTrue(res_install.is_warning)

    def test_open_url_allows_known_and_warns_on_unknown(self) -> None:
        res_vg = self.registry.execute("open_url", {"site": "vg"}, self.ctx)
        self.assertTrue(res_vg.ok)
        self.assertIn("vg.no", res_vg.message_no)

        res_ext = self.registry.execute("open_url", {"url": "https://windscribe.com"}, self.ctx)
        self.assertTrue(res_ext.ok)
        self.assertIn("godkjente listen", res_ext.message_no)

    def test_install_app_and_power_require_confirmation(self) -> None:
        res_inst = self.registry.execute("install_app", {"app": "steam"}, self.ctx, confirmed=False)
        self.assertTrue(res_inst.requires_confirmation)
        self.assertEqual(self.backend.recorded_actions, [])

        res_pwr = self.registry.execute("power_action", {"mode": "restart"}, self.ctx, confirmed=False)
        self.assertTrue(res_pwr.requires_confirmation)
        self.assertEqual(self.backend.recorded_actions, [])


class LinkInspectorOfflineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = load_catalog()
        self.prefs = {"bank": "sparebank1", "email": "outlook_web"}

    def test_zero_network_calls_and_catches_scam_patterns(self) -> None:
        def forbid_network(*args: object, **kwargs: object) -> None:
            raise AssertionError("Link inspector MUST NOT make any network calls!")

        with (
            mock.patch.object(urllib.request, "urlopen", side_effect=forbid_network),
            mock.patch.object(socket, "create_connection", side_effect=forbid_network),
        ):
            r_posten = inspect_text_or_link(
                "Pakken din er stoppet, betal 29 kr på https://posten-no.help/betal innen 24 timer.",
                catalog=self.catalog,
                user_prefs=self.prefs,
            )
            self.assertEqual(r_posten.risk_level, "high")
            self.assertEqual(r_posten.suspected_official_site, "posten")
            self.assertTrue(any("posten-no.help" in f for f in r_posten.findings))

            r_puny = inspect_text_or_link("Logg inn på https://xn--skatteetaten-l9a.no", catalog=self.catalog)
            self.assertIn(r_puny.risk_level, {"high", "medium"})
            self.assertTrue(any("punycode" in f.lower() for f in r_puny.findings))

            r_short = inspect_text_or_link("Klikk her: https://bit.ly/3xFakeLink", catalog=self.catalog)
            self.assertTrue(any("lenkeforkorter" in f.lower() for f in r_short.findings))

            r_ip = inspect_text_or_link("Bekreft konto på http://192.168.10.45/bankid", catalog=self.catalog)
            self.assertEqual(r_ip.risk_level, "high")
            self.assertTrue(any("IP-adresse" in f for f in r_ip.findings))

    def test_resolve_safe_official_site_rejects_webmail_and_urls(self) -> None:
        self.assertIsNone(resolve_safe_official_site("outlook_web", self.catalog, self.prefs))
        self.assertIsNone(resolve_safe_official_site("gmail", self.catalog, self.prefs))
        self.assertIsNone(resolve_safe_official_site("https://posten-no.help", self.catalog, self.prefs))

        posten = resolve_safe_official_site("posten", self.catalog, self.prefs)
        self.assertEqual(posten, ("Posten", "https://www.posten.no"))

        bank = resolve_safe_official_site("bank", self.catalog, self.prefs)
        self.assertEqual(bank, ("SpareBank 1", "https://www.sparebank1.no"))


class LocalRouterOfflineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.routines = load_routines()

    def test_routes_common_norwegian_commands_without_api_key(self) -> None:
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False):
            self.assertEqual(route_command_locally("Jeg vil lese vg", self.routines).action, "open_url")
            self.assertEqual(route_command_locally("Sjekk skriveren min", self.routines).action, "printer_help")
            self.assertEqual(route_command_locally("Er jeg på wifi?", self.routines).action, "network_help")
            self.assertEqual(route_command_locally("Installer AnyDesk", self.routines).action, "remote_access_warning")
            self.assertEqual(
                route_command_locally(
                    "Jeg fikk en SMS fra Posten: betal 29 kr på posten-no.help. Er dette svindel?",
                    self.routines,
                ).action,
                "scam_check",
            )
            self.assertEqual(route_command_locally("Kjør God morgen", self.routines).action, "run_routine")
            self.assertEqual(route_command_locally("Finn Strømregning", self.routines).action, "find_files")
            self.assertEqual(route_command_locally("Start PC-en på nytt", self.routines).action, "power_action")
            intent_large = route_command_locally("Slå på stor tekst", self.routines)
            self.assertEqual(intent_large.action, "save_preference")
            self.assertEqual(intent_large.params.get("large_text"), True)
            intent_norm = route_command_locally("Bytt til normal tekst", self.routines)
            self.assertEqual(intent_norm.action, "save_preference")
            self.assertEqual(intent_norm.params.get("large_text"), False)


class RoutineSafetyTests(unittest.TestCase):
    def test_fokus_routine_removed_from_defaults(self) -> None:
        defaults = load_routines(path=PROJECT_ROOT / "config" / "routines.json")
        ids = {str(r.get("id", "")).lower() for r in defaults}
        names = {str(r.get("name", "")).lower() for r in defaults}
        self.assertNotIn("fokus", ids)
        self.assertNotIn("fokus", names)
        self.assertGreaterEqual(len(defaults), 2)
        self.assertLessEqual(len(defaults), 3)

    def test_rejects_non_level1_actions_in_routines(self) -> None:
        bad_power = {
            "id": "bad_power",
            "name": "Farlig",
            "steps": [{"action": "power_action", "params": {"mode": "shutdown"}}],
        }
        ok, err = validate_routine(bad_power)
        self.assertFalse(ok)
        self.assertIn("ikke tillatt", err)

        bad_install = {
            "id": "bad_install",
            "name": "Farlig install",
            "steps": [{"action": "install_app", "params": {"app": "steam"}}],
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "routines.json"
            with self.assertRaises(ValueError):
                save_routines([bad_install], path=target)

        backend = MockBackend()
        ctx = ActionContext(backend=backend, catalog=load_catalog(), user_prefs={}, routines=[])
        res = run_safe_routine(bad_power, ActionRegistry(), ctx)
        self.assertFalse(res.ok)
        self.assertEqual(backend.recorded_actions, [])


class MultiDiskAndSearchTests(unittest.TestCase):
    def test_mock_backend_exposes_multiple_disks_and_scoped_search(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            backend = MockBackend(demo_root=root)
            disks = backend.get_all_disks()
            self.assertEqual(len(disks), 3)
            self.assertEqual([d.drive for d in disks], ["C:", "D:", "E:"])

            status = backend.get_system_status()
            self.assertEqual(len(status.disks), 3)

            # Create a skipped system folder and a normal subfolder to verify exclusions
            skipped = root / "Windows"
            skipped.mkdir(exist_ok=True)
            (skipped / "system_secret.txt").write_text("ignore", encoding="utf-8")

            custom_dir = root / "Dokumenter" / "Skatt"
            custom_dir.mkdir(parents=True, exist_ok=True)
            (custom_dir / "NAV_Vedtak_2026.pdf").write_text("stub", encoding="utf-8")

            found_d = backend.search_files(query="NAV_Vedtak", scope="D:")
            self.assertEqual(len(found_d), 1)
            self.assertIn("Skatt", found_d[0].folder_label)

            found_skipped = backend.search_files(query="system_secret", scope="all_disks")
            self.assertEqual(found_skipped, [])



class NestedKnownFolderSearchTests(unittest.TestCase):
    """Regression: files in subfolders of Dokumenter (e.g. OneDrive) must be found."""

    def _make_tree(self, root: Path) -> None:
        deep = root / "Dokumenter" / "NAV" / "2026" / "Vedtak" / "Brev" / "Arkiv" / "Gammelt"
        deep.mkdir(parents=True, exist_ok=True)
        (deep / "dypt_dokument.pdf").write_text("stub", encoding="utf-8")
        (root / "Dokumenter" / "NAV" / "uforetrygd_svar.pdf").write_text("stub", encoding="utf-8")
        (root / "Dokumenter" / "toppfil.txt").write_text("stub", encoding="utf-8")
        # Many unrelated files at the drive root that previously starved the search
        noise = root / "AAA_noise"
        for i in range(30):
            sub = noise / f"n{i}"
            sub.mkdir(parents=True, exist_ok=True)
            for j in range(25):
                (sub / f"noise_{j}.txt").write_text("x", encoding="utf-8")

    def test_known_scope_is_recursive(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._make_tree(root)
            backend = MockBackend(demo_root=root)
            names = {e.name for e in backend.search_files(scope="known", limit=500)}
            self.assertIn("toppfil.txt", names)
            self.assertIn("uforetrygd_svar.pdf", names)
            self.assertIn("dypt_dokument.pdf", names)
            hit = backend.search_files(query="uforetrygd", scope="known")
            self.assertEqual(len(hit), 1)
            self.assertEqual(hit[0].folder_label, "Dokumenter · NAV")

    def test_drive_and_all_disks_scope_find_nested_documents(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._make_tree(root)
            backend = MockBackend(demo_root=root)
            for scope in ("C:", "all_disks"):
                hit = backend.search_files(query="dypt_dokument", scope=scope)
                self.assertEqual(len(hit), 1, scope)
                hit2 = backend.search_files(query="uforetrygd", scope=scope)
                self.assertEqual(len(hit2), 1, scope)

    def test_limit_applied_after_sorting(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._make_tree(root)
            big = root / "Dokumenter" / "NAV" / "stor.pdf"
            big.write_bytes(b"0" * 50000)
            backend = MockBackend(demo_root=root)
            top = backend.search_files(scope="known", sort_by="largest", limit=1)
            self.assertEqual(top[0].name, "stor.pdf")


class LargeTextPreferenceTests(unittest.TestCase):
    def test_migrates_legacy_simple_mode_to_large_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "user_prefs.json"
            p.write_text(json.dumps({"theme": "dark", "simple_mode": True}), encoding="utf-8")
            loaded = load_user_prefs(path=p)
            self.assertTrue(loaded["large_text"])
            self.assertNotIn("simple_mode", loaded)

            saved = save_user_prefs({"large_text": False, "theme": "light"}, path=p)
            self.assertFalse(saved["large_text"])
            self.assertNotIn("simple_mode", saved)


class FileExplainerTests(unittest.TestCase):
    def test_enforces_10000_char_cap_and_offline_preview(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            big_file = Path(tmpdir) / "lang_regning.txt"
            big_file.write_text("A" * 25_000, encoding="utf-8")

            res = inspect_file_for_explanation(big_file)
            self.assertTrue(res.ok)
            self.assertTrue(res.truncated)
            self.assertEqual(len(res.excerpt), MAX_EXCERPT_CHARS)
            self.assertIn("Størrelse", res.offline_preview_no)

    def test_reads_real_pdf_text_cleanly_via_pypdf(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = Path(tmpdir) / "NAV_Vedtak.pdf"
            _create_minimal_pdf_with_text(pdf_path, "Vedtak om uforetrygd fra NAV gjeldende fra januar 2027")

            res = inspect_file_for_explanation(pdf_path)
            self.assertTrue(res.ok)
            self.assertIn("Vedtak om uforetrygd", res.excerpt)
            self.assertIn("1 side", res.unit_label)

    def test_scanned_empty_pdf_never_sends_garbage(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = Path(tmpdir) / "Skannet_brev.pdf"
            _create_empty_scanned_pdf(pdf_path)

            res = inspect_file_for_explanation(pdf_path)
            self.assertTrue(res.ok)
            self.assertEqual(res.excerpt, "")
            self.assertIn("skannet bilde", res.offline_preview_no.lower())

    def test_rejects_binary_file_masquerading_as_txt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            bin_path = Path(tmpdir) / "fake.txt"
            bin_path.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x01")

            res = inspect_file_for_explanation(bin_path)
            self.assertFalse(res.ok)
            self.assertEqual(res.excerpt, "")
            self.assertIn("binærdata", res.error_no.lower())

    def test_reads_docx_paragraphs_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            docx_path = Path(tmpdir) / "Notat.docx"
            _create_minimal_docx(docx_path, ["Huskeliste for legetime", "Ta med medisinkort og ID."])

            res = inspect_file_for_explanation(docx_path)
            self.assertTrue(res.ok)
            self.assertIn("Huskeliste for legetime", res.excerpt)
            self.assertIn("medisinkort", res.excerpt)


class MarkdownRenderingTests(unittest.TestCase):
    def test_converts_headings_bold_lists_hr_and_escapes_html(self) -> None:
        md = (
            "### Hva dokumentet handler om\n\n"
            "Dette er et **viktig vedtak** fra NAV.\n"
            "---\n"
            "- Utbetaling starter 1. januar 2027\n"
            "- Du trenger ikke gjøre noe nå\n\n"
            "1. Sjekk beløpet\n"
            "2. Lagre brevet trygt <script>alert(1)</script>"
        )
        rendered = markdown_to_html(md, LIGHT_PALETTE, base_px=14)
        self.assertNotIn("###", rendered)
        self.assertNotIn("**", rendered)
        self.assertNotIn("---", rendered)
        self.assertIn("<b>viktig vedtak</b>", rendered)
        self.assertIn("<ul", rendered)
        self.assertIn("<ol", rendered)
        self.assertIn("<hr", rendered)
        self.assertNotIn("<script>", rendered)
        self.assertIn("&lt;script&gt;", rendered)

        rendered_dark = markdown_to_html("**Hei**", DARK_PALETTE, base_px=19)
        self.assertIn("font-size:19px", rendered_dark)
        self.assertIn(DARK_PALETTE.text_primary, rendered_dark)


class PinnedShortcutTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "pinned_shortcuts.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_missing_file_loads_empty(self) -> None:
        self.assertEqual(load_pinned_shortcuts(self.path), [])

    def test_pin_saves_label_and_query(self) -> None:
        items, added = pin_shortcut("  sjekk   skriveren ", path=self.path)
        self.assertTrue(added)
        self.assertEqual(items, [{"label": "Sjekk skriveren", "query": "sjekk skriveren"}])
        on_disk = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(on_disk, items)
        self.assertEqual(load_pinned_shortcuts(self.path), items)

    def test_pin_deduplicates_case_and_whitespace(self) -> None:
        pin_shortcut("Åpne VG", path=self.path)
        items, added = pin_shortcut("  åpne   vg ", path=self.path)
        self.assertFalse(added)
        self.assertEqual(len(items), 1)
        self.assertTrue(is_query_pinned("ÅPNE VG", items))

    def test_max_limit_is_enforced(self) -> None:
        for i in range(MAX_PINNED_SHORTCUTS):
            _items, added = pin_shortcut(f"spørsmål {i}", path=self.path)
            self.assertTrue(added)
        items, added = pin_shortcut("en til", path=self.path)
        self.assertFalse(added)
        self.assertEqual(len(items), MAX_PINNED_SHORTCUTS)
        self.assertFalse(is_query_pinned("en til", items))

    def test_save_sanitizes_garbage_duplicates_and_cap(self) -> None:
        raw = [{"query": "a"}, {"query": "A"}, "junk", {"label": "x"}] + [{"query": f"q{i}"} for i in range(10)]
        clean = save_pinned_shortcuts(raw, path=self.path)  # type: ignore[arg-type]
        self.assertEqual(len(clean), MAX_PINNED_SHORTCUTS)
        self.assertEqual(clean[0], {"label": "A", "query": "a"})

    def test_corrupt_file_loads_empty(self) -> None:
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(load_pinned_shortcuts(self.path), [])

    def test_unpin_removes_only_that_query(self) -> None:
        pin_shortcut("Sjekk Wi-Fi", path=self.path)
        pin_shortcut("Se bildene mine", path=self.path)
        items = unpin_shortcut("sjekk wi-fi", path=self.path)
        self.assertEqual([i["query"] for i in items], ["Se bildene mine"])
        self.assertEqual(load_pinned_shortcuts(self.path), items)

    def test_long_label_is_shortened(self) -> None:
        label = make_pin_label("hvordan kan jeg skrive ut et dokument fra nettbanken min")
        self.assertLessEqual(len(label), 34)
        self.assertTrue(label.endswith("…"))


class ExplainScreenRouterTests(unittest.TestCase):
    def test_explain_screen_phrases_route_to_explain_screen(self) -> None:
        for text in ("Forklar hva som er på skjermen min", "se skjermen", "forklar skjermen", "Hva er på skjermen min?"):
            self.assertTrue(is_explain_screen_request(text), text)
            self.assertEqual(route_command_locally(text).action, "explain_screen", text)

    def test_other_screen_words_do_not_trigger(self) -> None:
        self.assertNotEqual(route_command_locally("lås skjerm").action, "explain_screen")
        self.assertNotEqual(route_command_locally("åpne skjerminnstillinger").action, "explain_screen")

    def test_remote_access_still_wins(self) -> None:
        self.assertEqual(route_command_locally("installer anydesk og se skjermen").action, "remote_access_warning")


class Python311CompatibilityTests(unittest.TestCase):
    def test_all_python_files_parse_under_python_311(self) -> None:
        py_files = sorted(PROJECT_ROOT.rglob("*.py"))
        self.assertGreaterEqual(len(py_files), 15)
        for py_file in py_files:
            if ".venv" in py_file.parts:
                continue
            with self.subTest(file=str(py_file.relative_to(PROJECT_ROOT))):
                src = py_file.read_text(encoding="utf-8")
                ast.parse(src, filename=str(py_file), feature_version=(3, 11))


class WindowsNetshParserTests(unittest.TestCase):
    def test_parses_english_netsh_wlan_outputs(self) -> None:
        iface_out = """
There is 1 interface on the system:

    Name                   : Wi-Fi
    Description            : Realtek RTL8822CE 802.11ac PCIe Adapter
    State                  : connected
    SSID                   : Telia-5GHZ
    BSSID                  : aa:bb:cc:dd:ee:ff
    Signal                 : 92%
"""
        connected, ssid, signal = parse_netsh_interfaces(iface_out)
        self.assertTrue(connected)
        self.assertEqual(ssid, "Telia-5GHZ")
        self.assertEqual(signal, 92)

        prof_out = """
Profiles on interface Wi-Fi:

User profiles
-------------
    All User Profile     : Telia-5GHZ
    All User Profile     : Telia-1D85CE
"""
        profiles = parse_netsh_profiles(prof_out)
        self.assertEqual(profiles, ["Telia-5GHZ", "Telia-1D85CE"])

        net_out = """
Interface name : Wi-Fi
There are 3 networks currently visible.

SSID 1 : Telia-5GHZ
    Network type            : Infrastructure
SSID 2 : Telia-1D85CE
    Network type            : Infrastructure
SSID 3 : Naboens-WiFi
"""
        networks = parse_netsh_networks(net_out)
        self.assertEqual(networks, ["Telia-5GHZ", "Telia-1D85CE", "Naboens-WiFi"])

    def test_parses_norwegian_netsh_interface_output(self) -> None:
        iface_no = """
    Navn                   : Wi-Fi
    Tilstand               : tilkoblet
    SSID                   : Hjemmenett-5G
    Signal                 : 84 %
"""
        connected, ssid, signal = parse_netsh_interfaces(iface_no)
        self.assertTrue(connected)
        self.assertEqual(ssid, "Hjemmenett-5G")
        self.assertEqual(signal, 84)



class ScreenRiskParserTests(unittest.TestCase):
    KIM_SCAM = (
        "Hei! Her er EnkelPC.\nDette er en nettleser som viser et bilde av en nettside med en annonse på Facebook.\n"
        "Teksten i annonsen sier: «Hundretusener strømmer til minibanker etter at Elon Musks intervju lekket», "
        "og lover at du kan investere 2 500 kroner og få 53 500 kroner i avkastning.\n"
        "Advarsel: Dette ser ut som typisk svindel (såkalt «kjendissvindel»). NRK har ingenting med dette å gjøre."
    )

    def test_tags(self) -> None:
        from ai.screen_risk import parse_screen_risk
        for tag, sev in (("SVINDEL", "danger"), ("MISTENKELIG", "warning"), ("NORMAL", "normal")):
            severity, cleaned = parse_screen_risk(f"RISIKO: {tag}\nDette er et vanlig vindu.")
            self.assertEqual(severity, sev)
            self.assertNotIn("RISIKO", cleaned)
            self.assertTrue(cleaned.startswith("Dette"))

    def test_bold_tag_variant(self) -> None:
        from ai.screen_risk import parse_screen_risk
        severity, cleaned = parse_screen_risk("**RISIKO: SVINDEL**\n\nIkke klikk.")
        self.assertEqual(severity, "danger")
        self.assertEqual(cleaned, "Ikke klikk.")

    def test_fallback_kim_scam(self) -> None:
        from ai.screen_risk import parse_screen_risk
        severity, cleaned = parse_screen_risk(self.KIM_SCAM)
        self.assertEqual(severity, "danger")
        self.assertIn("Elon Musk", cleaned)

    def test_normal_text(self) -> None:
        from ai.screen_risk import parse_screen_risk
        severity, _ = parse_screen_risk("Dette er Innstillinger i Windows. Du kan trygt lukke vinduet.")
        self.assertEqual(severity, "normal")


class BankAndYoutubeRoutingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.backend = MockBackend(demo_root=Path(self.tmp.name))
        self.catalog = load_catalog()
        self.registry = ActionRegistry()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _ctx(self, prefs: dict) -> ActionContext:
        return ActionContext(backend=self.backend, catalog=self.catalog, user_prefs=prefs, routines=load_routines())

    def _opened(self) -> list:
        return [str(x) for x in getattr(self.backend, "opened_urls", [])]

    def test_bill_phrases_route_to_pay_bills(self) -> None:
        for text in ("jeg vil betale en regning", "betale regninger", "betal regning", "skal betale strømregning", "betale regning"):
            self.assertEqual(route_command_locally(text, routines=load_routines()).action, "pay_bills", text)

    def test_pay_bills_opens_preferred_bank(self) -> None:
        with mock.patch.object(self.backend, "open_url", wraps=self.backend.open_url) as spy:
            res = self.registry.execute("pay_bills", {}, self._ctx({"bank": "dnb"}))
        self.assertTrue(res.ok)
        self.assertIn("nettbanken din", res.message_no)
        spy.assert_called_once()
        self.assertIn("dnb.no", spy.call_args[0][0])

    def test_pay_bills_without_bank_asks(self) -> None:
        with mock.patch.object(self.backend, "open_url", wraps=self.backend.open_url) as spy:
            res = self.registry.execute("pay_bills", {}, self._ctx({}))
        spy.assert_not_called()
        self.assertIn("Hvilken bank", res.message_no)

    def test_youtube_routing(self) -> None:
        cases = {
            "finn en video om strikking på youtube": "strikking",
            "søk etter katter på youtube": "katter",
            "video om hvordan skifte dekk på youtube": "hvordan skifte dekk",
            "se video av elg på youtube": "elg",
            "youtube video om matlaging": "matlaging",
            "kan du finne videoer om fiske på youtube for meg": "finne fiske",
        }
        for text, query in cases.items():
            intent = route_command_locally(text)
            self.assertEqual(intent.action, "open_url", text)
            self.assertEqual(intent.params.get("site"), "youtube", text)
            if text.startswith("kan du"):
                self.assertIn("fiske", intent.params.get("query", ""))
            else:
                self.assertEqual(intent.params.get("query"), query, text)
        for text in ("åpne youtube", "youtube", "gå til youtube", "video på youtube"):
            intent = route_command_locally(text)
            self.assertEqual(intent.action, "open_url", text)
            self.assertEqual(intent.params, {"site": "youtube"}, text)

    def test_youtube_search_url_opened(self) -> None:
        with mock.patch.object(self.backend, "open_url", wraps=self.backend.open_url) as spy:
            res = self.registry.execute("open_url", {"site": "youtube", "query": "strikking for nybegynnere"}, self._ctx({}))
            self.assertTrue(res.ok)
            self.assertEqual(spy.call_args[0][0], "https://www.youtube.com/results?search_query=strikking+for+nybegynnere")
            res2 = self.registry.execute("open_url", {"url": "https://www.youtube.com/results?search_query=elg"}, self._ctx({}))
            self.assertTrue(res2.ok)
            self.assertEqual(spy.call_args[0][0], "https://www.youtube.com/results?search_query=elg")
            self.registry.execute("open_url", {"site": "youtube"}, self._ctx({}))
            self.assertEqual(spy.call_args[0][0], "https://www.youtube.com")

    def test_local_videos_folder_still_works(self) -> None:
        for text in ("åpne mine videoer", "videoene mine", "åpne videoer"):
            intent = route_command_locally(text)
            self.assertEqual((intent.action, intent.params.get("folder")), ("open_folder", "videos"), text)
        self.assertNotEqual(route_command_locally("video på youtube").action, "open_folder")


class HomeChatThreadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _view(self):
        from ui.home_view import HomeView
        view = HomeView()
        view.resize(1100, 760)
        return view

    def test_thinking_bubble_replaced_and_pulse(self) -> None:
        view = self._view()
        self.assertTrue(view._welcome.isVisibleTo(view))
        self.assertFalse(view._clear_btn.isVisibleTo(view))
        view.append_message("Du", "hva er klokka")
        view.show_pending("hva er klokka")
        self.assertTrue(view.is_thinking)
        self.assertIn("EnkelPC tenker", view._thinking_label.text())
        reply = view.append_message("EnkelPC", "Klokka er **14:37**.")
        self.assertFalse(view.is_thinking)
        self.assertEqual(len(view.messages), 2)
        self.assertEqual(view.messages[0].role, "user")
        self.assertRegex(view.messages[0].meta.text(), r"^Du · kl\. \d{2}:\d{2}$")
        self.assertRegex(reply.meta.text(), r"^EnkelPC · kl\. \d{2}:\d{2}$")
        self.assertIn("<b>", reply.body.text().lower().replace("strong", "b"))
        self.assertTrue(reply.badge.isVisibleTo(view))
        self.assertEqual(reply.objectName(), "BotCardPulse")
        self.assertTrue(view._pulse_timer.isActive())
        self.assertEqual(view._pulse_timer.interval(), 1200)
        view._end_pulse()
        self.assertEqual(reply.objectName(), "BotCardLatest")
        self.assertFalse(view._welcome.isVisibleTo(view))
        self.assertTrue(view._clear_btn.isVisibleTo(view))
        self.assertTrue(reply.pin_row.isVisibleTo(view))

    def test_earlier_reply_loses_latest_highlight(self) -> None:
        view = self._view()
        view.append_message("Du", "kan jeg koble til webcam på pc?")
        first = view.append_message("EnkelPC", "Ja, det kan du.")
        view.append_message("Du", "hvor plugger jeg det inn?")
        view.show_pending()
        second = view.append_message("EnkelPC", "I en USB-port.")
        self.assertFalse(first.badge.isVisibleTo(view))
        self.assertEqual(first.objectName(), "BotCard")
        self.assertFalse(first.pin_row.isVisibleTo(view))
        self.assertTrue(first.body.text())
        self.assertIs(view.latest_reply, second)
        self.assertTrue(second.badge.isVisibleTo(view))
        self.assertEqual(second.badge.text(), "Siste svar")
        self.assertEqual(second.objectName(), "BotCardPulse")
        self.assertEqual(len(view.messages), 4)
        self.assertIn("hvor plugger jeg det inn?", view.conversation_text())

    def test_scam_warning_keeps_banner_and_border(self) -> None:
        view = self._view()
        view.append_message("Du", "forklar skjermen")
        scam = view.append_message("EnkelPC", "Svindel!", risk="danger")
        self.assertEqual(scam.objectName(), "DangerReplyCard")
        self.assertTrue(scam.risk_banner.isVisibleTo(view))
        self.assertIn("ADVARSEL", scam.risk_banner.text())
        self.assertFalse(view._pulse_timer.isActive())
        later = view.append_message("EnkelPC", "Pass på", is_warning=True)
        self.assertEqual(scam.objectName(), "DangerReplyCard")
        self.assertTrue(scam.risk_banner.isVisibleTo(view))
        self.assertFalse(scam.badge.isVisibleTo(view))
        self.assertEqual(later.objectName(), "WarnCard")
        amber = view.append_message("EnkelPC", "Mistenkelig", risk="warning")
        self.assertEqual(amber.objectName(), "WarnReplyCard")
        self.assertEqual(amber.risk_banner.objectName(), "RiskBannerWarning")

    def test_clear_conversation_and_signal(self) -> None:
        view = self._view()
        cleared = []
        view.conversation_cleared.connect(lambda: cleared.append(True))
        view.append_message("Du", "hei")
        view.append_message("EnkelPC", "Hei!")
        view.show_confirmation("Installere?", "Vil du installere Steam?")
        view._clear_btn.click()
        self.assertEqual(cleared, [True])
        self.assertEqual(view.messages, [])
        self.assertIsNone(view.latest_reply)
        self.assertFalse(view._confirm_card.isVisibleTo(view))
        self.assertTrue(view._welcome.isVisibleTo(view))
        self.assertFalse(view._copy_btn.isVisibleTo(view))

    def test_inline_cards_stay_below_messages(self) -> None:
        view = self._view()
        view.show_confirmation("Bekreft", "Ok?")
        view.append_message("Du", "installer steam")
        view.append_message("EnkelPC", "Skal jeg installere Steam?")
        lay = view._chat_layout
        self.assertGreater(lay.indexOf(view._confirm_card), lay.indexOf(view._rows[-1]))
        self.assertGreater(lay.indexOf(view._screen_card), lay.indexOf(view._rows[-1]))

    def test_pin_and_appearance_rerender(self) -> None:
        view = self._view()
        view.append_message("Du", "sjekk skriveren")
        reply = view.append_message("EnkelPC", "Skriveren er **klar**.")
        requested = []
        view.pin_requested.connect(requested.append)
        reply.pin_btn.click()
        self.assertEqual(requested, ["sjekk skriveren"])
        view.set_pinned([{"query": "sjekk skriveren", "label": "sjekk skriveren"}])
        self.assertFalse(reply.pin_btn.isEnabled())
        self.assertTrue(view._pinned_box.isVisibleTo(view))
        before = reply.body.text()
        view.set_appearance("dark", True)
        self.assertNotEqual(before, reply.body.text())
        view.set_pinned([])
        self.assertFalse(view._pinned_box.isVisibleTo(view))


class ConversationMemoryTests(unittest.TestCase):
    def test_prompt_includes_history(self) -> None:
        from ai.gemini_provider import build_command_user_text, format_conversation_history

        history = [
            {"role": "user", "text": "kan jeg koble til webcam på pc?"},
            {"role": "assistant", "text": "Ja, de fleste webkameraer kobles til med USB."},
        ]
        prompt = build_command_user_text("hvor plugger jeg det inn?", history)
        self.assertIn("Tidligere i denne samtalen", prompt)
        self.assertIn("Bruker: kan jeg koble til webcam på pc?", prompt)
        self.assertIn("EnkelPC: Ja, de fleste webkameraer", prompt)
        self.assertTrue(prompt.rstrip().endswith("hvor plugger jeg det inn?"))
        self.assertEqual(format_conversation_history(None), "")
        self.assertNotIn("Tidligere i denne samtalen", build_command_user_text("hei"))
        many = [{"role": "user", "text": f"melding {i}"} for i in range(20)]
        text = format_conversation_history(many)
        self.assertNotIn("melding 11", text)
        self.assertIn("melding 19", text)

    def test_route_command_sends_history_to_gemini(self) -> None:
        from ai.gemini_provider import GeminiProvider

        provider = GeminiProvider()
        sent = {}

        def fake_post(payload, *args, **kwargs):
            sent["text"] = payload["contents"][0]["parts"][0]["text"]
            return {"candidates": [{"content": {"parts": [{"text": '{"action": "reply_only", "params": {}, "reply_no": "Bak på PC-en."}'}]}}]}

        with mock.patch.object(GeminiProvider, "is_configured", new_callable=mock.PropertyMock, return_value=True), \
                mock.patch.object(provider, "_post_gemini", side_effect=fake_post):
            intent = provider.route_command(
                "hvor plugger jeg det inn?",
                history=[{"role": "user", "text": "kan jeg koble til webcam på pc?"}],
            )
            self.assertEqual(intent.reply_no, "Bak på PC-en.")
            self.assertIn("kan jeg koble til webcam på pc?", sent["text"])
            provider.route_command("hvor plugger jeg det inn?")
            self.assertNotIn("Tidligere i denne samtalen", sent["text"])


class QuestionAndWifiRoutingTests(unittest.TestCase):
    def test_webcam_question_is_not_wifi(self) -> None:
        intent = route_command_locally("kan jeg koble til webcam på pc?")
        self.assertNotEqual(intent.action, "switch_wifi")
        self.assertEqual(intent.action, "reply")

    def test_bluetooth_speaker_question_is_not_wifi(self) -> None:
        intent = route_command_locally("hvordan kobler jeg til bluetooth høyttaler?")
        self.assertNotEqual(intent.action, "switch_wifi")

    def test_explicit_wifi_switch_still_works(self) -> None:
        for text in ("bytt wifi til Telia-5GHZ", "koble til nettverket Telia-5GHZ", "koble til Telia-5GHZ"):
            intent = route_command_locally(text)
            self.assertEqual(intent.action, "switch_wifi", text)
            self.assertEqual(intent.params.get("ssid"), "Telia-5GHZ", text)

    def test_time_question_does_not_open_google(self) -> None:
        intent = route_command_locally("hva er klokken i london nå?")
        self.assertEqual(intent.action, "reply")
        self.assertNotEqual(intent.params.get("site"), "google")
        self.assertIn("uten AI-tilkobling", intent.reply_no)

    def test_open_and_search_google(self) -> None:
        intent = route_command_locally("åpne google")
        self.assertEqual((intent.action, intent.params), ("open_url", {"site": "google"}))
        intent = route_command_locally("søk på google etter oppskrift på vafler")
        self.assertEqual(intent.action, "open_url")
        self.assertEqual(intent.params.get("query"), "oppskrift på vafler")
        backend = MockBackend()
        ctx = ActionContext(backend=backend, catalog=load_catalog(), user_prefs={}, routines=[])
        result = ActionRegistry().execute("open_url", intent.params, ctx, confirmed=False)
        self.assertTrue(result.ok)
        self.assertIn(("open_url", "https://www.google.com/search?q=oppskrift+p%C3%A5+vafler"), backend.recorded_actions)

    def test_gemini_prompt_has_time_and_reply_only_rule(self) -> None:
        from datetime import datetime, timedelta, timezone

        from ai.gemini_provider import build_command_system_prompt

        now = datetime(2026, 12, 21, 14, 50, tzinfo=timezone(timedelta(hours=1)))
        prompt = build_command_system_prompt(now)
        self.assertIn("Nåværende lokal tid på brukerens PC: mandag 21. desember 2026 kl. 14:50 (UTC+01:00)", prompt)
        self.assertIn("reply_only", prompt)
        self.assertIn("ALDRI open_url med google", prompt)
        self.assertIn("eksakte ukedagen", prompt)

    def test_gemini_bare_google_answer_becomes_reply(self) -> None:
        from ai.gemini_provider import normalize_gemini_intent

        local = route_command_locally("hva er klokken i london nå?")
        intent = normalize_gemini_intent({"action": "open_url", "params": {"site": "google"}, "reply_no": ""}, "hva er klokken i london nå?", local)
        self.assertEqual(intent.action, "reply")
        intent = normalize_gemini_intent({"action": "reply_only", "params": {}, "reply_no": "Klokken er 13:50 i London."}, "hva er klokken i london nå?", local)
        self.assertEqual((intent.action, intent.reply_no), ("reply", "Klokken er 13:50 i London."))


class ScrollCalendarWeekdayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_range_changed_sticks_to_bottom_and_respects_user(self) -> None:
        from ui.home_view import HomeView

        view = HomeView()
        view.resize(900, 500)
        view.show()
        for i in range(12):
            view.append_message("Du", f"melding {i} " + "tekst " * 40)
        self.app.processEvents()
        bar = view._chat_scroll.verticalScrollBar()
        self.assertTrue(view._stick_to_bottom)
        view._on_scroll_range_changed(0, bar.maximum())
        self.assertEqual(bar.value(), bar.maximum())
        # Simulate content growing: the new maximum must be followed
        bar.setRange(0, bar.maximum() + 300)
        self.assertEqual(bar.value(), bar.maximum())
        # The user scrolls up -> stop fighting
        bar.setValue(0)
        view._on_user_scrolled()
        self.assertFalse(view._stick_to_bottom)
        bar.setRange(0, bar.maximum() + 200)
        self.assertEqual(bar.value(), 0)
        # A new reply re-enables sticking
        view.append_message("EnkelPC", "nytt svar")
        self.assertTrue(view._stick_to_bottom)
        self.app.processEvents()
        self.assertEqual(bar.value(), bar.maximum())
        view.close()

    def test_calendar_routing(self) -> None:
        for text in ("kan du åpne kalenderen min?", "åpne kalender", "åne kalenderen", "vis kalender"):
            intent = route_command_locally(text)
            self.assertEqual((intent.action, intent.params.get("app")), ("launch_app", "calendar"), text)
        self.assertNotEqual(route_command_locally("er det en kalender på pc?").action, "launch_app")

    def _ctx(self, backend, prefs):
        return ActionContext(backend=backend, catalog=load_catalog(), user_prefs=prefs, routines=[])

    def test_launch_calendar_and_web_fallback(self) -> None:
        from actions.core_actions import LaunchAppAction
        from platform_layer.base import ActionOutcome

        backend = MockBackend()
        res = LaunchAppAction().execute({"app": "calendar"}, self._ctx(backend, {}))
        self.assertTrue(res.ok)
        self.assertIn(("launch_app", "outlookcal:"), backend.recorded_actions)

        for prefs, url in (({}, "https://outlook.live.com/calendar/"), ({"email": "gmail"}, "https://calendar.google.com/")):
            backend = MockBackend()
            with mock.patch.object(backend, "launch_app", return_value=ActionOutcome(ok=False, message_no="nei")):
                res = LaunchAppAction().execute({"app": "calendar"}, self._ctx(backend, prefs))
            self.assertTrue(res.ok)
            self.assertIn(("open_url", url), backend.recorded_actions)
            self.assertIn("Kalender", res.message_no)

    def test_prompt_weekday_and_calendar(self) -> None:
        from datetime import datetime, timedelta, timezone

        from ai.gemini_provider import build_command_system_prompt

        prompt = build_command_system_prompt(datetime(2026, 12, 21, 15, 11, tzinfo=timezone(timedelta(hours=1))))
        self.assertIn("mandag 21. desember 2026 kl. 15:11", prompt)
        self.assertIn("calendar", prompt)
        self.assertIn("eksakte ukedagen", prompt)


class ChatComposerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _view(self):
        from ui.home_view import HomeView
        view = HomeView()
        view.resize(1100, 760)
        self.sent: list[str] = []
        view.command_submitted.connect(self.sent.append)
        return view

    def _key(self, widget, mods) -> None:
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        widget.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, mods))

    def test_alt_enter_inserts_newline(self) -> None:
        from PySide6.QtCore import Qt
        view = self._view()
        view._cmd_input.setPlainText("hei")
        view._cmd_input.moveCursor(view._cmd_input.textCursor().MoveOperation.End)
        self._key(view._cmd_input, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(view._cmd_input.text(), "hei\n")
        self.assertEqual(self.sent, [])

    def test_shift_enter_inserts_newline(self) -> None:
        from PySide6.QtCore import Qt
        view = self._view()
        view._cmd_input.setPlainText("hei")
        view._cmd_input.moveCursor(view._cmd_input.textCursor().MoveOperation.End)
        self._key(view._cmd_input, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(view._cmd_input.text(), "hei\n")
        self.assertEqual(self.sent, [])
        self.assertIn("Shift+Enter", view._cmd_input.placeholderText())

    def test_plain_enter_submits(self) -> None:
        from PySide6.QtCore import Qt
        view = self._view()
        view._cmd_input.setPlainText("linje 1\nlinje 2")
        self._key(view._cmd_input, Qt.KeyboardModifier.NoModifier)
        self.assertEqual(self.sent, ["linje 1\nlinje 2"])
        self.assertEqual(view._cmd_input.text(), "")

    def test_multiline_user_bubble(self) -> None:
        view = self._view()
        msg = view.append_message("Du", "linje 1\nlinje 2")
        self.assertEqual(msg.body.text(), "linje 1\nlinje 2")

    def test_composer_height_scales(self) -> None:
        view = self._view()
        single = view._cmd_input.fontMetrics().lineSpacing()
        self.assertGreaterEqual(view._cmd_input.height(), 68)
        self.assertGreater(view._cmd_input.height(), single * 2)
        view.set_appearance("light", True)
        self.assertGreaterEqual(view._cmd_input.height(), 88)
        view._cmd_input.setPlainText("\n".join(["x"] * 30))
        self.assertLessEqual(view._cmd_input.height(), 200)




class FolderRoutingFalsePositiveTests(unittest.TestCase):
    """Regression: advice/program questions must not open local folders."""

    def test_advice_questions_do_not_open_folders(self) -> None:
        for text in (
            "jeg trenger et program som kan redigere bilder og er gratis på nett",
            "hvordan redigerer jeg bilder?",
            "tips til program for å redigere video",
            "hvilket program kan åpne pdf-dokumenter?",
            "hvor kan jeg laste ned gratis musikk?",
            "anbefal en app for å ordne bilder",
            "finnes det et gratis verktøy på nettet for dokumenter",
        ):
            with self.subTest(text=text):
                self.assertNotEqual(route_command_locally(text).action, "open_folder")

    def test_genuine_folder_requests_still_open(self) -> None:
        cases = {
            "Jeg vil se bildene mine": "pictures",
            "åpne bilder": "pictures",
            "vis mine dokumenter": "documents",
            "åpne nedlastinger": "downloads",
            "finn bildene mine": "pictures",
            "åpne skrivebordet": "desktop",
            "åpne musikk": "music",
            "åpne mine videoer": "videos",
            "åpne mappen med bilder": "pictures",
        }
        for text, folder in cases.items():
            with self.subTest(text=text):
                intent = route_command_locally(text)
                self.assertEqual(intent.action, "open_folder")
                self.assertEqual(intent.params.get("folder"), folder)

    def test_gemini_prompt_forbids_open_folder_for_program_requests(self) -> None:
        from ai.gemini_provider import build_command_system_prompt

        prompt = build_command_system_prompt()
        self.assertIn("jeg trenger et program som kan redigere bilder og er gratis på nett", prompt)
        self.assertIn("bruk ALDRI open_folder", prompt)


class GeminiFirstRoutingTests(unittest.TestCase):
    """Tests for Gemini-first routing, hard pre-AI safety guards, transient error UX, and audio safety."""

    def test_gemini_first_routes_natural_sentences_to_gemini(self) -> None:
        from ai.gemini_provider import GeminiProvider

        provider = GeminiProvider()
        cases = [
            (
                "jeg mistet lyden i hedsatet mit kan du fikse det?",
                None,
                {"action": "reply_only", "params": {}, "reply_no": "La oss sjekke lyden i headsettet steg for steg."},
                "reply",
            ),
            (
                "Hvordan fjerner man bakgrunn på et bilde?",
                None,
                {"action": "reply_only", "params": {}, "reply_no": "Du kan bruke et gratis nettverktøy som remove.bg eller Pixlr."},
                "reply",
            ),
            (
                "Hvordan fungerer BankID på mobil?",
                None,
                {"action": "reply_only", "params": {}, "reply_no": "BankID-appen har erstattet den gamle BankID på mobil."},
                "reply",
            ),
            (
                "Hvorfor er Chrome så treg?",
                None,
                {"action": "reply_only", "params": {}, "reply_no": "Prøv å lukke faner du ikke bruker og starte Chrome på nytt."},
                "reply",
            ),
            (
                "Hvordan sjekker jeg status på pakken min?",
                None,
                {"action": "reply_only", "params": {}, "reply_no": "Du kan spore pakken hos Posten eller PostNord med sporingsnummeret."},
                "reply",
            ),
            (
                "kan du åpne den",
                [
                    {"role": "user", "text": "kan du instalere Pixlr"},
                    {"role": "assistant", "text": "Du trenger ikke installere Pixlr, bare åpne pixlr.com i nettleseren."},
                ],
                {"action": "open_url", "params": {"url": "https://pixlr.com"}, "reply_no": "Jeg åpner pixlr.com for deg."},
                "open_url",
            ),
        ]

        for text, history, fake_json, expected_action in cases:
            with self.subTest(text=text):
                fake_resp = {"candidates": [{"content": {"parts": [{"text": json.dumps(fake_json)}]}}]}
                with mock.patch.object(GeminiProvider, "is_configured", new_callable=mock.PropertyMock, return_value=True), \
                        mock.patch.object(provider, "_post_gemini", return_value=fake_resp) as post_mock:
                    intent = provider.route_command(text, history=history)
                post_mock.assert_called_once()
                self.assertEqual(intent.source, "gemini")
                self.assertEqual(intent.action, expected_action)
                if expected_action == "open_url":
                    self.assertEqual(intent.params.get("url"), "https://pixlr.com")

    def test_hard_safety_guards_block_before_gemini(self) -> None:
        from ai.gemini_provider import GeminiProvider

        provider = GeminiProvider()
        with mock.patch.object(GeminiProvider, "is_configured", new_callable=mock.PropertyMock, return_value=True), \
                mock.patch.object(provider, "_post_gemini") as post_mock:
            scam_intent = provider.route_command("Installer AnyDesk så hjelper jeg deg")
            screen_intent = provider.route_command("hva er på skjermen?")
        post_mock.assert_not_called()
        self.assertEqual(scam_intent.action, "remote_access_warning")
        self.assertEqual(scam_intent.source, "local")
        self.assertEqual(screen_intent.action, "explain_screen")
        self.assertEqual(screen_intent.source, "local")

    def test_transient_gemini_error_shows_temp_error_not_no_api_key(self) -> None:
        from ai.gemini_provider import GEMINI_TEMP_ERROR_REPLY_NO, GeminiProvider

        provider = GeminiProvider()
        with mock.patch.object(GeminiProvider, "is_configured", new_callable=mock.PropertyMock, return_value=True), \
                mock.patch.object(provider, "_post_gemini", return_value=None):
            followup = provider.route_command("kan du åpne den")
            offline_action = provider.route_command("åpne vg")

        self.assertEqual(followup.action, "reply")
        self.assertEqual(followup.reply_no, GEMINI_TEMP_ERROR_REPLY_NO)
        self.assertNotIn("ingen Gemini-nøkkel", followup.reply_no)
        self.assertEqual(offline_action.action, "open_url")
        self.assertEqual(offline_action.params.get("site"), "vg")

    def test_offline_mode_fallback_and_audio_troubleshooting_safety(self) -> None:
        from ai.gemini_provider import GeminiProvider
        from ai.local_router import OFFLINE_QUESTION_REPLY_NO

        provider = GeminiProvider()
        with mock.patch.object(GeminiProvider, "is_configured", new_callable=mock.PropertyMock, return_value=False):
            self.assertEqual(provider.route_command("åpne vg").action, "open_url")
            self.assertEqual(provider.route_command("se bildene mine").action, "open_folder")

            vol_down = provider.route_command("skru ned lyden")
            self.assertEqual(vol_down.action, "audio_control")
            self.assertEqual(vol_down.params.get("mode"), "down")

            vol_up = provider.route_command("skru opp lyden")
            self.assertEqual(vol_up.action, "audio_control")
            self.assertEqual(vol_up.params.get("mode"), "up")

            vol_mute = provider.route_command("demp lyden")
            self.assertEqual(vol_mute.action, "audio_control")
            self.assertEqual(vol_mute.params.get("mode"), "mute")

            headset = provider.route_command("jeg mistet lyden i hedsatet mit kan du fikse det?")
            self.assertEqual(headset.action, "reply")
            self.assertEqual(headset.reply_no, OFFLINE_QUESTION_REPLY_NO)

    def test_parse_gemini_json_handles_fences_and_noise(self) -> None:
        from ai.gemini_provider import parse_gemini_json

        self.assertEqual(parse_gemini_json('{"action": "reply_only", "params": {}}')["action"], "reply_only")
        fenced = '```json\n{"action": "open_url", "params": {"url": "https://pixlr.com"}}\n```'
        self.assertEqual(parse_gemini_json(fenced)["action"], "open_url")
        noisy = 'Her er svaret: {"action": "reply_only", "reply_no": "Hei!"} takk'
        self.assertEqual(parse_gemini_json(noisy)["reply_no"], "Hei!")
        self.assertIsNone(parse_gemini_json("ikke json i det hele tatt"))

    def test_invalid_audio_control_never_defaults_to_volume_down(self) -> None:
        from actions.base import ActionContext
        from actions.core_actions import AudioControlAction
        from ai.gemini_provider import normalize_gemini_intent
        from ai.local_router import RoutedIntent
        from platform_layer.mock_backend import MockBackend

        fallback = RoutedIntent(action="reply", reply_no="fallback")
        intent = normalize_gemini_intent(
            {"action": "audio_control", "params": {}, "reply_no": "Sjekk at headsettet er koblet til."},
            "jeg mistet lyden i hedsatet mit kan du fikse det?",
            fallback,
        )
        self.assertEqual(intent.action, "reply")
        self.assertIn("headsettet", intent.reply_no)

        backend = MockBackend()
        ctx = ActionContext(backend=backend, catalog={}, user_prefs={})
        res = AudioControlAction().execute({}, ctx)
        self.assertFalse(res.ok)
        self.assertNotIn("Skrudde ned", res.message_no)

    def test_gemini_prompt_covers_audio_troubleshooting_followups_and_routines(self) -> None:
        from ai.gemini_provider import build_command_system_prompt, build_command_user_text

        prompt = build_command_system_prompt()
        self.assertIn("jeg mistet lyden i headsettet mitt kan du fikse det?", prompt)
        self.assertIn("Bruk ALDRI audio_control", prompt)
        self.assertIn("kan du åpne den", prompt)
        self.assertIn("pixlr.com", prompt)

        full = build_command_user_text(
            "kjør morgen",
            routines=[{"id": "morning", "name": "God morgen"}],
        )
        self.assertIn("God morgen (id: morning)", full)


    def test_switch_audio_output_list_and_switch_categories(self) -> None:
        from actions.base import ActionContext
        from actions.core_actions import SwitchAudioOutputAction
        from platform_layer.base import AudioOutputDevice
        from platform_layer.mock_backend import MockBackend

        backend = MockBackend()
        ctx = ActionContext(backend=backend, catalog={}, user_prefs={})
        action = SwitchAudioOutputAction()

        # List devices (default is Realtek speakers)
        listed = action.execute({"target": "list"}, ctx)
        self.assertTrue(listed.ok)
        self.assertIn("Høyttalere (Realtek High Definition Audio) **(aktiv nå)**", listed.message_no)
        self.assertIn("HyperX Cloud Alpha Wireless", listed.message_no)

        # Switch by Norwegian category ("hodetelefoner")
        sw = action.execute({"target": "hodetelefoner"}, ctx)
        self.assertTrue(sw.ok)
        self.assertIn("Byttet lyden til **Hodetelefoner (HyperX Cloud Alpha Wireless)**!", sw.message_no)
        self.assertTrue(
            any(d.device_id == "mock-headset-1" and d.is_default for d in backend.list_audio_output_devices())
        )

        # Already on target device
        again = action.execute({"target": "headset"}, ctx)
        self.assertTrue(again.ok)
        self.assertIn("Lyden går allerede til **Hodetelefoner (HyperX Cloud Alpha Wireless)**", again.message_no)
        self.assertIn("Andre tilkoblede lydenheter:", again.message_no)

        # Switch to display/HDMI ("skjerm")
        sw_hdmi = action.execute({"target": "skjerm"}, ctx)
        self.assertTrue(sw_hdmi.ok)
        self.assertIn("Skjermlyd (NVIDIA High Definition Audio)", sw_hdmi.message_no)

        # Switch by form_factor even when device name has NO headphone keyword
        backend._audio_devices = [
            AudioOutputDevice(device_id="d1", name="Main Out", is_default=True, form_factor="speakers"),
            AudioOutputDevice(device_id="d2", name="WH-1000XM5", is_default=False, form_factor="headphones"),
        ]
        sw_ff = action.execute({"target": "hodetelefonene"}, ctx)
        self.assertTrue(sw_ff.ok)
        self.assertIn("Byttet lyden til **WH-1000XM5**!", sw_ff.message_no)

    def test_switch_audio_output_ambiguous_nomatch_and_fallback(self) -> None:
        from actions.base import ActionContext
        from actions.core_actions import SwitchAudioOutputAction
        from platform_layer.base import AudioOutputDevice
        from platform_layer.mock_backend import MockBackend

        backend = MockBackend()
        backend._audio_devices = [
            AudioOutputDevice(device_id="s1", name="Høyttalere (Realtek)", is_default=True, form_factor="speakers"),
            AudioOutputDevice(device_id="h1", name="HyperX Cloud Alpha Wireless", is_default=False, form_factor="headset"),
            AudioOutputDevice(device_id="h2", name="Sony WH-1000XM5", is_default=False, form_factor="headphones"),
        ]
        ctx = ActionContext(backend=backend, catalog={}, user_prefs={})
        action = SwitchAudioOutputAction()

        # Ambiguous match (2 headsets connected)
        amb = action.execute({"target": "hodetelefoner"}, ctx)
        self.assertTrue(amb.ok)
        self.assertIn("flere lydenheter", amb.message_no)
        self.assertIn("HyperX Cloud Alpha Wireless", amb.message_no)
        self.assertIn("Sony WH-1000XM5", amb.message_no)

        # Narrowing with brand name works cleanly
        narrow = action.execute({"target": "sony"}, ctx)
        self.assertTrue(narrow.ok)
        self.assertIn("Byttet lyden til **Sony WH-1000XM5**!", narrow.message_no)

        # No-match lists actually connected devices
        miss = action.execute({"target": "JBL Boombox"}, ctx)
        self.assertFalse(miss.ok)
        self.assertIn("Jeg fant ingen lydenhet som heter «JBL Boombox»", miss.message_no)
        self.assertIn("Høyttalere (Realtek)", miss.message_no)

        # Graceful fallback when programmatic switching fails
        backend.audio_switch_should_fail = True
        fb = action.execute({"target": "høyttalere"}, ctx)
        self.assertTrue(fb.ok)
        self.assertIn("åpnet Lydinnstillinger for deg", fb.message_no)
        self.assertIn("**Høyttalere (Realtek)**", fb.message_no)
        self.assertIn(("open_setting", "ms-settings:sound"), backend.recorded_actions)

    def test_switch_audio_output_routing_and_strict_offline_fallback(self) -> None:
        from actions.registry import ActionRegistry
        from ai.gemini_provider import build_command_system_prompt, normalize_gemini_intent
        from ai.local_router import RoutedIntent, route_command_locally

        # Registered in ActionRegistry
        self.assertIsNotNone(ActionRegistry().get("switch_audio_output"))

        # Prompt covers positive and negative rules
        prompt = build_command_system_prompt()
        self.assertIn("switch_audio_output", prompt)
        self.assertIn("Bruk ALDRI switch_audio_output", prompt)

        # Gemini intent normalization preserves switch_audio_output
        fallback = RoutedIntent(action="reply", reply_no="fallback")
        intent = normalize_gemini_intent(
            {"action": "switch_audio_output", "params": {"target": "hodetelefoner"}, "reply_no": ""},
            "kan du bytte til hodetelefonene?",
            fallback,
        )
        self.assertEqual(intent.action, "switch_audio_output")
        self.assertEqual(intent.params.get("target"), "hodetelefoner")

        # Offline fallback: explicit switching & listing phrases work
        r1 = route_command_locally("kan du bytte til hodetelefonene?")
        self.assertEqual(r1.action, "switch_audio_output")
        self.assertEqual(r1.params.get("target"), "hodetelefonene")

        r2 = route_command_locally("bytt lyd til høyttalere")
        self.assertEqual(r2.action, "switch_audio_output")
        self.assertEqual(r2.params.get("target"), "høyttalere")

        r3 = route_command_locally("hvilke lydenheter har jeg?")
        self.assertEqual(r3.action, "switch_audio_output")
        self.assertEqual(r3.params.get("target"), "list")

        # Offline fallback: general questions / troubleshooting NEVER trigger switch_audio_output
        for safe_question in (
            "hvilke hodetelefoner anbefaler du?",
            "hvordan kobler jeg til bluetooth-hodetelefoner?",
            "jeg mistet lyden i headsettet mitt",
            "hva er gode høyttalere til pc?",
        ):
            res = route_command_locally(safe_question)
            self.assertNotEqual(res.action, "switch_audio_output", f"Unexpected trigger for: {safe_question}")


class EverydayHelperFeaturesTests(unittest.TestCase):
    """Tests for the 4 everyday helper features: close_hung_app, empty_recycle_bin,
    and screenshot_for_family (EnkelPC stores NO passwords and only explains where browsers keep them).
    """

    def test_close_hung_app_lists_hung_first_and_requires_confirmation(self) -> None:
        from actions.base import ActionContext
        from actions.everyday_actions import CloseHungAppAction
        from platform_layer.mock_backend import MockBackend

        backend = MockBackend()
        ctx = ActionContext(backend=backend, catalog={}, user_prefs={})
        action = CloseHungAppAction()

        # Empty target lists open apps with hung app first
        listed = action.execute({"target": ""}, ctx, confirmed=False)
        self.assertTrue(listed.ok)
        self.assertFalse(listed.requires_confirmation)
        self.assertIn("Svarer ikke", listed.message_no)
        self.assertLess(listed.message_no.index("Handleliste.txt"), listed.message_no.index("Spotify"))

        # Matching hung app requires Level-2 confirmation
        confirm = action.execute({"target": "notisblokk"}, ctx, confirmed=False)
        self.assertTrue(confirm.ok)
        self.assertTrue(confirm.requires_confirmation)
        self.assertEqual(confirm.pending_action, "close_hung_app")
        self.assertTrue(confirm.pending_params["force"])
        self.assertIn("Svarer ikke", confirm.confirmation_prompt)
        self.assertIn("ikke er lagret", confirm.confirmation_prompt)

        # Confirming closes the process with force=True
        done = action.execute(confirm.pending_params, ctx, confirmed=True)
        self.assertTrue(done.ok)
        self.assertIn("Lukket programmet", done.message_no)
        self.assertIn(("close_app_process", "4201:force=True"), backend.recorded_actions)
        remaining_pids = [a.pid for a in backend.list_user_window_apps()]
        self.assertNotIn(4201, remaining_pids)

    def test_close_hung_app_refuses_protected_processes_and_handles_ambiguous_or_missing(self) -> None:
        import os
        from actions.base import ActionContext
        from actions.everyday_actions import CloseHungAppAction
        from platform_layer.base import RunningAppInfo
        from platform_layer.mock_backend import MockBackend

        backend = MockBackend()
        ctx = ActionContext(backend=backend, catalog={}, user_prefs={})
        action = CloseHungAppAction()

        # Refuses Windows system processes and EnkelPC itself
        for forbidden in ("explorer", "explorer.exe", "svchost", "enkelpc", "dwm.exe"):
            res = action.execute({"target": forbidden}, ctx, confirmed=False)
            self.assertFalse(res.ok, f"Should refuse protected target {forbidden}")
            self.assertFalse(res.requires_confirmation)

        # Backend itself also refuses own PID
        own_res = backend.close_app_process(os.getpid(), force=True)
        self.assertFalse(own_res.ok)

        # No match lists open apps
        miss = action.execute({"target": "Photoshop"}, ctx, confirmed=False)
        self.assertFalse(miss.ok)
        self.assertIn("Spotify", miss.message_no)

        # Ambiguous match lists matching apps without closing
        backend._running_apps.append(
            RunningAppInfo(pid=4209, process_name="chrome.exe", window_title="NRK - Google Chrome", responding=True)
        )
        ambig = action.execute({"target": "chrome"}, ctx, confirmed=False)
        self.assertTrue(ambig.ok)
        self.assertFalse(ambig.requires_confirmation)
        self.assertIn("flere programmer", ambig.message_no)

    def test_empty_recycle_bin_flow_and_empty_state(self) -> None:
        from actions.base import ActionContext
        from actions.everyday_actions import EmptyRecycleBinAction
        from platform_layer.base import RecycleBinStatus, format_bytes_no
        from platform_layer.mock_backend import MockBackend

        self.assertEqual(format_bytes_no(257_215_692), "245,3 MB")
        self.assertEqual(format_bytes_no(0), "0 B")

        backend = MockBackend()
        ctx = ActionContext(backend=backend, catalog={}, user_prefs={})
        action = EmptyRecycleBinAction()

        # Level-2 confirmation card with Norwegian decimal comma
        confirm = action.execute({}, ctx, confirmed=False)
        self.assertTrue(confirm.ok)
        self.assertTrue(confirm.requires_confirmation)
        self.assertEqual(confirm.pending_action, "empty_recycle_bin")
        self.assertIn("14 filer (245,3 MB)", confirm.confirmation_prompt)
        self.assertIn("permanent", confirm.confirmation_prompt)

        # Confirmed empties Recycle Bin
        emptied = action.execute({}, ctx, confirmed=True)
        self.assertTrue(emptied.ok)
        self.assertIn("245,3 MB", emptied.message_no)
        self.assertEqual(backend.get_recycle_bin_status(), RecycleBinStatus(0, 0))

        # Already empty returns immediately without confirmation
        already = action.execute({}, ctx, confirmed=False)
        self.assertTrue(already.ok)
        self.assertFalse(already.requires_confirmation)
        self.assertIn("allerede tom", already.message_no)

    def test_screenshot_for_family_action_and_save_helper(self) -> None:
        from datetime import datetime
        from actions.base import ActionContext
        from actions.everyday_actions import (
            ScreenshotForFamilyAction,
            build_family_screenshot_path,
            format_family_screenshot_saved_no,
            save_family_screenshot_bytes,
        )
        from platform_layer.mock_backend import MockBackend

        with tempfile.TemporaryDirectory() as tmp:
            demo_root = Path(tmp)
            backend = MockBackend(demo_root=demo_root)
            ctx = ActionContext(backend=backend, catalog={}, user_prefs={})
            action = ScreenshotForFamilyAction()

            res = action.execute({}, ctx, confirmed=False)
            self.assertTrue(res.ok)
            self.assertFalse(res.requires_confirmation)
            self.assertEqual(res.data.get("ui_event"), "capture_family_screenshot")
            self.assertIn("EnkelPC-skjermbilder", str(res.data.get("save_dir")))

            fixed_now = datetime(2026, 12, 21, 22, 5, 12)
            pics = backend.get_known_folder("pictures")
            expected = build_family_screenshot_path(pics, now=fixed_now)
            self.assertEqual(expected.name, "Skjermbilde_2026-12-21_22-05-12.png")
            self.assertEqual(expected.parent.name, "EnkelPC-skjermbilder")

            saved = save_family_screenshot_bytes(b"\x89PNG\r\n\x1a\nFAKE", pics, now=fixed_now)
            self.assertEqual(saved, expected)
            self.assertTrue(saved.is_file())
            msg = format_family_screenshot_saved_no(saved)
            self.assertIn("Ctrl + V", msg)
            self.assertIn(str(saved), msg)

    def test_saved_passwords_are_explained_not_launched(self) -> None:
        from actions.base import ActionContext
        from actions.registry import ActionRegistry
        from ai.gemini_provider import build_command_system_prompt
        from ai.local_router import route_command_locally
        from config.settings import ACTION_SAFETY_LEVELS
        from platform_layer.base import BROWSER_PASSWORDS_GUIDE_NO
        from platform_layer.mock_backend import MockBackend

        # Edge blocks edge:// URLs from the command line, so the launch action must be gone everywhere.
        self.assertIsNone(ActionRegistry().get("open_browser_passwords"))
        self.assertNotIn("open_browser_passwords", ACTION_SAFETY_LEVELS)
        prompt = build_command_system_prompt()
        self.assertNotIn("open_browser_passwords", prompt)
        self.assertIn("hvilket brukernavn har jeg på Netflix?", prompt)
        self.assertIn("aldri skal deles i chatten", prompt)
        self.assertIn("lagrer ALDRI passord", prompt)
        self.assertFalse(hasattr(MockBackend, "open_browser_passwords"))
        for phrase in ("vis lagrede passord", "jeg vil se passordene mine", "åpne passord i Chrome"):
            intent = route_command_locally(phrase)
            self.assertEqual(intent.action, "reply", phrase)
            self.assertEqual(intent.reply_no, BROWSER_PASSWORDS_GUIDE_NO)
        for word in ("Edge", "Chrome", "Firefox", "aldri"):
            self.assertIn(word, BROWSER_PASSWORDS_GUIDE_NO)
        res = ActionRegistry().get("open_setting").execute({"setting": "passwords"}, ActionContext(backend=MockBackend(), catalog={}, user_prefs={}))
        self.assertTrue(res.ok)
        self.assertEqual(res.message_no, BROWSER_PASSWORDS_GUIDE_NO)

    def test_close_hung_app_suggests_clean_short_example_name(self) -> None:
        from actions.base import ActionContext
        from actions.everyday_actions import CloseHungAppAction, _short_app_name
        from platform_layer.base import RunningAppInfo
        from platform_layer.mock_backend import MockBackend

        edge = RunningAppInfo(pid=901, process_name="msedge.exe",
                              window_title="Dyreparken and 108 more pages - Personal - Microsoft\u200b Edge", responding=True)
        other = RunningAppInfo(pid=902, process_name="Video.UI.exe", window_title="Movies & TV", responding=True)
        long_title = RunningAppInfo(pid=903, process_name="foo.exe", window_title="Some very long document name.txt - FooEditor", responding=True)
        self.assertEqual(_short_app_name(edge), "Microsoft Edge")
        self.assertEqual(_short_app_name(long_title), "FooEditor")

        backend = MockBackend()
        backend.list_user_window_apps = lambda: [edge, other]  # type: ignore[method-assign]
        ctx = ActionContext(backend=backend, catalog={}, user_prefs={})
        action = CloseHungAppAction()
        listed = action.execute({"target": ""}, ctx)
        self.assertIn("Skriv for eksempel «Lukk Microsoft Edge»", listed.message_no)
        for query in ("Microsoft Edge", "msedge", "msedge.exe", "Dyreparken"):
            res = action.execute({"target": query}, ctx)
            self.assertTrue(res.requires_confirmation, query)
            self.assertEqual(res.pending_params.get("pid"), 901, query)

    def test_everyday_registry_prompt_and_conservative_offline_fallback(self) -> None:
        from actions.registry import ActionRegistry
        from ai.gemini_provider import build_command_system_prompt, normalize_gemini_intent
        from ai.local_router import RoutedIntent, route_command_locally
        from config.settings import ACTION_SAFETY_LEVELS

        registry = ActionRegistry()
        for name, expected_level in (
            ("close_hung_app", 2),
            ("empty_recycle_bin", 2),
            ("screenshot_for_family", 1),
        ):
            act = registry.get(name)
            self.assertIsNotNone(act, f"{name} must be registered")
            self.assertEqual(act.safety_level, expected_level)
            self.assertEqual(ACTION_SAFETY_LEVELS[name], expected_level)

        prompt = build_command_system_prompt()
        for name in ("close_hung_app", "empty_recycle_bin", "screenshot_for_family"):
            self.assertIn(name, prompt)

        # Gemini normalization preserves all 4 actions cleanly
        local_stub = RoutedIntent(action="reply", reply_no="fallback")
        for action_name, params in (
            ("close_hung_app", {"target": "Notepad"}),
            ("empty_recycle_bin", {}),
            ("screenshot_for_family", {}),
        ):
            norm = normalize_gemini_intent({"action": action_name, "params": params, "reply_no": ""}, "test", local_stub)
            self.assertEqual(norm.action, action_name)
            self.assertEqual(norm.params, params)

        # Conservative offline fallback matches explicit commands
        self.assertEqual(route_command_locally("tøm papirkurven").action, "empty_recycle_bin")
        self.assertEqual(route_command_locally("lukk program som har hengt seg").action, "close_hung_app")
        self.assertEqual(route_command_locally("ta skjermbilde til familien").action, "screenshot_for_family")
        self.assertEqual(route_command_locally("vis lagrede passord").action, "reply")

        # General questions NEVER falsely trigger actions
        self.assertEqual(route_command_locally("hvordan tar man skjermbilde?").action, "reply")
        self.assertEqual(route_command_locally("hvordan fungerer papirkurven?").action, "reply")
        self.assertEqual(route_command_locally("hvorfor henger programmer seg på pc?").action, "reply")


class VoiceAndSpeechTests(unittest.TestCase):
    """Tests for modular Norwegian speech-to-text, text-to-speech, audio helpers, and UI controls."""

    def test_prepare_text_for_speech_cleans_markdown_urls_and_paths(self) -> None:
        from voice.text_cleanup import prepare_text_for_speech

        raw = (
            "### Hei du!\n"
            "• Åpnet **Bilder** (C:\\Users\\kimar\\OneDrive\\Bilder\\Skjermbilde.png).\n"
            "- Se nyheter på [VG Nett](https://www.vg.no/nyheter) eller https://www.nrk.no/norge.\n"
            "Trykk `Ctrl + V` og *slapp av* (https://example.com/hidden)."
        )
        cleaned = prepare_text_for_speech(raw)
        self.assertIn("Hei du!", cleaned)
        self.assertIn("Åpnet Bilder.", cleaned)
        self.assertIn("VG Nett", cleaned)
        self.assertIn("nrk.no", cleaned)
        self.assertIn("Ctrl + V", cleaned)
        self.assertIn("slapp av", cleaned)
        for forbidden in ("**", "###", "•", "C:\\Users", "https://", "`", "example.com"):
            self.assertNotIn(forbidden, cleaned)

        bare_path = prepare_text_for_speech("Lagret i C:\\Users\\kimar\\OneDrive\\Bilder\\test.png")
        self.assertNotIn("C:\\Users", bare_path)
        self.assertIn("mappen på datamaskinen", bare_path)
        self.assertEqual(prepare_text_for_speech("   "), "")

    def test_pcm16_to_wav_bytes_and_silence_detection(self) -> None:
        import io
        import struct
        import wave
        from voice.audio_io import is_audio_too_quiet, pcm16_to_wav_bytes

        # 0.5 s of audible 16 kHz mono Int16 samples
        samples = [int(4000 if (i % 16) < 8 else -4000) for i in range(8000)]
        pcm = struct.pack(f"<{len(samples)}h", *samples)
        wav = pcm16_to_wav_bytes(pcm, sample_rate=16000, channels=1)

        self.assertTrue(wav.startswith(b"RIFF"))
        with wave.open(io.BytesIO(wav), "rb") as wf:
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getsampwidth(), 2)
            self.assertEqual(wf.getframerate(), 16000)
            self.assertEqual(wf.getnframes(), 8000)

        self.assertFalse(is_audio_too_quiet(pcm))
        silent_pcm = b"\x00\x00" * 4000
        self.assertTrue(is_audio_too_quiet(silent_pcm))

    def test_gemini_stt_success_guards_and_503_retry(self) -> None:
        from voice.stt import GeminiSpeechToText, NO_API_KEY_STT_ERROR_NO, NO_SPEECH_ERROR_NO

        stt = GeminiSpeechToText()
        stt.RETRY_DELAYS = (0.0, 0.0)
        dummy_wav = b"RIFF" + (b"\x01" * 2000)

        # Too-short / empty audio guard
        empty_res = stt.transcribe(b"")
        self.assertFalse(empty_res.ok)
        self.assertEqual(empty_res.error_no, NO_SPEECH_ERROR_NO)

        # Missing API key guard
        with mock.patch("voice.stt.get_gemini_api_key", return_value=""):
            nokey_res = stt.transcribe(dummy_wav)
            self.assertFalse(nokey_res.ok)
            self.assertEqual(nokey_res.error_no, NO_API_KEY_STT_ERROR_NO)

        # Mocked 503 -> 200 retry succeeds and strips stray quotes
        calls = {"count": 0}

        class FakeResp:
            def __init__(self, status_code: int, body: dict):
                self.status_code = status_code
                self._body = body

            def json(self) -> dict:
                return self._body

        def fake_post(url: str, json: dict, timeout: int, headers: dict | None = None):
            calls["count"] += 1
            self.assertIn("generateContent", url)
            # The API key must travel in a header, never in the URL query string.
            self.assertNotIn("key=", url)
            self.assertNotIn("fake-key", url)
            self.assertEqual((headers or {}).get("x-goog-api-key"), "fake-key")
            parts = json["contents"][0]["parts"]
            self.assertEqual(parts[1]["inline_data"]["mime_type"], "audio/wav")
            if calls["count"] == 1:
                return FakeResp(503, {})
            return FakeResp(
                200,
                {"candidates": [{"content": {"parts": [{"text": '«Jeg vil lese VG»'}]}}]},
            )

        with (
            mock.patch("voice.stt.get_gemini_api_key", return_value="fake-key"),
            mock.patch("voice.stt.get_gemini_model", return_value="gemini-2.5-flash"),
            mock.patch("requests.post", side_effect=fake_post),
        ):
            ok_res = stt.transcribe(dummy_wav)
            self.assertTrue(ok_res.ok)
            self.assertEqual(ok_res.text, "Jeg vil lese VG")
            self.assertEqual(calls["count"], 2)

    def test_composite_tts_primary_and_fallback(self) -> None:
        from voice.tts import CompositeTextToSpeech, SpeechAudioResult, TextToSpeechProvider

        class StubTTS(TextToSpeechProvider):
            def __init__(self, result: SpeechAudioResult) -> None:
                self.result = result
                self.calls = 0

            def synthesize(self, text: str, voice: str = "nb-NO-PernilleNeural") -> SpeechAudioResult:
                self.calls += 1
                return self.result

        # Primary succeeds -> fallback not called
        p_ok = StubTTS(SpeechAudioResult(ok=True, audio_bytes=b"ID3mp3data", audio_format="mp3", provider="edge-tts"))
        f_ok = StubTTS(SpeechAudioResult(ok=True, audio_bytes=b"RIFFwav", audio_format="wav", provider="windows-sapi"))
        comp1 = CompositeTextToSpeech(primary=p_ok, fallback=f_ok)
        res1 = comp1.synthesize("Hei på deg!")
        self.assertTrue(res1.ok)
        self.assertEqual(res1.provider, "edge-tts")
        self.assertEqual(p_ok.calls, 1)
        self.assertEqual(f_ok.calls, 0)

        # Primary fails -> falls back cleanly
        p_fail = StubTTS(SpeechAudioResult(ok=False, error_no="offline", provider="edge-tts"))
        comp2 = CompositeTextToSpeech(primary=p_fail, fallback=f_ok)
        res2 = comp2.synthesize("Hei på deg!")
        self.assertTrue(res2.ok)
        self.assertEqual(res2.provider, "windows-sapi")
        self.assertEqual(res2.audio_format, "wav")
        self.assertEqual(f_ok.calls, 1)

        # Empty text -> clean error without calling providers
        p_unused = StubTTS(SpeechAudioResult(ok=True, audio_bytes=b"x", provider="edge-tts"))
        comp3 = CompositeTextToSpeech(primary=p_unused, fallback=f_ok)
        res3 = comp3.synthesize("   ")
        self.assertFalse(res3.ok)
        self.assertEqual(p_unused.calls, 0)

    def test_edge_tts_retries_transient_failure_and_chunks_long_text(self) -> None:
        from voice import tts as tts_mod

        long_text = "\n\n".join(
            f"Avsnitt {i}: Dette er en lang norsk forklaring med æ, ø og å & <tegn>. Den skal leses opp trygt."
            for i in range(20)
        )
        calls: list[str] = []
        failures = {"left": 1}

        async def fake_collect(chunk: str, voice: str) -> bytes:
            calls.append(chunk)
            if failures["left"] > 0:
                failures["left"] -= 1
                raise RuntimeError("close code 1006")
            return b"MP3" + str(len(calls)).encode()

        sleeps: list[float] = []
        edge = tts_mod.EdgeTextToSpeech(max_chunk_chars=400, sleep=sleeps.append)
        with mock.patch.object(tts_mod.EdgeTextToSpeech, "_collect_mp3", staticmethod(fake_collect)):
            res = edge.synthesize(long_text)
        self.assertTrue(res.ok)
        self.assertEqual(res.provider, "edge-tts")
        self.assertEqual(sleeps, [0.4])
        self.assertGreater(len(calls), 3)
        self.assertTrue(all(len(c) <= 400 for c in calls))
        self.assertTrue(res.audio_bytes.startswith(b"MP3"))

        # Persistent failure -> retried max_attempts times, then clean error.
        async def always_fail(chunk: str, voice: str) -> bytes:
            raise RuntimeError("close code 1006")

        sleeps2: list[float] = []
        edge2 = tts_mod.EdgeTextToSpeech(max_attempts=3, backoff_seconds=(0.4, 1.0), sleep=sleeps2.append)
        with mock.patch.object(tts_mod.EdgeTextToSpeech, "_collect_mp3", staticmethod(always_fail)):
            res2 = edge2.synthesize("Hei på deg!")
        self.assertFalse(res2.ok)
        self.assertEqual(sleeps2, [0.4, 1.0])

    def test_split_text_for_speech_keeps_all_words(self) -> None:
        from voice.tts import split_text_for_speech

        text = "Første setning. " * 120 + "Ord" * 0 + "Siste setning!"
        chunks = split_text_for_speech(text, 300)
        self.assertTrue(all(len(c) <= 300 for c in chunks))
        self.assertEqual(" ".join(chunks).split(), text.split())
        self.assertEqual(split_text_for_speech("  "), [])

    def test_windows_fallback_refuses_non_norwegian_voice(self) -> None:
        from voice import tts as tts_mod

        win = tts_mod.WindowsFallbackTextToSpeech()
        with mock.patch.object(tts_mod.WindowsFallbackTextToSpeech, "is_available", new_callable=mock.PropertyMock, return_value=True), \
             mock.patch.object(win, "installed_voice_cultures", return_value=["en-US", "en-GB"]), \
             mock.patch.object(win, "_run_powershell") as run_ps:
            res = win.synthesize("Hei, dette er norsk tekst.")
        self.assertFalse(res.ok)
        self.assertEqual(res.error_no, tts_mod.TTS_NO_NORWEGIAN_WINDOWS_VOICE_NO)
        run_ps.assert_not_called()
        self.assertTrue(tts_mod._is_norwegian_culture("nb-NO"))
        self.assertTrue(tts_mod._is_norwegian_culture("nn-NO"))
        self.assertFalse(tts_mod._is_norwegian_culture("en-US"))
        self.assertFalse(tts_mod._is_norwegian_culture("nl-NL"))

    def test_composite_tts_norwegian_error_when_no_norwegian_fallback(self) -> None:
        from voice import tts as tts_mod

        class FailingEdge(tts_mod.TextToSpeechProvider):
            def synthesize(self, text: str, voice: str = "nb-NO-PernilleNeural") -> tts_mod.SpeechAudioResult:
                return tts_mod.SpeechAudioResult(ok=False, error_no="offline", provider="edge-tts")

        win = tts_mod.WindowsFallbackTextToSpeech()
        comp = tts_mod.CompositeTextToSpeech(primary=FailingEdge(), fallback=win)
        with mock.patch.object(tts_mod.WindowsFallbackTextToSpeech, "is_available", new_callable=mock.PropertyMock, return_value=True), \
             mock.patch.object(win, "installed_voice_cultures", return_value=["en-US"]), \
             mock.patch.object(win, "_run_powershell") as run_ps:
            res = comp.synthesize("Hei på deg!")
        self.assertFalse(res.ok)
        self.assertEqual(res.error_no, tts_mod.TTS_NORWEGIAN_VOICE_UNAVAILABLE_NO)
        self.assertEqual(res.audio_bytes, b"")
        run_ps.assert_not_called()

    def test_home_view_voice_and_read_aloud_controls(self) -> None:
        from PySide6.QtWidgets import QApplication
        from ui.home_view import HomeView

        app = QApplication.instance() or QApplication([])
        view = HomeView()
        self.assertIn("Snakk", view._voice_btn.text())

        # Recording -> transcribing -> insert transcribed text without auto-sending
        submitted: list[str] = []
        view.command_submitted.connect(submitted.append)
        view.set_voice_state("recording")
        self.assertIn("Stopp", view._voice_btn.text())
        self.assertEqual(view._voice_btn.objectName(), "VoiceRecordButton")
        self.assertTrue(view._voice_status.isVisibleTo(view))

        view.set_voice_state("transcribing")
        self.assertFalse(view._voice_btn.isEnabled())

        view.insert_transcribed_text("Åpne VG")
        self.assertEqual(view._cmd_input.text(), "Åpne VG")
        self.assertEqual(submitted, [])
        self.assertTrue(view._voice_btn.isEnabled())

        # Assistant bubbles always have a Les opp button, and only one can be active at a time
        view.append_message("Du", "Hei")
        r1 = view.append_message("EnkelPC", "Første svar")
        view.append_message("Du", "Neste")
        r2 = view.append_message("EnkelPC", "Andre svar")

        self.assertIn("Les opp", r1.speak_btn.text())
        self.assertIn("Les opp", r2.speak_btn.text())
        self.assertTrue(r1.action_row.isVisibleTo(view))
        self.assertTrue(r2.action_row.isVisibleTo(view))

        view.set_speaking_message(r1, "playing")
        self.assertIn("Stopp opplesing", r1.speak_btn.text())
        self.assertIn("Les opp", r2.speak_btn.text())

        view.set_speaking_message(r2, "loading")
        self.assertIn("Les opp", r1.speak_btn.text())
        self.assertIn("Klargjør lyd", r2.speak_btn.text())
        self.assertFalse(r2.speak_btn.isEnabled())

        view.set_speaking_message(None, "idle")
        self.assertIn("Les opp", r2.speak_btn.text())
        self.assertTrue(r2.speak_btn.isEnabled())
        view.deleteLater()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()



class DeletedQtWorkerRegressionTests(unittest.TestCase):
    """Clicking Snakk/Les opp after a worker was deleteLater()'d must never raise RuntimeError."""

    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _finished_deleted_worker(self, worker):
        from PySide6.QtCore import QCoreApplication, QEvent
        worker.finished.connect(worker.deleteLater)
        worker.start()
        worker.wait(5000)
        for _ in range(5):
            self.app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        return worker

    def test_deleted_stt_and_tts_workers_never_raise(self) -> None:
        import shiboken6
        from types import SimpleNamespace
        from ui.main_window import (
            MainWindow, SpeechToTextWorker, TextToSpeechWorker, _is_worker_running,
        )

        class _Stt:
            def transcribe(self, wav):
                raise RuntimeError("boom")

        class _Tts:
            def synthesize(self, text):
                raise RuntimeError("boom")

        stt = self._finished_deleted_worker(SpeechToTextWorker(_Stt(), b""))
        tts = self._finished_deleted_worker(TextToSpeechWorker(_Tts(), "hei", 1))
        self.assertFalse(shiboken6.isValid(stt))
        self.assertFalse(shiboken6.isValid(tts))
        self.assertFalse(_is_worker_running(stt))
        self.assertFalse(_is_worker_running(tts))
        self.assertFalse(_is_worker_running(None))

        started = []
        fake = SimpleNamespace(
            mic_recorder=SimpleNamespace(is_recording=False, start=lambda: started.append(1), stop=lambda: None),
            _stt_worker=stt, _tts_worker=tts, _status_worker=stt, _action_worker=tts, _file_worker=stt,
            _stop_speech_playback=lambda: None,
        )
        for _ in range(3):
            MainWindow._toggle_voice_recording(fake)
        self.assertEqual(len(started), 3)
        MainWindow.wait_for_workers(fake, timeout_ms=10)

        MainWindow._clear_worker(fake, "_stt_worker", stt)
        MainWindow._clear_worker(fake, "_tts_worker", object())
        self.assertIsNone(fake._stt_worker)
        self.assertIs(fake._tts_worker, tts)



class SafetyViewWordingTests(unittest.TestCase):
    def test_safety_view_wording_and_screen_check_signal(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication, QLabel, QPushButton
        app = QApplication.instance() or QApplication([])
        from ui.safety_view import SafetyView

        view = SafetyView()
        labels = [w.text() for w in view.findChildren(QLabel)]
        buttons = {b.text(): b for b in view.findChildren(QPushButton)}
        self.assertIn("Lim inn en mistenkelig e-post, melding eller lenke", labels)
        self.assertFalse(any("Lim inn melding, SMS" in t for t in labels))
        self.assertIn("Sjekk det som er på skjermen min", buttons)
        self.assertFalse(any("Velg bilde" in t or "Last opp" in t for t in buttons))
        hits: list[bool] = []
        view.screen_check_requested.connect(lambda: hits.append(True))
        buttons["Sjekk det som er på skjermen min"].click()
        self.assertEqual(hits, [True])
        view.deleteLater()
        app.processEvents()

    def test_main_window_wires_screen_check_to_explain_flow(self) -> None:
        src = Path(__file__).resolve().parents[1].joinpath("ui", "main_window.py").read_text(encoding="utf-8")
        self.assertIn("safety_view.screen_check_requested.connect(lambda: self.start_screen_explain(from_query=False))", src)
