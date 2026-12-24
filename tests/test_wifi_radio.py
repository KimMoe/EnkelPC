"""Tests for Wi-Fi radio state detection, turning Wi-Fi back on, routing, and Gemini guard."""

from __future__ import annotations

import unittest
from unittest import mock

from actions.base import ActionContext
from actions.registry import ActionRegistry
from ai.gemini_provider import normalize_gemini_intent
from ai.local_router import RoutedIntent, is_turn_on_wifi_request, route_command_locally
from config.settings import ACTION_SAFETY_LEVELS
from platform_layer import wifi_radio
from platform_layer.mock_backend import MockBackend


class TestWifiRadioHelpers(unittest.TestCase):
    def test_is_radio_off_error_recognizes_known_codes(self) -> None:
        self.assertTrue(
            wifi_radio.is_radio_off_error(
                "Function WlanGetAvailableNetworkList returns error 2150899714: "
                "The wireless local area network interface is powered down"
            )
        )
        self.assertTrue(wifi_radio.is_radio_off_error("HRESULT 0x80342002"))
        self.assertTrue(wifi_radio.is_radio_off_error("Radio is off"))
        self.assertFalse(wifi_radio.is_radio_off_error("Access denied"))
        self.assertFalse(wifi_radio.is_radio_off_error(""))

    def test_parse_radio_output_states(self) -> None:
        self.assertEqual(
            wifi_radio.parse_radio_output("access=Allowed\nwifi_count=1\nstate=On\n")["state"],
            wifi_radio.RADIO_ON,
        )
        self.assertEqual(
            wifi_radio.parse_radio_output("access=Allowed\nwifi_count=1\nstate=Off\n")["state"],
            wifi_radio.RADIO_OFF,
        )
        self.assertEqual(
            wifi_radio.parse_radio_output("access=Allowed\nwifi_count=1\nstate=Disabled\n")["state"],
            wifi_radio.RADIO_DISABLED,
        )
        self.assertEqual(
            wifi_radio.parse_radio_output("access=DeniedByUser\n")["state"],
            wifi_radio.RADIO_DENIED,
        )
        self.assertEqual(
            wifi_radio.parse_radio_output("access=Allowed\nwifi_count=0\n")["state"],
            wifi_radio.RADIO_NO_ADAPTER,
        )
        self.assertEqual(
            wifi_radio.parse_radio_output("error=timeout\n")["state"],
            wifi_radio.RADIO_UNKNOWN,
        )


class TestWifiRadioActions(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = MockBackend()
        self.reg = ActionRegistry()
        self.ctx = ActionContext(backend=self.backend, catalog={}, user_prefs={})

    def test_turn_on_wifi_is_level_1(self) -> None:
        self.assertEqual(ACTION_SAFETY_LEVELS.get("turn_on_wifi"), 1)

    def test_turn_on_wifi_from_off_to_on(self) -> None:
        self.backend._wifi_radio = "off"
        with mock.patch("actions.core_actions.time.sleep", return_value=None):
            res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertTrue(res.ok)
        self.assertFalse(res.requires_confirmation)
        self.assertEqual(self.backend.get_wifi_radio_state(), "on")
        self.assertIn("slått på Wi-Fi", res.message_no)
        self.assertIn("Telia-5GHZ", res.message_no)

    def test_turn_on_wifi_when_already_on_and_connected(self) -> None:
        self.backend._wifi_radio = "on"
        res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertTrue(res.ok)
        self.assertIn("allerede på", res.message_no)
        self.assertFalse(any(a[0] == "turn_on_wifi_radio" for a in self.backend.recorded_actions))

    def test_turn_on_wifi_when_disabled_opens_settings(self) -> None:
        self.backend._wifi_radio = "disabled"
        with mock.patch("actions.core_actions.time.sleep", return_value=None):
            res = self.reg.execute("turn_on_wifi", {}, self.ctx)
        self.assertFalse(res.ok)
        self.assertTrue(res.is_warning)
        self.assertIn("flymodus", res.message_no.lower())
        self.assertTrue(any(a[0] == "open_setting" and "network-wifi" in a[1] for a in self.backend.recorded_actions))

    def test_network_help_mentions_radio_off(self) -> None:
        self.backend._wifi_radio = "off"
        res = self.reg.execute("network_help", {}, self.ctx)
        self.assertTrue(res.ok)
        self.assertIn("slått av", res.message_no.lower())
        self.assertIn("skru på wi-fi", res.message_no.lower())

    def test_switch_wifi_when_radio_off_confirms_and_turns_on_first(self) -> None:
        self.backend._wifi_radio = "off"
        plan = self.reg.execute("switch_wifi", {"ssid": "Telia-1D85CE"}, self.ctx, confirmed=False)
        self.assertTrue(plan.ok)
        self.assertTrue(plan.requires_confirmation)
        self.assertIn("slått av", plan.message_no.lower())
        self.assertEqual(plan.pending_params.get("ssid"), "Telia-1D85CE")

        with mock.patch("actions.core_actions.time.sleep", return_value=None):
            done = self.reg.execute("switch_wifi", plan.pending_params, self.ctx, confirmed=True)
        self.assertTrue(done.ok)
        self.assertEqual(self.backend.get_wifi_radio_state(), "on")
        self.assertIn("Jeg slo på Wi-Fi først.", done.message_no)
        self.assertIn("Telia-1D85CE", done.message_no)


class TestWifiRadioRoutingAndGuard(unittest.TestCase):
    def test_local_router_turn_on_phrases(self) -> None:
        for phrase in (
            "skru på wifi",
            "slå på wi-fi",
            "kan du koble til nett",
            "koble til wifi",
            "Koble meg til nettet",
            "bytt til wifi",
        ):
            self.assertTrue(is_turn_on_wifi_request(phrase), phrase)
            intent = route_command_locally(phrase)
            self.assertEqual(intent.action, "turn_on_wifi", phrase)

    def test_local_router_keeps_real_ssids_as_switch_wifi(self) -> None:
        for phrase, expected_ssid in (
            ("bytt nettverk til telia 5g", "telia 5g"),
            ("koble til Moes", "Moes"),
            ("bytt til Telia-5GHZ", "Telia-5GHZ"),
        ):
            self.assertFalse(is_turn_on_wifi_request(phrase), phrase)
            intent = route_command_locally(phrase)
            self.assertEqual(intent.action, "switch_wifi", phrase)
            self.assertEqual(intent.params.get("ssid"), expected_ssid, phrase)

    def test_local_router_does_not_trigger_on_howto_or_settings(self) -> None:
        self.assertFalse(is_turn_on_wifi_request("hvordan slår jeg på wifi?"))
        self.assertFalse(is_turn_on_wifi_request("åpne wifi innstillinger"))

    def test_gemini_guard_overrides_misroutes_to_turn_on_wifi(self) -> None:
        fallback = RoutedIntent(action="reply", reply_no="fallback")
        for user_text, gem in (
            ("skru på wifi", {"action": "network_help", "params": {}, "reply_no": ""}),
            ("kan du koble til nett", {"action": "reply_only", "params": {}, "reply_no": "Sjekk innstillinger."}),
            ("koble til wifi", {"action": "switch_wifi", "params": {"ssid": "wifi"}, "reply_no": ""}),
            ("Koble meg til nettet", {"action": "switch_wifi", "params": {"ssid": "nettet"}, "reply_no": ""}),
        ):
            intent = normalize_gemini_intent(gem, user_text, fallback)
            self.assertEqual(intent.action, "turn_on_wifi", (user_text, gem))
            self.assertEqual(intent.params, {}, (user_text, gem))

    def test_gemini_guard_preserves_named_switch_wifi(self) -> None:
        fallback = RoutedIntent(action="reply", reply_no="fallback")
        intent = normalize_gemini_intent(
            {"action": "switch_wifi", "params": {"ssid": "Telia-5GHZ"}, "reply_no": ""},
            "bytt nettverk til telia 5g",
            fallback,
        )
        self.assertEqual(intent.action, "switch_wifi")
        self.assertEqual(intent.params.get("ssid"), "telia 5g")


if __name__ == "__main__":
    unittest.main()
