"""Tests for the v0.9.0 real-user fixes: fuzzy Wi-Fi switching, Wi-Fi status, and site searches."""

from __future__ import annotations

import unittest

from actions.base import ActionContext
from actions.registry import ActionRegistry
from ai.gemini_provider import build_command_system_prompt, normalize_gemini_intent
from ai.local_router import RoutedIntent, route_command_locally
from config.settings import load_catalog
from platform_layer.mock_backend import MockBackend
from platform_layer.wifi_match import (
    MATCH_ALREADY,
    MATCH_AMBIGUOUS,
    MATCH_EMPTY,
    MATCH_NOT_FOUND,
    MATCH_OK,
    is_fastest_request,
    normalize_wifi_name,
    resolve_wifi_request,
)
from platform_layer.windows_backend import parse_netsh_band

KIM_PROFILES = ["Telia-5GHZ", "Telia-1D85CE"]


def _ctx(backend: MockBackend) -> ActionContext:
    return ActionContext(backend=backend, catalog=load_catalog(), user_prefs={})


class WifiMatchHelperTests(unittest.TestCase):
    def test_normalize_unifies_case_separators_and_bands(self) -> None:
        for name in ("Telia-5GHZ", "telia 5g", "TELIA_5GHZ", "Telia 5 GHz", "telia-5g", "Telia.5ghz"):
            self.assertEqual(normalize_wifi_name(name), "telia5g", name)
        for name in ("Hjemme 2.4GHz", "hjemme-2,4g", "HJEMME_24G", "hjemme 2.4 ghz"):
            self.assertEqual(normalize_wifi_name(name), "hjemme24g", name)

    def test_telia_5g_matches_telia_5ghz(self) -> None:
        for requested in ("telia 5g", "Telia 5GHz", "telia-5g", "TELIA_5GHZ", "Telia 5 ghz"):
            m = resolve_wifi_request(requested, KIM_PROFILES, current_ssid="Telia-1D85CE", connected=True)
            self.assertEqual((m.status, m.profile), (MATCH_OK, "Telia-5GHZ"), requested)

    def test_exact_case_insensitive(self) -> None:
        m = resolve_wifi_request("telia-1d85ce", KIM_PROFILES, current_ssid="Telia-5GHZ", connected=True)
        self.assertEqual((m.status, m.profile), (MATCH_OK, "Telia-1D85CE"))

    def test_already_connected(self) -> None:
        m = resolve_wifi_request("telia 5g", KIM_PROFILES, current_ssid="Telia-5GHZ", connected=True)
        self.assertEqual(m.status, MATCH_ALREADY)
        # Not connected at all: not "already connected"
        m2 = resolve_wifi_request("telia 5g", KIM_PROFILES, current_ssid="Telia-5GHZ", connected=False)
        self.assertEqual(m2.status, MATCH_OK)

    def test_unique_substring_and_ambiguous(self) -> None:
        m = resolve_wifi_request("Moes", ["Moes-5G", "Telia-5GHZ"])
        self.assertEqual((m.status, m.profile), (MATCH_OK, "Moes-5G"))
        m = resolve_wifi_request("moes", ["Moes-5G", "Moes-Gjest"])
        self.assertEqual(m.status, MATCH_AMBIGUOUS)
        self.assertEqual(m.candidates, ["Moes-5G", "Moes-Gjest"])
        m = resolve_wifi_request("telia", KIM_PROFILES)
        self.assertEqual(m.status, MATCH_AMBIGUOUS)
        self.assertEqual(m.candidates, KIM_PROFILES)

    def test_fastest_prefers_single_5ghz_profile(self) -> None:
        for requested in ("fastest", "det raskeste jeg har", "raskeste", "beste", "5g", "5G-nettet", "5 ghz"):
            self.assertTrue(is_fastest_request(requested), requested)
            m = resolve_wifi_request(requested, KIM_PROFILES, current_ssid="Telia-1D85CE", connected=True)
            self.assertEqual((m.status, m.profile), (MATCH_OK, "Telia-5GHZ"), requested)
        self.assertFalse(is_fastest_request("telia 5g"))

    def test_fastest_multiple_or_no_5ghz_profiles_asks(self) -> None:
        m = resolve_wifi_request("fastest", ["Hjemme-5G", "Hytte-5GHZ"])
        self.assertEqual(m.status, MATCH_AMBIGUOUS)
        self.assertEqual(m.candidates, ["Hjemme-5G", "Hytte-5GHZ"])
        m = resolve_wifi_request("fastest", ["Hjemme", "Hytte"])
        self.assertEqual(m.status, MATCH_AMBIGUOUS)
        self.assertEqual(m.candidates, ["Hjemme", "Hytte"])

    def test_unknown_and_empty_profiles(self) -> None:
        m = resolve_wifi_request("Moes", KIM_PROFILES)
        self.assertEqual(m.status, MATCH_NOT_FOUND)
        self.assertEqual(m.candidates, KIM_PROFILES)
        self.assertEqual(resolve_wifi_request("noe", []).status, MATCH_EMPTY)

    def test_parse_netsh_band(self) -> None:
        self.assertEqual(parse_netsh_band("    Band                   : 5 GHz\n"), "5 GHz")
        self.assertEqual(parse_netsh_band("    Channel                : 6\n"), "2,4 GHz")
        self.assertEqual(parse_netsh_band("    Channel                : 44\n"), "5 GHz")
        self.assertEqual(parse_netsh_band("    Kanal                  : 36\n"), "5 GHz")
        self.assertEqual(parse_netsh_band(""), "")


class SwitchWifiActionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = ActionRegistry()

    def _backend(self, current: str = "Telia-1D85CE", saved: list[str] | None = None) -> MockBackend:
        b = MockBackend()
        b._current_wifi = current
        if saved is not None:
            b._saved_wifi = list(saved)
            b._visible_wifi = list(saved)
        return b

    def test_telia_5g_shows_confirmation_with_exact_profile(self) -> None:
        b = self._backend()
        res = self.registry.execute("switch_wifi", {"ssid": "telia 5g"}, _ctx(b))
        self.assertTrue(res.requires_confirmation)
        self.assertEqual(res.pending_params, {"ssid": "Telia-5GHZ"})
        self.assertIn("Telia-5GHZ", res.confirmation_prompt)
        self.assertNotIn(("connect_wifi", "Telia-5GHZ"), b.recorded_actions)
        res2 = self.registry.execute("switch_wifi", res.pending_params, _ctx(b), confirmed=True)
        self.assertTrue(res2.ok)
        self.assertIn(("connect_wifi", "Telia-5GHZ"), b.recorded_actions)

    def test_network_param_is_accepted(self) -> None:
        b = self._backend()
        res = self.registry.execute("switch_wifi", {"network": "fastest"}, _ctx(b))
        self.assertTrue(res.requires_confirmation)
        self.assertEqual(res.pending_params, {"ssid": "Telia-5GHZ"})

    def test_fastest_resolves_to_5ghz_and_asks_confirmation(self) -> None:
        b = self._backend()
        res = self.registry.execute("switch_wifi", {"ssid": "fastest"}, _ctx(b))
        self.assertTrue(res.requires_confirmation)
        self.assertEqual(res.confirmation_prompt, "Vil du bytte Wi-Fi til «Telia-5GHZ»?")
        self.assertNotIn("fastest", res.message_no)

    def test_fastest_when_already_on_5ghz(self) -> None:
        b = self._backend(current="Telia-5GHZ")
        res = self.registry.execute("switch_wifi", {"ssid": "det raskeste jeg har"}, _ctx(b))
        self.assertFalse(res.requires_confirmation)
        self.assertIn("allerede koblet til", res.message_no)
        self.assertIn("Telia-5GHZ", res.message_no)

    def test_unknown_network_lists_saved_profiles(self) -> None:
        b = self._backend(current="Telia-5GHZ")
        res = self.registry.execute("switch_wifi", {"ssid": "Moes"}, _ctx(b))
        self.assertFalse(res.requires_confirmation)
        self.assertIn("Moes", res.message_no)
        self.assertIn("Telia-5GHZ", res.message_no)
        self.assertIn("Telia-1D85CE", res.message_no)
        self.assertFalse(any(a[0] == "connect_wifi" for a in b.recorded_actions))

    def test_ambiguous_network_asks_which(self) -> None:
        b = self._backend(current="Telia-5GHZ")
        res = self.registry.execute("switch_wifi", {"ssid": "telia"}, _ctx(b))
        self.assertFalse(res.requires_confirmation)
        self.assertIn("Hvilket", res.message_no)
        self.assertIn("Telia-1D85CE", res.message_no)

    def test_confirmed_never_connects_unsaved_profile(self) -> None:
        b = self._backend()
        res = self.registry.execute("switch_wifi", {"ssid": "Naboens-WiFi"}, _ctx(b), confirmed=True)
        self.assertFalse(res.ok)
        self.assertFalse(any(a[0] == "connect_wifi" for a in b.recorded_actions))

    def test_no_saved_profiles(self) -> None:
        b = self._backend(saved=[])
        res = self.registry.execute("switch_wifi", {"ssid": "telia 5g"}, _ctx(b))
        self.assertFalse(res.requires_confirmation)
        self.assertIn("ingen lagrede Wi-Fi-nettverk", res.message_no)


class NetworkHelpTests(unittest.TestCase):
    def test_status_reports_connection_and_saved_profiles(self) -> None:
        b = MockBackend()
        res = ActionRegistry().execute("network_help", {}, _ctx(b))
        self.assertTrue(res.ok)
        self.assertIn("Telia-5GHZ", res.message_no)
        self.assertIn("signal", res.message_no)
        self.assertIn("Lagrede Wi-Fi-nettverk", res.message_no)
        self.assertIn("Telia-1D85CE", res.message_no)
        self.assertFalse(any(a[0] == "open_setting" for a in b.recorded_actions))

    def test_status_includes_band_when_known(self) -> None:
        from platform_layer.base import WifiStatus

        class BandBackend(MockBackend):
            def get_wifi_status(self) -> WifiStatus:
                st = super().get_wifi_status()
                st.band = "5 GHz"
                return st

        res = ActionRegistry().execute("network_help", {}, _ctx(BandBackend()))
        self.assertIn("5 GHz", res.message_no)


class WifiRoutingTests(unittest.TestCase):
    def test_local_wifi_switch_phrases(self) -> None:
        cases = {
            "kan du bytte nettverket mitt til det raskeste jeg har": "fastest",
            "kan du bytte til det raskeste nettverket": "fastest",
            "bytt til 5G-nettet": "fastest",
            "kan du bytte nettverket til telia 5g": "telia 5g",
            "kan du bytte nettverket mitt til telia 5g": "telia 5g",
            "kan du bytte nettverket mitt til Moes": "Moes",
            "kan du bytte nettverket mitt til Telia-5GHZ": "Telia-5GHZ",
            "bytt wifi til Telia-5GHZ": "Telia-5GHZ",
            "koble til nettverket Telia-5GHZ": "Telia-5GHZ",
        }
        for text, expected in cases.items():
            intent = route_command_locally(text)
            self.assertEqual(intent.action, "switch_wifi", text)
            ssid = intent.params.get("ssid", "")
            if expected == "fastest":
                self.assertTrue(is_fastest_request(ssid), (text, ssid))
            else:
                self.assertEqual(ssid.lower(), expected.lower(), text)

    def test_local_wifi_status_phrases(self) -> None:
        for text in (
            "Sjekk Wi-Fi", "hvilket wifi er jeg på", "sjekk internett", "hvilke wifi-nettverk har jeg",
            "Er jeg på wifi?", "hvilket nettverk er jeg koblet til", "bytt nettverk",
        ):
            self.assertEqual(route_command_locally(text).action, "network_help", text)
        self.assertEqual(route_command_locally("åpne wifi-innstillinger").action, "open_setting")

    def test_non_wifi_switches_are_not_wifi(self) -> None:
        for text in ("bytt til hodetelefonene", "bytt lyd til høyttalere", "kan jeg koble til webcam på pc?"):
            self.assertNotEqual(route_command_locally(text).action, "switch_wifi", text)

    def test_gemini_guard_wifi(self) -> None:
        fb = RoutedIntent(action="reply")
        i = normalize_gemini_intent({"action": "open_setting", "params": {"setting": "wifi"}}, "Sjekk Wi-Fi", fb)
        self.assertEqual(i.action, "network_help")
        i = normalize_gemini_intent(
            {"action": "reply_only", "reply_no": "..."}, "kan du bytte nettverket mitt til det raskeste jeg har", fb
        )
        self.assertEqual((i.action, i.params), ("switch_wifi", {"ssid": "fastest"}))
        i = normalize_gemini_intent(
            {"action": "switch_wifi", "params": {"ssid": "telia"}}, "kan du bytte nettverket til telia 5g", fb
        )
        self.assertEqual((i.action, i.params), ("switch_wifi", {"ssid": "telia 5g"}))
        i = normalize_gemini_intent({"action": "open_setting", "params": {"setting": "wifi"}}, "kan du bytte det for meg", fb)
        self.assertEqual(i.action, "network_help")
        i = normalize_gemini_intent(
            {"action": "open_setting", "params": {"setting": "wifi"}}, "åpne wifi-innstillingene", fb
        )
        self.assertEqual(i.action, "open_setting")
        i = normalize_gemini_intent(
            {"action": "switch_audio_output", "params": {"target": "hodetelefonene"}}, "bytt til hodetelefonene", fb
        )
        self.assertEqual(i.action, "switch_audio_output")

    def test_gemini_prompt_mentions_new_rules(self) -> None:
        prompt = build_command_system_prompt()
        self.assertIn("fastest", prompt)
        self.assertIn("network_help (IKKE open_setting)", prompt)
        self.assertIn("Finn.no, Yr, Wikipedia eller NRK", prompt)
        self.assertNotIn("drive.google", prompt.lower())


class SiteSearchTests(unittest.TestCase):
    EXPECTED = {
        "finn": "https://www.finn.no/recommerce/forsale/search?q=",
        "yr": "https://www.yr.no/nb/s%C3%B8k?q=",
        "wikipedia": "https://no.wikipedia.org/w/index.php?search=",
        "nrk": "https://www.nrk.no/sok/?q=",
    }

    def test_open_url_site_searches(self) -> None:
        cases = [
            ("finn", "brukt sofa", "brukt+sofa", "Finn.no"),
            ("finn.no", "brukt sofa", "brukt+sofa", "Finn.no"),
            ("yr", "Bergen", "Bergen", "Yr"),
            ("wikipedia", "kong Harald", "kong+Harald", "Wikipedia"),
            ("nrk", "dagsrevyen", "dagsrevyen", "NRK"),
            ("finn", "blå sofa & bord", "bl%C3%A5+sofa+%26+bord", "Finn.no"),
        ]
        for site, query, encoded, label in cases:
            b = MockBackend()
            res = ActionRegistry().execute("open_url", {"site": site, "query": query}, _ctx(b))
            self.assertTrue(res.ok, site)
            prefix = self.EXPECTED[site.replace(".no", "")]
            self.assertIn(("open_url", prefix + encoded), b.recorded_actions, (site, query))
            self.assertEqual(res.message_no, f"Jeg søkte etter «{query}» på {label} i nettleseren din.")

    def test_open_url_without_query_opens_front_page(self) -> None:
        b = MockBackend()
        ActionRegistry().execute("open_url", {"site": "finn"}, _ctx(b))
        self.assertIn(("open_url", "https://www.finn.no"), b.recorded_actions)

    def test_youtube_and_google_search_unchanged(self) -> None:
        b = MockBackend()
        ActionRegistry().execute("open_url", {"site": "youtube", "query": "katt"}, _ctx(b))
        ActionRegistry().execute("open_url", {"site": "google", "query": "vafler"}, _ctx(b))
        self.assertIn(("open_url", "https://www.youtube.com/results?search_query=katt"), b.recorded_actions)
        self.assertIn(("open_url", "https://www.google.com/search?q=vafler"), b.recorded_actions)

    def test_local_router_site_searches(self) -> None:
        cases = {
            "Jeg vil kikke etter brukt sofa på finn": ("finn", "brukt sofa"),
            "Jeg vil se etter brukt sofa på finn": ("finn", "brukt sofa"),
            "kan du søke etter brukt sofa på finn.no for meg": ("finn", "brukt sofa"),
            "finn en brukt sykkel på finn": ("finn", "en brukt sykkel"),
            "søk etter vær i Bergen på yr": ("yr", "vær i Bergen"),
            "slå opp kong Harald på wikipedia": ("wikipedia", "kong Harald"),
            "finn kokebok på wikipedia": ("wikipedia", "kokebok"),
            "søk etter dagsrevyen på nrk": ("nrk", "dagsrevyen"),
        }
        for text, (site, query) in cases.items():
            intent = route_command_locally(text)
            self.assertEqual(intent.action, "open_url", text)
            self.assertEqual(intent.params.get("site"), site, text)
            self.assertEqual(str(intent.params.get("query", "")).lower(), query.lower(), text)

    def test_local_router_does_not_turn_other_requests_into_site_search(self) -> None:
        self.assertEqual(route_command_locally("åpne finn").params, {"site": "finn"})
        self.assertEqual(route_command_locally("Jeg vil lese vg").params, {"site": "vg"})
        self.assertEqual(route_command_locally("finn alle bildene mine fra 2024").action, "search_photos")
        self.assertEqual(route_command_locally("finn filen kokebok").action, "find_files")

    def test_gemini_guard_site_search(self) -> None:
        fb = RoutedIntent(action="reply")
        for parsed, text in (
            ({"action": "open_url", "params": {"site": "finn"}}, "Jeg vil kikke etter brukt sofa på finn"),
            ({"action": "open_url", "params": {"url": "https://www.finn.no"}}, "Jeg vil se etter brukt sofa på finn"),
            ({"action": "open_url", "params": {"site": "finn.no"}}, "kan du søke etter brukt sofa på finn.no for meg"),
        ):
            i = normalize_gemini_intent(parsed, text, fb)
            self.assertEqual((i.action, i.params), ("open_url", {"site": "finn", "query": "brukt sofa"}), text)
        i = normalize_gemini_intent({"action": "reply_only", "reply_no": "..."}, "slå opp kong Harald på wikipedia", fb)
        self.assertEqual((i.action, i.params), ("open_url", {"site": "wikipedia", "query": "kong Harald"}))
        i = normalize_gemini_intent({"action": "open_url", "params": {"site": "finn"}}, "åpne finn", fb)
        self.assertEqual(i.params, {"site": "finn"})
        i = normalize_gemini_intent({"action": "open_url", "params": {"site": "vg"}}, "Jeg vil lese vg", fb)
        self.assertEqual((i.action, i.params.get("site")), ("open_url", "vg"))


TWO_5G_PROFILES = ["Telia-5GHZ", "Telia-1D85CE", "Skynet5ghz"]


class WifiVisibleNetworkTests(unittest.TestCase):
    """Several saved 5 GHz profiles: prefer the one that is actually in range."""

    def test_fastest_picks_the_only_visible_5ghz_profile(self) -> None:
        for requested in ("fastest", "det raskeste jeg har", "5g"):
            m = resolve_wifi_request(
                requested,
                TWO_5G_PROFILES,
                current_ssid="Telia-1D85CE",
                connected=True,
                visible_networks=["Telia-5GHZ", "Telia-1D85CE", "Naboens-WiFi"],
            )
            self.assertEqual((m.status, m.profile), (MATCH_OK, "Telia-5GHZ"), requested)

    def test_fastest_visible_5ghz_already_connected(self) -> None:
        m = resolve_wifi_request(
            "fastest",
            TWO_5G_PROFILES,
            current_ssid="Telia-5GHZ",
            connected=True,
            visible_networks=["Telia-5GHZ", "Telia-1D85CE"],
        )
        self.assertEqual((m.status, m.profile), (MATCH_ALREADY, "Telia-5GHZ"))
        # The connected network counts as visible even if the scan list omits it
        m = resolve_wifi_request(
            "fastest",
            TWO_5G_PROFILES,
            current_ssid="telia-5ghz",
            connected=True,
            visible_networks=["Telia-1D85CE"],
        )
        self.assertEqual((m.status, m.profile), (MATCH_ALREADY, "Telia-5GHZ"))

    def test_fastest_both_visible_prefers_same_family_as_current(self) -> None:
        m = resolve_wifi_request(
            "fastest",
            TWO_5G_PROFILES,
            current_ssid="Telia-1D85CE",
            connected=True,
            visible_networks=["telia-5ghz", "SKYNET5GHZ", "Telia-1D85CE"],
        )
        self.assertEqual((m.status, m.profile), (MATCH_OK, "Telia-5GHZ"))

    def test_fastest_both_visible_without_family_match_asks(self) -> None:
        m = resolve_wifi_request(
            "fastest",
            TWO_5G_PROFILES,
            current_ssid="Naboens-WiFi",
            connected=True,
            visible_networks=["Telia-5GHZ", "Skynet5ghz"],
        )
        self.assertEqual(m.status, MATCH_AMBIGUOUS)
        self.assertEqual(m.candidates, ["Telia-5GHZ", "Skynet5ghz"])

    def test_fastest_without_visibility_info_keeps_asking(self) -> None:
        m = resolve_wifi_request("fastest", TWO_5G_PROFILES, current_ssid="Telia-1D85CE", connected=True)
        self.assertEqual(m.status, MATCH_AMBIGUOUS)
        self.assertEqual(m.candidates, ["Telia-5GHZ", "Skynet5ghz"])
        # Empty scan result = unknown visibility, same behaviour
        m = resolve_wifi_request(
            "fastest", TWO_5G_PROFILES, current_ssid="Telia-1D85CE", connected=False, visible_networks=[]
        )
        self.assertEqual(m.status, MATCH_AMBIGUOUS)

    def test_connected_defaults_from_current_ssid_when_omitted(self) -> None:
        m = resolve_wifi_request(
            "fastest", TWO_5G_PROFILES, current_ssid="Telia-5GHZ", visible_networks=["Telia-5GHZ"]
        )
        self.assertEqual((m.status, m.profile), (MATCH_ALREADY, "Telia-5GHZ"))
        # Explicitly not connected still wins over a stale current SSID
        m = resolve_wifi_request(
            "fastest", TWO_5G_PROFILES, current_ssid="Telia-5GHZ", connected=False, visible_networks=["Telia-5GHZ"]
        )
        self.assertEqual(m.status, MATCH_OK)

    def test_other_ambiguous_matches_narrowed_by_visibility(self) -> None:
        profiles = ["Moes-5G", "Moes-Gjest", "Telia-5GHZ"]
        m = resolve_wifi_request("moes", profiles, visible_networks=["Moes-Gjest", "Telia-5GHZ"])
        self.assertEqual((m.status, m.profile), (MATCH_OK, "Moes-Gjest"))
        m = resolve_wifi_request("moes", profiles, visible_networks=["Moes-5G", "Moes-Gjest"])
        self.assertEqual(m.status, MATCH_AMBIGUOUS)
        m = resolve_wifi_request("moes", profiles)
        self.assertEqual(m.status, MATCH_AMBIGUOUS)

    def test_24ghz_request_narrowed_by_visibility(self) -> None:
        profiles = ["Telia-1D85CE", "Hytte", "Telia-5GHZ"]
        m = resolve_wifi_request("2.4g", profiles, visible_networks=["Hytte", "Telia-5GHZ"])
        self.assertEqual((m.status, m.profile), (MATCH_OK, "Hytte"))


class SwitchWifiVisibleActionTests(unittest.TestCase):
    def test_fastest_with_two_5ghz_profiles_uses_visible_one(self) -> None:
        b = MockBackend()
        b._current_wifi = "Telia-1D85CE"
        b._saved_wifi = list(TWO_5G_PROFILES)
        b._visible_wifi = ["Telia-5GHZ", "Telia-1D85CE"]
        res = ActionRegistry().execute("switch_wifi", {"ssid": "fastest"}, _ctx(b))
        self.assertTrue(res.requires_confirmation)
        self.assertEqual(res.pending_params, {"ssid": "Telia-5GHZ"})
        self.assertFalse(any(a[0] == "connect_wifi" for a in b.recorded_actions))


if __name__ == "__main__":
    unittest.main()
