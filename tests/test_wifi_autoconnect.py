"""Tests for automatic reconnect after Wi-Fi is on but the PC is disconnected (EB-35)."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from actions.base import ActionContext
from actions.registry import ActionRegistry
from platform_layer.base import ActionOutcome
from platform_layer.mock_backend import MockBackend
from platform_layer.wifi_select import (
    parse_wlan_event_profile,
    VisibleNetwork,
    choose_best_saved_network,
    parse_netsh_networks_bssid,
)

SAVED = ["Telia-5GHZ", "Telia-1D85CE", "Moes", "Skynet5ghz"]

NETSH_EN = """
Interface name : Wi-Fi
There are 3 networks currently visible.

SSID 1 : Telia-1D85CE
    Network type            : Infrastructure
    Authentication          : WPA2-Personal
    Encryption              : CCMP
    BSSID 1                 : 00:11:22:33:44:55
         Signal             : 90%
         Radio type         : 802.11n
         Band               : 2.4 GHz
         Channel            : 6

SSID 2 : Telia-5GHZ
    Network type            : Infrastructure
    Authentication          : WPA2-Personal
    Encryption              : CCMP
    BSSID 1                 : 00:11:22:33:44:56
         Signal             : 40%
         Radio type         : 802.11ac
         Band               : 5 GHz
         Channel            : 36
    BSSID 2                 : 00:11:22:33:44:57
         Signal             : 70%
         Radio type         : 802.11ac
         Band               : 5 GHz
         Channel            : 100

SSID 3 :
    Network type            : Infrastructure
    BSSID 1                 : 00:11:22:33:44:58
         Signal             : 99%
         Band               : 5 GHz
         Channel            : 44
"""

NETSH_NO = """
Grensesnittnavn: Wi-Fi
Det er 2 nettverk synlige.

SSID 1 : Hjemme
    Nettverkstype           : Infrastruktur
    BSSID 1                 : 00:11:22:33:44:55
         Signal             : 55%
         Radiotype          : 802.11n
         Kanal              : 11

SSID 2 : Hjemme5ghz
    Nettverkstype           : Infrastruktur
    BSSID 1                 : 00:11:22:33:44:56
         Signal             : 55%
         Radiotype          : 802.11ac
         Kanal              : 44
"""


class TestNetshBssidParser(unittest.TestCase):
    def test_english_output_signal_and_band(self) -> None:
        nets = {n.ssid: n for n in parse_netsh_networks_bssid(NETSH_EN)}
        self.assertEqual(set(nets), {"Telia-1D85CE", "Telia-5GHZ"})  # hidden SSID skipped
        self.assertEqual(nets["Telia-1D85CE"].signal_percent, 90)
        self.assertEqual(nets["Telia-1D85CE"].band, "2,4 GHz")
        self.assertEqual(nets["Telia-5GHZ"].signal_percent, 70)  # strongest BSSID
        self.assertEqual(nets["Telia-5GHZ"].band, "5 GHz")

    def test_norwegian_output_band_from_channel(self) -> None:
        nets = {n.ssid: n for n in parse_netsh_networks_bssid(NETSH_NO)}
        self.assertEqual(nets["Hjemme"].band, "2,4 GHz")
        self.assertEqual(nets["Hjemme5ghz"].band, "5 GHz")

    def test_empty_output(self) -> None:
        self.assertEqual(parse_netsh_networks_bssid(""), [])


class TestChooseBestSavedNetwork(unittest.TestCase):
    def test_strongest_signal_wins(self) -> None:
        visible = [VisibleNetwork("Telia-5GHZ", 50, "5 GHz"), VisibleNetwork("Moes", 80, "2,4 GHz")]
        best, cands = choose_best_saved_network(SAVED, visible)
        self.assertEqual(best, "Moes")
        self.assertEqual(cands, ["Telia-5GHZ", "Moes"])

    def test_tie_prefers_5ghz_by_band(self) -> None:
        visible = [VisibleNetwork("Telia-1D85CE", 70, "2,4 GHz"), VisibleNetwork("Moes", 70, "5 GHz")]
        best, _ = choose_best_saved_network(SAVED, visible)
        self.assertEqual(best, "Moes")

    def test_tie_prefers_5ghz_by_name_when_band_unknown(self) -> None:
        best, _ = choose_best_saved_network(SAVED, ["Telia-1D85CE", "Telia-5GHZ"])
        self.assertEqual(best, "Telia-5GHZ")

    def test_unsaved_networks_are_ignored(self) -> None:
        visible = [VisibleNetwork("Naboens-WiFi", 99, "5 GHz"), VisibleNetwork("Telia-1D85CE", 30)]
        best, cands = choose_best_saved_network(SAVED, visible)
        self.assertEqual(best, "Telia-1D85CE")
        self.assertEqual(cands, ["Telia-1D85CE"])

    def test_last_used_preferred_when_visible(self) -> None:
        visible = [VisibleNetwork("Telia-5GHZ", 90, "5 GHz"), VisibleNetwork("Moes", 40)]
        self.assertEqual(choose_best_saved_network(SAVED, visible, last_used="Moes")[0], "Moes")
        # Not visible -> ignored
        self.assertEqual(choose_best_saved_network(SAVED, visible, last_used="Skynet5ghz")[0], "Telia-5GHZ")

    def test_none_visible(self) -> None:
        self.assertEqual(choose_best_saved_network(SAVED, [VisibleNetwork("Naboens-WiFi", 99)]), ("", []))
        self.assertEqual(choose_best_saved_network(SAVED, []), ("", []))


class TestTurnOnWifiAutoConnect(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = MockBackend()
        self.reg = ActionRegistry()
        self.ctx = ActionContext(backend=self.backend, catalog={}, user_prefs={})
        # Fake clock: sleep() advances monotonic time, so waiting loops finish instantly.
        self.clock = {"t": 1000.0}

        def fake_sleep(seconds: float) -> None:
            self.clock["t"] += max(0.0, float(seconds))

        for target, kwargs in (
            ("actions.core_actions.time.sleep", {"side_effect": fake_sleep}),
            ("actions.core_actions.time.monotonic", {"side_effect": lambda: self.clock["t"]}),
        ):
            patcher = mock.patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _disconnect(self, radio: str = "on") -> None:
        self.backend._wifi_radio = radio
        self.backend._wifi_connected = False
        self.backend._saved_wifi = list(SAVED)

    def _connected_to(self) -> list[str]:
        return [a[1] for a in self.backend.recorded_actions if a[0] == "connect_wifi"]

    def test_radio_on_disconnected_connects_to_best_saved(self) -> None:
        self._disconnect()
        self.backend._visible_wifi = ["Telia-1D85CE", "Telia-5GHZ", "Naboens-WiFi"]
        res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertTrue(res.ok)
        self.assertFalse(res.requires_confirmation)
        self.assertEqual(self._connected_to(), ["Telia-5GHZ"])
        self.assertEqual(res.message_no.split("\n")[0], "Wi-Fi er på, og PC-en er koblet til «Telia-5GHZ».")
        self.assertIn("bytt nettverk til Telia-1D85CE", res.message_no)
        self.assertNotIn("\\n", res.message_no)

    def test_prefers_strongest_then_5ghz(self) -> None:
        self._disconnect()
        self.backend._visible_wifi = ["Telia-5GHZ", "Moes"]
        self.backend._wifi_details = [
            VisibleNetwork("Telia-5GHZ", 30, "5 GHz"),
            VisibleNetwork("Moes", 85, "2,4 GHz"),
        ]
        res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertTrue(res.ok)
        self.assertEqual(self._connected_to(), ["Moes"])

        self.doCleanups()
        self.setUp()
        self._disconnect()
        self.backend._visible_wifi = ["Telia-1D85CE", "Skynet5ghz"]
        self.backend._wifi_details = [
            VisibleNetwork("Telia-1D85CE", 60, "2,4 GHz"),
            VisibleNetwork("Skynet5ghz", 60, "5 GHz"),
        ]
        res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertEqual(self._connected_to(), ["Skynet5ghz"])

    def test_single_visible_saved_has_no_switch_hint(self) -> None:
        self._disconnect()
        self.backend._visible_wifi = ["Moes", "Naboens-WiFi"]
        res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertEqual(res.message_no, "Wi-Fi er på, og PC-en er koblet til «Moes».")

    def test_radio_off_then_on_but_not_reconnected_auto_connects(self) -> None:
        self._disconnect(radio="off")
        self.backend._current_wifi = ""  # turning the radio on does not reconnect
        self.backend._visible_wifi = ["Telia-1D85CE", "Telia-5GHZ"]
        res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertTrue(res.ok)
        self.assertEqual(self.backend.get_wifi_radio_state(), "on")
        self.assertEqual(self._connected_to(), ["Telia-5GHZ"])
        self.assertTrue(res.message_no.startswith("Jeg har slått på Wi-Fi, og PC-en er koblet til «Telia-5GHZ»."))

    def test_windows_reconnects_by_itself_no_connect_call(self) -> None:
        self._disconnect()
        original = self.backend.get_wifi_status
        calls = {"n": 0}

        def status():
            calls["n"] += 1
            if calls["n"] >= 3:
                self.backend._wifi_connected = True
            return original()

        with mock.patch.object(self.backend, "get_wifi_status", side_effect=status):
            res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertTrue(res.ok)
        self.assertEqual(self._connected_to(), [])
        self.assertIn("Telia-5GHZ", res.message_no)

    def test_no_saved_network_visible_tries_saved_fallback(self) -> None:
        # Only an unknown network is visible: the fallback still tries saved profiles.
        self._disconnect()
        self.backend._visible_wifi = ["Naboens-WiFi"]
        res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertEqual(self._connected_to(), ["Telia-5GHZ"])
        self.assertTrue(res.ok)
        self.assertIn("PC-en er koblet til", res.message_no)

    def test_no_saved_network_visible_and_fallback_fails_message(self) -> None:
        self._disconnect()
        self.backend._visible_wifi = ["Naboens-WiFi"]
        fail = ActionOutcome(ok=False, message_no="ikke tilgjengelig")
        with mock.patch.object(self.backend, "connect_wifi", return_value=fail) as m:
            res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertEqual([c.args[0] for c in m.call_args_list], ["Telia-5GHZ", "Skynet5ghz", "Telia-1D85CE"])
        self.assertIn("innenfor rekkevidde", res.message_no)
        self.assertIn("Lagrede Wi-Fi-nettverk", res.message_no)
        self.assertNotIn("\\n", res.message_no)
        self.assertIn("\n", res.message_no)

    def test_connect_failure_is_friendly(self) -> None:
        self._disconnect()
        self.backend._visible_wifi = ["Telia-5GHZ"]
        fail = ActionOutcome(ok=False, message_no="Function WlanConnect returns error 1234: raw")
        with mock.patch.object(self.backend, "connect_wifi", return_value=fail):
            res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertFalse(res.ok)
        self.assertIn("fikk dessverre ikke koblet", res.message_no)
        self.assertIn("Telia-5GHZ", res.message_no)
        self.assertNotIn("WlanConnect", res.message_no)
        self.assertNotIn("1234", res.message_no)
        self.assertNotIn("\\n", res.message_no)

    def test_connect_reports_ok_but_never_connects(self) -> None:
        self._disconnect()
        self.backend._visible_wifi = ["Telia-5GHZ"]
        ok = ActionOutcome(ok=True, message_no="Koblet til")
        with mock.patch.object(self.backend, "connect_wifi", return_value=ok):
            res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertFalse(res.ok)
        self.assertIn("fikk dessverre ikke koblet", res.message_no)

    def test_connect_raises_is_friendly(self) -> None:
        self._disconnect()
        self.backend._visible_wifi = ["Telia-5GHZ"]
        with mock.patch.object(self.backend, "connect_wifi", side_effect=RuntimeError("boom")):
            res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertFalse(res.ok)
        self.assertNotIn("boom", res.message_no)

    def test_already_connected_unchanged(self) -> None:
        res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertIn("allerede på", res.message_no)
        self.assertEqual(self._connected_to(), [])


class TestNoLiteralBackslashN(unittest.TestCase):
    def test_source_has_no_double_escaped_newline_in_user_strings(self) -> None:
        root = Path(__file__).resolve().parent.parent
        bad: list[str] = []
        for folder in ("actions", "ai", "ui", "platform_layer", "safety", "voice", "config"):
            for path in (root / folder).rglob("*.py"):
                for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                    if "\\\\n" in line:
                        bad.append(f"{path.name}:{i}")
        self.assertEqual(bad, [])

    def test_network_help_outputs_have_real_newlines(self) -> None:
        backend = MockBackend()
        reg = ActionRegistry()
        ctx = ActionContext(backend=backend, catalog={}, user_prefs={})
        backend._wifi_connected = False
        for action in ("network_help",):
            res = reg.execute(action, {}, ctx)
            self.assertNotIn("\\n", res.message_no)


class TestFreshScanAndFallback(unittest.TestCase):
    """EB-35b: empty/stale scan list after a manual disconnect."""

    def setUp(self) -> None:
        self.backend = MockBackend()
        self.reg = ActionRegistry()
        self.ctx = ActionContext(backend=self.backend, catalog={}, user_prefs={})
        self.clock = {"t": 1000.0}

        def fake_sleep(seconds: float) -> None:
            self.clock["t"] += max(0.0, float(seconds))

        for target, kwargs in (
            ("actions.core_actions.time.sleep", {"side_effect": fake_sleep}),
            ("actions.core_actions.time.monotonic", {"side_effect": lambda: self.clock["t"]}),
        ):
            patcher = mock.patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.backend._wifi_connected = False
        self.backend._saved_wifi = list(SAVED)
        self.backend._visible_wifi = []
        self.backend.get_last_used_wifi_profile = lambda: "Telia-5GHZ"

    def _connected_to(self) -> list[str]:
        return [a[1] for a in self.backend.recorded_actions if a[0] == "connect_wifi"]

    def test_empty_first_scan_then_populated_connects(self) -> None:
        calls = {"n": 0}

        def scan():
            calls["n"] += 1
            if calls["n"] < 3:
                return []
            return [VisibleNetwork("Telia-1D85CE", 80, "2,4 GHz"), VisibleNetwork("Telia-5GHZ", 95, "5 GHz")]

        with mock.patch.object(self.backend, "scan_visible_wifi_networks", side_effect=scan):
            res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertTrue(res.ok)
        self.assertIn(("request_wifi_scan", ""), self.backend.recorded_actions)
        self.assertGreaterEqual(calls["n"], 3)
        self.assertEqual(self._connected_to(), ["Telia-5GHZ"])
        self.assertIn("PC-en er koblet til «Telia-5GHZ»", res.message_no)

    def test_always_empty_scan_falls_back_to_last_used(self) -> None:
        # The mock refuses a normal connect to a network missing from its visible list,
        # like a stale cache; the forced fallback connect must still succeed.
        with mock.patch.object(self.backend, "scan_visible_wifi_networks", return_value=[]):
            res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertTrue(res.ok)
        self.assertEqual(self._connected_to(), ["Telia-5GHZ"])
        self.assertIn("Wi-Fi er på, og PC-en er koblet til «Telia-5GHZ».", res.message_no)
        self.assertNotIn("\\n", res.message_no)

    def test_fallback_tries_next_profiles_when_last_used_fails(self) -> None:
        original = self.backend.connect_wifi

        def connect(target, force=False):
            if target == "Telia-5GHZ":
                self.backend.recorded_actions.append(("connect_wifi", target))
                return ActionOutcome(ok=False, message_no="nei")
            return original(target, force=force)

        with mock.patch.object(self.backend, "scan_visible_wifi_networks", return_value=[]),                 mock.patch.object(self.backend, "connect_wifi", side_effect=connect):
            res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertTrue(res.ok)
        self.assertEqual(self._connected_to(), ["Telia-5GHZ", "Telia-1D85CE"])

    def test_all_fallback_attempts_fail_shows_message(self) -> None:
        fail = ActionOutcome(ok=False, message_no="WlanConnect error 1234")
        with mock.patch.object(self.backend, "scan_visible_wifi_networks", return_value=[]),                 mock.patch.object(self.backend, "connect_wifi", return_value=fail) as m:
            res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        attempts = [c.args[0] for c in m.call_args_list]
        self.assertEqual(attempts, ["Telia-5GHZ", "Telia-1D85CE", "Skynet5ghz"])
        self.assertTrue(all(c.kwargs.get("force") for c in m.call_args_list))
        self.assertIn("innenfor rekkevidde", res.message_no)
        self.assertIn("Lagrede Wi-Fi-nettverk", res.message_no)
        self.assertNotIn("1234", res.message_no)
        self.assertNotIn("WlanConnect", res.message_no)
        self.assertNotIn("\\n", res.message_no)
        self.assertIn("\n", res.message_no)
        # Bounded total waiting time (fake clock), well under ~20 s plus command overhead.
        self.assertLess(self.clock["t"] - 1000.0, 20.0)

    def test_fallback_order_helper(self) -> None:
        from platform_layer.wifi_select import fallback_saved_profiles

        saved = ["Moes", "Skynet", "Telia-1D85CE", "Telia-5GHZ", "Skynet5ghz"]
        self.assertEqual(
            fallback_saved_profiles(saved, last_used="Telia-5GHZ"),
            ["Telia-5GHZ", "Telia-1D85CE", "Skynet5ghz"],
        )
        self.assertEqual(fallback_saved_profiles(saved, last_used="")[0], "Telia-5GHZ")
        self.assertEqual(fallback_saved_profiles([], last_used="Telia-5GHZ"), [])


if __name__ == "__main__":
    unittest.main()


EVENT_XML = """<Event xmlns='http://schemas.microsoft.com/win/2004/08/events/event'><System><EventID>8001</EventID></System><EventData><Data Name='InterfaceGuid'>{3762ffb9}</Data><Data Name='ConnectionMode'>Manuell tilkobling med profil</Data><Data Name='ProfileName'>Telia-1D85CE</Data><Data Name='SSID'>Telia-1D85CE</Data></EventData></Event>"""


class TestLastUsedProfile(unittest.TestCase):
    def test_parse_event_xml(self) -> None:
        self.assertEqual(parse_wlan_event_profile(EVENT_XML), "Telia-1D85CE")
        self.assertEqual(parse_wlan_event_profile(""), "")
        self.assertEqual(parse_wlan_event_profile("not xml"), "")

    def test_action_prefers_last_used_when_visible(self) -> None:
        backend = MockBackend()
        reg = ActionRegistry()
        ctx = ActionContext(backend=backend, catalog={}, user_prefs={})
        backend._wifi_connected = False
        backend._saved_wifi = list(SAVED)
        backend._wifi_details = [VisibleNetwork("Telia-5GHZ", 95, "5 GHz"), VisibleNetwork("Telia-1D85CE", 60, "2,4 GHz")]
        backend._visible_wifi = ["Telia-5GHZ", "Telia-1D85CE"]
        backend.get_last_used_wifi_profile = lambda: "Telia-1D85CE"
        with mock.patch("actions.core_actions.time.sleep", return_value=None), mock.patch(
            "actions.core_actions.AUTO_CONNECT_WAIT_SECONDS", 0.0
        ):
            res = reg.execute("turn_on_wifi", {}, ctx)
        self.assertTrue(res.ok)
        self.assertEqual([a[1] for a in backend.recorded_actions if a[0] == "connect_wifi"], ["Telia-1D85CE"])
