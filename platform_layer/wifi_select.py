"""Choose the best saved Wi-Fi network to reconnect to automatically.

Used when the Wi-Fi radio is on but the PC is not connected to any network (for example
after the user disconnected manually, so Windows does not reconnect by itself).

Selection rules, in order:
1. Only saved profiles that are currently visible (in range) are candidates.
2. Prefer the most recently used saved profile when it is known and visible.
3. Otherwise prefer the strongest signal; a tie (or unknown signal) prefers 5 GHz.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from platform_layer.wifi_match import is_5ghz_profile


@dataclass
class VisibleNetwork:
    ssid: str
    signal_percent: int = 0  # best (strongest) BSSID signal, 0 when unknown
    band: str = ""  # "5 GHz" / "2,4 GHz" / "6 GHz" / "" when unknown; strongest band wins


def _band_from_channel(channel: int) -> str:
    if 1 <= channel <= 14:
        return "2,4 GHz"
    if 32 <= channel <= 177:
        return "5 GHz"
    return ""


def parse_netsh_networks_bssid(output: str) -> list[VisibleNetwork]:
    """Parse 'netsh wlan show networks mode=bssid' into visible networks with signal and band.

    Works with English and Norwegian labels. Hidden networks (empty SSID) are skipped.
    """
    networks: dict[str, VisibleNetwork] = {}
    order: list[str] = []
    current: VisibleNetwork | None = None
    bssid_signal: int | None = None
    bssid_band = ""
    bssid_channel: int | None = None

    def flush_bssid() -> None:
        nonlocal bssid_signal, bssid_band, bssid_channel
        if current is not None and bssid_signal is not None:
            band = bssid_band or (_band_from_channel(bssid_channel) if bssid_channel is not None else "")
            if bssid_signal > current.signal_percent:
                current.signal_percent = bssid_signal
                if band:
                    current.band = band
            elif not current.band and band:
                current.band = band
        bssid_signal, bssid_band, bssid_channel = None, "", None

    for raw in str(output or "").splitlines():
        line = raw.strip()
        m = re.match(r"^ssid\s+\d+\s*:\s*(.*)$", line, re.IGNORECASE)
        if m:
            flush_bssid()
            ssid = m.group(1).strip()
            if not ssid:
                current = None
                continue
            key = ssid.lower()
            if key not in networks:
                networks[key] = VisibleNetwork(ssid=ssid)
                order.append(key)
            current = networks[key]
            continue
        if current is None:
            continue
        if re.match(r"^bssid\s+\d+\s*:", line, re.IGNORECASE):
            flush_bssid()
            bssid_signal = 0
            continue
        low = line.lower()
        if low.startswith("signal") and "%" in line:
            m2 = re.search(r"(\d+)\s*%", line)
            if m2:
                bssid_signal = int(m2.group(1))
        elif (low.startswith("band") or low.startswith("bånd")) and ":" in line:
            val = line.split(":", 1)[1].strip().lower()
            if "2.4" in val or "2,4" in val:
                bssid_band = "2,4 GHz"
            elif val.startswith("5"):
                bssid_band = "5 GHz"
            elif val.startswith("6"):
                bssid_band = "6 GHz"
        else:
            m3 = re.match(r"^(?:channel|kanal)\s*:\s*(\d+)", line, re.IGNORECASE)
            if m3:
                bssid_channel = int(m3.group(1))
    flush_bssid()
    return [networks[k] for k in order]


def _is_5ghz(profile: str, net: VisibleNetwork | None) -> bool:
    if net is not None and net.band:
        return net.band in ("5 GHz", "6 GHz")
    return is_5ghz_profile(profile)


def choose_best_saved_network(
    saved_profiles: list[str],
    visible: list[VisibleNetwork] | list[str],
    last_used: str = "",
) -> tuple[str, list[str]]:
    """Return (best_saved_profile, all_visible_saved_profiles).

    best is '' when no saved profile is visible. `visible` may be VisibleNetwork objects
    (with signal/band) or plain SSID strings.
    """
    info: dict[str, VisibleNetwork] = {}
    for v in visible or []:
        net = v if isinstance(v, VisibleNetwork) else VisibleNetwork(ssid=str(v))
        key = net.ssid.strip().lower()
        if key and key not in info:
            info[key] = net
    candidates: list[str] = []
    for p in saved_profiles or []:
        name = str(p or "").strip()
        if name and name.lower() in info and name not in candidates:
            candidates.append(name)
    if not candidates:
        return "", []
    if last_used:
        for c in candidates:
            if c.lower() == last_used.strip().lower():
                return c, candidates

    def sort_key(name: str) -> tuple[int, int, int]:
        net = info.get(name.lower())
        signal = net.signal_percent if net else 0
        return (-signal, 0 if _is_5ghz(name, net) else 1, candidates.index(name))

    best = sorted(candidates, key=sort_key)[0]
    return best, candidates


def parse_wlan_event_profile(xml_text: str) -> str:
    """Profile name from a WLAN-AutoConfig event 8001 (connection succeeded) XML, '' if absent.

    Uses the language-independent EventData field names, so it works on Norwegian Windows.
    """
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(str(xml_text or "").strip())
    except ET.ParseError:
        return ""
    values: dict[str, str] = {}
    for el in root.iter():
        if el.tag.rsplit("}", 1)[-1] == "Data":
            name = el.get("Name") or ""
            values[name] = (el.text or "").strip()
    return values.get("ProfileName") or values.get("SSID") or ""


def _name_prefix(name: str) -> str:
    """Leading letters of a network name, lower-cased ('Telia-5GHZ' -> 'telia')."""
    m = re.match(r"^[^\W\d_]+", str(name or "").strip())
    return m.group(0).lower() if m else ""


def fallback_saved_profiles(saved_profiles: list[str], last_used: str = "", limit: int = 3) -> list[str]:
    """Saved profiles to try connecting to when no saved network shows up in the scan.

    Order: the most recently used profile first, then saved profiles whose name starts with the
    same letters (e.g. 'Telia-1D85CE' after 'Telia-5GHZ'), then the other saved profiles
    (5 GHz names first). At most limit profiles are returned.
    """
    saved = [str(p).strip() for p in saved_profiles or [] if str(p or "").strip()]
    ordered: list[str] = []

    def add(name: str) -> None:
        for s in saved:
            if s.lower() == str(name or "").strip().lower() and s not in ordered:
                ordered.append(s)
                return

    add(last_used)
    prefix = _name_prefix(last_used)
    if prefix:
        for s in saved:
            if _name_prefix(s) == prefix:
                add(s)
    rest = sorted(saved, key=lambda s: (0 if is_5ghz_profile(s) else 1, saved.index(s)))
    for s in rest:
        add(s)
    return ordered[: max(0, limit)]
