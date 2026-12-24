"""Wi-Fi radio state helpers: detect a switched-off Wi-Fi radio and turn it back on.

Turning the radio on uses the Windows Runtime API Windows.Devices.Radios (Radio.SetStateAsync),
which works for normal desktop apps without administrator rights. The call is made through a
fixed PowerShell snippet passed to powershell.exe -EncodedCommand (no .ps1 file, so the
execution policy is not involved, and no user text is ever inserted into the script).

Radio states reported here: "on", "off", "disabled" (hardware switch / policy),
"no_adapter", "denied" (Windows privacy setting) and "unknown".
"""

from __future__ import annotations

import base64
import subprocess
import sys

RADIO_ON = "on"
RADIO_OFF = "off"
RADIO_DISABLED = "disabled"
RADIO_NO_ADAPTER = "no_adapter"
RADIO_DENIED = "denied"
RADIO_UNKNOWN = "unknown"

# HRESULT 0x80342002 = ERROR_NDIS_DOT11_POWER_STATE_INVALID (the WLAN interface is powered down).
# pywifi and similar wrappers surface it as the decimal 2150899714.
_RADIO_OFF_MARKERS = (
    "2150899714",
    "80342002",
    "powered down",
    "power state",
    "radio is off",
    "radio off",
    "slått av",
)

# Fixed script. MODE is replaced by the literal "status" or "on" only.
_PS_TEMPLATE = r'''
$ErrorActionPreference = 'Stop'
$mode = '__MODE__'
try {
  Add-Type -AssemblyName System.Runtime.WindowsRuntime
  $g = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
  function AwaitOp($t, [Type]$rt) { $n = $g.MakeGenericMethod($rt).Invoke($null, @($t)); if (-not $n.Wait(20000)) { throw 'timeout' }; $n.Result }
  [Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
  $access = AwaitOp ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus])
  Write-Output "access=$access"
  if ("$access" -ne 'Allowed') { exit 0 }
  $radios = AwaitOp ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
  $wifi = @($radios | Where-Object { $_.Kind -eq [Windows.Devices.Radios.RadioKind]::WiFi })
  Write-Output "wifi_count=$($wifi.Count)"
  if ($mode -eq 'on') {
    foreach ($r in $wifi) {
      if ("$($r.State)" -eq 'Off') {
        $res = AwaitOp ($r.SetStateAsync([Windows.Devices.Radios.RadioState]::On)) ([Windows.Devices.Radios.RadioAccessStatus])
        Write-Output "set=$res"
      }
    }
    Start-Sleep -Milliseconds 800
  }
  foreach ($r in $wifi) { Write-Output "state=$($r.State)" }
} catch {
  Write-Output "error=$($_.Exception.Message)"
}
'''


def is_radio_off_error(text: str) -> bool:
    """True when an error text indicates that the Wi-Fi radio / interface is powered down."""
    low = str(text or "").lower()
    return any(m in low for m in _RADIO_OFF_MARKERS)


def build_radio_script(mode: str) -> str:
    if mode not in ("status", "on"):
        raise ValueError("mode must be 'status' or 'on'")
    return _PS_TEMPLATE.replace("__MODE__", mode)


def parse_radio_output(output: str) -> dict[str, str]:
    """Parse the key=value lines from the PowerShell snippet into a radio status dict."""
    info: dict[str, str] = {"access": "", "wifi_count": "", "set": "", "error": ""}
    states: list[str] = []
    for line in str(output or "").splitlines():
        line = line.strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key, val = key.strip().lower(), val.strip()
        if key == "state":
            states.append(val.lower())
        elif key in info:
            info[key] = val
    access = info["access"].lower()
    if info["error"]:
        state = RADIO_UNKNOWN
    elif access and access != "allowed":
        state = RADIO_DENIED
    elif info["wifi_count"] == "0":
        state = RADIO_NO_ADAPTER
    elif not states:
        state = RADIO_UNKNOWN
    elif any(s == "on" for s in states):
        state = RADIO_ON
    elif any(s == "off" for s in states):
        state = RADIO_OFF
    elif any(s == "disabled" for s in states):
        state = RADIO_DISABLED
    else:
        state = RADIO_UNKNOWN
    info["state"] = state
    info["states"] = ",".join(states)
    return info


def run_radio_command(mode: str, timeout: int = 30) -> dict[str, str]:
    """Run the fixed WinRT radio snippet (mode 'status' or 'on') and return the parsed result."""
    if sys.platform != "win32":
        return {"state": RADIO_UNKNOWN, "access": "", "wifi_count": "", "set": "", "error": "not windows", "states": ""}
    script = build_radio_script(mode)
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    except Exception as exc:  # noqa: BLE001
        return {"state": RADIO_UNKNOWN, "access": "", "wifi_count": "", "set": "", "error": str(exc), "states": ""}
    return parse_radio_output(out)


def get_wifi_radio_state() -> str:
    return run_radio_command("status").get("state", RADIO_UNKNOWN)


def turn_on_wifi_radio() -> dict[str, str]:
    """Ask Windows to switch the Wi-Fi radio on (no-op when it is already on). Never turns it off."""
    return run_radio_command("on")
