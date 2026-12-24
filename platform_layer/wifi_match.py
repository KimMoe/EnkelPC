"""Fuzzy matching of spoken Wi-Fi names against the PC's saved Wi-Fi profiles.

Pure functions (no system calls) so they are easy to unit test on any OS.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Status values returned by resolve_wifi_request()
MATCH_OK = "match"
MATCH_ALREADY = "already_connected"
MATCH_AMBIGUOUS = "ambiguous"
MATCH_NOT_FOUND = "not_found"
MATCH_EMPTY = "empty"


@dataclass
class WifiMatch:
    """Result of resolving a requested Wi-Fi name against saved profiles."""

    status: str
    profile: str = ""
    candidates: list[str] = field(default_factory=list)


_SEPARATORS_RE = re.compile(r"[\s\-_.:'’]+")

# Special requests meaning "the fast 5 GHz network"
_FASTEST_WORDS = (
    "fastest", "raskeste", "raskest", "raskere", "beste", "best", "hurtigste", "hurtigst",
)
_FILLER_WORDS = frozenset(
    {
        "det", "den", "de", "mitt", "mine", "min", "jeg", "har", "som", "er", "på", "av",
        "nettverk", "nettverket", "nettverket.", "nett", "nettet", "wifi", "wi-fi", "wi", "fi",
        "trådløse", "trådløst", "trådløs", "nettverket,", "til", "du", "kan", "5ghz", "5g", "ghz",
        "raskeste", "raskest", "raskere", "beste", "best", "hurtigste", "hurtigst", "fastest",
        "for", "meg", "takk", "please", "gjerne", "nå",
    }
)


def normalize_wifi_name(name: str) -> str:
    """Normalize a Wi-Fi name: lowercase, drop spaces/hyphens/underscores, unify 5g/5ghz and 2.4g/2.4ghz."""
    s = str(name or "").strip().lower()
    s = s.replace("–", "-").replace("—", "-")
    # Unify band spellings BEFORE removing separators
    s = re.sub(r"5\s*ghz\b", "5g", s)
    s = re.sub(r"5\s*g\b", "5g", s)
    s = re.sub(r"(?:2[.,]4|24)\s*ghz\b", "24g", s)
    s = re.sub(r"(?:2[.,]4|24)\s*g\b", "24g", s)
    s = re.sub(r"2[.,]4\b", "24g", s)
    s = _SEPARATORS_RE.sub("", s)
    return s


def is_5ghz_profile(name: str) -> bool:
    """True when a saved profile name indicates a 5 GHz network (5g / 5ghz / 5 ghz)."""
    return "5g" in normalize_wifi_name(name)


def is_24ghz_profile(name: str) -> bool:
    return "24g" in normalize_wifi_name(name)


def is_fastest_request(requested: str) -> bool:
    """True for 'det raskeste', 'beste', 'fastest' or a bare '5g' / '5ghz' / '5G-nettet' request."""
    words = [w for w in re.split(r"[\s\-_,.!?:;«»\"'()]+", str(requested or "").lower()) if w]
    if not words:
        return False
    if any(w in _FASTEST_WORDS for w in words):
        # "raskeste" etc. is a fastest request unless a concrete network name is also present
        rest = [w for w in words if w not in _FILLER_WORDS]
        return not rest
    compact = "".join(words)
    compact = re.sub(r"(nettverket|nettverk|nettet|nett)$", "", compact)
    return compact in {"5g", "5ghz"}


def is_24ghz_request(requested: str) -> bool:
    words = [w for w in re.split(r"[\s\-_,.!?:;«»\"'()]+", str(requested or "").lower()) if w]
    if not words:
        return False
    compact = "".join(words)
    compact = re.sub(r"(nettverket|nettverk|nettet|nett|ghz|g)$", "", compact)
    compact = compact.replace(".", "").replace(",", "")
    return compact == "24"


def _clean_profiles(saved_profiles: list[str]) -> list[str]:
    out: list[str] = []
    for p in saved_profiles or []:
        p = str(p or "").strip()
        if p and p not in out:
            out.append(p)
    return out


def _tokens(name: str) -> list[str]:
    return [normalize_wifi_name(t) for t in re.split(r"[\s\-_.:]+", str(name or "").lower()) if normalize_wifi_name(t)]


def _finish(profile: str, current_ssid: str, connected: bool) -> WifiMatch:
    if connected and current_ssid and profile.strip().lower() == current_ssid.strip().lower():
        return WifiMatch(MATCH_ALREADY, profile=profile)
    return WifiMatch(MATCH_OK, profile=profile)


def _visible_set(
    visible_networks: list[str] | None, current_ssid: str, connected: bool
) -> set[str] | None:
    """Lower-cased names of networks in range, or None when visibility is unknown.

    The currently connected SSID counts as visible. An empty visible list (e.g. the scan
    failed) is treated as unknown so we never filter everything away.
    """
    if visible_networks is None:
        return None
    names = {str(v or "").strip().lower() for v in visible_networks}
    if connected and current_ssid:
        names.add(str(current_ssid).strip().lower())
    names.discard("")
    return names or None


def _only_visible(candidates: list[str], visible: set[str] | None) -> list[str]:
    if visible is None:
        return list(candidates)
    return [c for c in candidates if c.strip().lower() in visible]


_PREFIX_RE = re.compile(r"^[^\W\d_]+")


def _name_prefix(name: str) -> str:
    """Leading letters of a network name: 'Telia-1D85CE' -> 'telia'."""
    m = _PREFIX_RE.match(str(name or "").strip())
    prefix = m.group(0).lower() if m else ""
    return prefix if len(prefix) >= 3 else ""


def _prefer_same_prefix(candidates: list[str], current_ssid: str) -> list[str]:
    """Candidates sharing the leading letters with the current network (same router/provider)."""
    prefix = _name_prefix(current_ssid)
    if not prefix:
        return []
    return [c for c in candidates if _name_prefix(c) == prefix]


def _narrow_ambiguous(candidates: list[str], visible: set[str] | None) -> list[str] | None:
    """If visibility narrows several ambiguous candidates to exactly one visible one, return it."""
    if visible is None or len(candidates) < 2:
        return None
    vis = _only_visible(candidates, visible)
    return vis if len(vis) == 1 else None


def resolve_wifi_request(
    requested: str,
    saved_profiles: list[str],
    current_ssid: str = "",
    connected: bool | None = None,
    visible_networks: list[str] | None = None,
) -> WifiMatch:
    """Resolve a spoken/typed Wi-Fi request to an exact saved profile name.

    Order: fastest/5G intent -> exact (case-insensitive) -> normalized -> unique substring/token.
    When visible_networks is given, ambiguous results are narrowed to networks that are
    currently in range (and for "fastest", a 5 GHz network of the same name family as the
    current network is preferred).
    """
    profiles = _clean_profiles(saved_profiles)
    req = str(requested or "").strip().strip("«»\"'?.!, ")
    if not profiles:
        return WifiMatch(MATCH_EMPTY)
    if connected is None:
        # Callers that do not say: a non-empty current SSID means the PC is connected to it.
        connected = bool(str(current_ssid or "").strip())
    visible = _visible_set(visible_networks, current_ssid, connected)

    # 1. "fastest" / "raskeste" / bare "5g"
    if req and is_fastest_request(req):
        five = [p for p in profiles if is_5ghz_profile(p)]
        if len(five) == 1:
            return _finish(five[0], current_ssid, connected)
        if len(five) > 1 and visible is not None:
            # Several saved 5 GHz profiles: prefer the ones that are actually in range now.
            in_range = _only_visible(five, visible)
            if len(in_range) == 1:
                return _finish(in_range[0], current_ssid, connected)
            pool = in_range if in_range else five
            # Still several: prefer the 5 GHz network from the same family as the current one
            # (connected to Telia-1D85CE -> Telia-5GHZ rather than an old Skynet5ghz).
            same_family = _prefer_same_prefix(pool, current_ssid) if current_ssid else []
            if len(same_family) == 1:
                return _finish(same_family[0], current_ssid, connected)
            return WifiMatch(MATCH_AMBIGUOUS, candidates=pool)
        return WifiMatch(MATCH_AMBIGUOUS, candidates=five if len(five) > 1 else profiles)

    # 1b. Bare "2.4 GHz" request: prefer a profile named 2.4G, else the single non-5G profile
    if req and is_24ghz_request(req):
        slow = [p for p in profiles if is_24ghz_profile(p)]
        if not slow:
            slow = [p for p in profiles if not is_5ghz_profile(p)]
        if len(slow) == 1:
            return _finish(slow[0], current_ssid, connected)
        narrowed = _narrow_ambiguous(slow, visible)
        if narrowed:
            return _finish(narrowed[0], current_ssid, connected)
        return WifiMatch(MATCH_AMBIGUOUS, candidates=slow if len(slow) > 1 else profiles)

    if not req:
        return WifiMatch(MATCH_NOT_FOUND, candidates=profiles)

    # 2. Exact match, case-insensitive
    exact = [p for p in profiles if p.lower() == req.lower()]
    if exact:
        return _finish(exact[0], current_ssid, connected)

    # 3. Normalized match (telia 5g == Telia-5GHZ)
    req_norm = normalize_wifi_name(req)
    if not req_norm:
        return WifiMatch(MATCH_NOT_FOUND, candidates=profiles)
    norm = [p for p in profiles if normalize_wifi_name(p) == req_norm]
    if len(norm) == 1:
        return _finish(norm[0], current_ssid, connected)
    if len(norm) > 1:
        narrowed = _narrow_ambiguous(norm, visible)
        if narrowed:
            return _finish(narrowed[0], current_ssid, connected)
        return WifiMatch(MATCH_AMBIGUOUS, candidates=norm)

    # 4. Unique substring / token match ("moes" -> "Moes-5G")
    partial = [p for p in profiles if req_norm in normalize_wifi_name(p)]
    if not partial:
        req_tokens = _tokens(req)
        if req_tokens:
            partial = [
                p for p in profiles
                if all(any(t in pt or pt in t for pt in _tokens(p)) for t in req_tokens)
            ]
    if len(partial) == 1:
        return _finish(partial[0], current_ssid, connected)
    if len(partial) > 1:
        narrowed = _narrow_ambiguous(partial, visible)
        if narrowed:
            return _finish(narrowed[0], current_ssid, connected)
        return WifiMatch(MATCH_AMBIGUOUS, candidates=partial)

    return WifiMatch(MATCH_NOT_FOUND, candidates=profiles)


def format_profile_list(profiles: list[str]) -> str:
    """Human friendly Norwegian list: 'A', 'A og B', 'A, B og C'."""
    items = [f"«{p}»" for p in _clean_profiles(profiles)]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " og " + items[-1]
