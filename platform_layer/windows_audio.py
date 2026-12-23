"""Pure-Python ctypes COM helpers for enumerating and switching Windows audio outputs."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from platform_layer.base import AudioOutputDevice

# Core Audio COM CLSIDs / IIDs
_CLSID_MM_DEVICE_ENUMERATOR = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
_IID_IMM_DEVICE_ENUMERATOR = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"

_CLSID_POLICY_CONFIG_CLIENT = "{870AF99C-171D-4F9E-AF0D-E63DF40C2BC9}"
_IID_IPOLICY_CONFIG = "{F8679F50-850A-41CF-9C72-430F290290C8}"
_IID_IPOLICY_CONFIG_VISTA = "{568B9108-44BF-40B4-9006-86AFE5B5A620}"

# Property keys
_PKEY_DEVICE_FRIENDLY_NAME_GUID = "{A45C254E-DF1C-4EFD-8020-67D146A850E0}"
_PKEY_DEVICE_FRIENDLY_NAME_PID = 14

_PKEY_AUDIO_ENDPOINT_FORM_FACTOR_GUID = "{1DA5D803-D492-4EDD-8C23-E0C0FFEE7F0E}"
_PKEY_AUDIO_ENDPOINT_FORM_FACTOR_PID = 0

# Core Audio constants
_E_RENDER = 0
_E_CONSOLE = 0
_E_MULTIMEDIA = 1
_E_COMMUNICATIONS = 2
_DEVICE_STATE_ACTIVE = 0x00000001
_STGM_READ = 0
_CLSCTX_ALL = 0x17
_COINIT_APARTMENTTHREADED = 0x2
_RPC_E_CHANGED_MODE = 0x80010106
_VT_UI4 = 19
_VT_LPWSTR = 31

# Windows EndpointFormFactor enum mapping
FORM_FACTOR_MAP: dict[int, str] = {
    0: "network",
    1: "speakers",
    2: "line_level",
    3: "headphones",
    4: "microphone",
    5: "headset",
    6: "handset",
    7: "digital",
    8: "digital",
    9: "hdmi",
    10: "unknown",
}


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _PROPERTYKEY(ctypes.Structure):
    _fields_ = [
        ("fmtid", _GUID),
        ("pid", wintypes.DWORD),
    ]


class _PROPVARIANT_UNION(ctypes.Union):
    _fields_ = [
        ("pwszVal", wintypes.LPWSTR),
        ("ulVal", wintypes.ULONG),
        ("raw_ptr", ctypes.c_void_p),
        ("padding", ctypes.c_ubyte * 16),
    ]


class _PROPVARIANT(ctypes.Structure):
    _fields_ = [
        ("vt", wintypes.USHORT),
        ("wReserved1", wintypes.USHORT),
        ("wReserved2", wintypes.USHORT),
        ("wReserved3", wintypes.USHORT),
        ("val", _PROPVARIANT_UNION),
    ]


def _guid_from_string(guid_str: str) -> _GUID:
    """Parse a standard '{XXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX}' string into a _GUID."""
    cleaned = guid_str.strip("{}")
    parts = cleaned.split("-")
    data4_bytes = bytes.fromhex(parts[3] + parts[4])
    return _GUID(
        int(parts[0], 16),
        int(parts[1], 16),
        int(parts[2], 16),
        (ctypes.c_ubyte * 8)(*data4_bytes),
    )


def _vtable_func(ptr: ctypes.c_void_p, index: int, restype: object, *argtypes: object):
    """Bind a COM interface vtable method by slot index using WINFUNCTYPE."""
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn_type = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)  # type: ignore[attr-defined]
    return fn_type(vtable[index])


def _com_release(ptr: ctypes.c_void_p | None) -> None:
    """Safely call IUnknown::Release() on a non-null COM pointer."""
    if ptr and ptr.value:
        try:
            release = _vtable_func(ptr, 2, wintypes.ULONG)
            release(ptr)
        except Exception:
            pass


def _init_com(ole32: ctypes.WinDLL) -> bool:
    """Initialize COM on the current thread; return True if CoUninitialize should be called."""
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    hr = ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
    if (hr & 0xFFFFFFFF) == _RPC_E_CHANGED_MODE:
        return False
    return hr >= 0


def _read_device_id(device_ptr: ctypes.c_void_p, ole32: ctypes.WinDLL) -> str:
    """Read IMMDevice::GetId() and free the allocated LPWSTR buffer."""
    get_id = _vtable_func(device_ptr, 5, ctypes.c_long, ctypes.POINTER(wintypes.LPWSTR))
    raw_id = wintypes.LPWSTR()
    hr = get_id(device_ptr, ctypes.byref(raw_id))
    if hr < 0 or not raw_id.value:
        return ""
    try:
        return str(raw_id.value)
    finally:
        ole32.CoTaskMemFree(raw_id)


def _read_device_properties(device_ptr: ctypes.c_void_p, ole32: ctypes.WinDLL) -> tuple[str, str]:
    """Read FriendlyName and EndpointFormFactor from IMMDevice::OpenPropertyStore()."""
    open_store = _vtable_func(
        device_ptr, 4, ctypes.c_long, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)
    )
    store_ptr = ctypes.c_void_p()
    hr = open_store(device_ptr, _STGM_READ, ctypes.byref(store_ptr))
    if hr < 0 or not store_ptr.value:
        return "", "unknown"

    name = ""
    form_factor = "unknown"
    try:
        get_value = _vtable_func(
            store_ptr,
            5,
            ctypes.c_long,
            ctypes.POINTER(_PROPERTYKEY),
            ctypes.POINTER(_PROPVARIANT),
        )

        # PKEY_Device_FriendlyName
        pk_name = _PROPERTYKEY(
            _guid_from_string(_PKEY_DEVICE_FRIENDLY_NAME_GUID),
            _PKEY_DEVICE_FRIENDLY_NAME_PID,
        )
        pv_name = _PROPVARIANT()
        try:
            if get_value(store_ptr, ctypes.byref(pk_name), ctypes.byref(pv_name)) >= 0:
                if pv_name.vt == _VT_LPWSTR and pv_name.val.pwszVal:
                    name = str(pv_name.val.pwszVal).strip()
        finally:
            ole32.PropVariantClear(ctypes.byref(pv_name))

        # PKEY_AudioEndpoint_FormFactor
        pk_ff = _PROPERTYKEY(
            _guid_from_string(_PKEY_AUDIO_ENDPOINT_FORM_FACTOR_GUID),
            _PKEY_AUDIO_ENDPOINT_FORM_FACTOR_PID,
        )
        pv_ff = _PROPVARIANT()
        try:
            if get_value(store_ptr, ctypes.byref(pk_ff), ctypes.byref(pv_ff)) >= 0:
                if pv_ff.vt == _VT_UI4:
                    form_factor = FORM_FACTOR_MAP.get(int(pv_ff.val.ulVal), "unknown")
        finally:
            ole32.PropVariantClear(ctypes.byref(pv_ff))
    finally:
        _com_release(store_ptr)

    return name, form_factor


def list_windows_audio_output_devices() -> list[AudioOutputDevice]:
    """Enumerate all active Windows audio playback devices using Core Audio COM."""
    if sys.platform != "win32":
        return []

    ole32 = ctypes.windll.ole32
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_GUID),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None
    ole32.PropVariantClear.argtypes = [ctypes.POINTER(_PROPVARIANT)]
    ole32.PropVariantClear.restype = ctypes.c_long

    should_uninit = _init_com(ole32)
    enumerator_ptr = ctypes.c_void_p()
    collection_ptr = ctypes.c_void_p()
    default_dev_ptr = ctypes.c_void_p()

    try:
        clsid = _guid_from_string(_CLSID_MM_DEVICE_ENUMERATOR)
        iid = _guid_from_string(_IID_IMM_DEVICE_ENUMERATOR)
        hr = ole32.CoCreateInstance(
            ctypes.byref(clsid), None, _CLSCTX_ALL, ctypes.byref(iid), ctypes.byref(enumerator_ptr)
        )
        if hr < 0 or not enumerator_ptr.value:
            return []

        # Read default render device ID (eConsole)
        default_id = ""
        get_default = _vtable_func(
            enumerator_ptr,
            4,
            ctypes.c_long,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.POINTER(ctypes.c_void_p),
        )
        if get_default(enumerator_ptr, _E_RENDER, _E_CONSOLE, ctypes.byref(default_dev_ptr)) >= 0:
            if default_dev_ptr.value:
                default_id = _read_device_id(default_dev_ptr, ole32)

        # Enumerate all active render endpoints
        enum_endpoints = _vtable_func(
            enumerator_ptr,
            3,
            ctypes.c_long,
            ctypes.c_uint,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p),
        )
        hr = enum_endpoints(enumerator_ptr, _E_RENDER, _DEVICE_STATE_ACTIVE, ctypes.byref(collection_ptr))
        if hr < 0 or not collection_ptr.value:
            return []

        get_count = _vtable_func(collection_ptr, 3, ctypes.c_long, ctypes.POINTER(wintypes.UINT))
        count = wintypes.UINT(0)
        if get_count(collection_ptr, ctypes.byref(count)) < 0:
            return []

        item_fn = _vtable_func(
            collection_ptr, 4, ctypes.c_long, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p)
        )
        devices: list[AudioOutputDevice] = []
        for idx in range(int(count.value)):
            dev_ptr = ctypes.c_void_p()
            if item_fn(collection_ptr, idx, ctypes.byref(dev_ptr)) < 0 or not dev_ptr.value:
                continue
            try:
                dev_id = _read_device_id(dev_ptr, ole32)
                name, form_factor = _read_device_properties(dev_ptr, ole32)
                if dev_id and name:
                    devices.append(
                        AudioOutputDevice(
                            device_id=dev_id,
                            name=name,
                            is_default=(dev_id == default_id),
                            form_factor=form_factor,
                        )
                    )
            finally:
                _com_release(dev_ptr)

        return devices
    except Exception:
        return []
    finally:
        _com_release(default_dev_ptr)
        _com_release(collection_ptr)
        _com_release(enumerator_ptr)
        if should_uninit:
            ole32.CoUninitialize()


def set_windows_default_audio_output(device_id: str) -> tuple[bool, str]:
    """Switch the Windows default audio playback device via IPolicyConfig COM."""
    if sys.platform != "win32":
        return False, "Audio output switching is only supported on Windows."
    if not device_id or not device_id.strip():
        return False, "Missing audio device ID."

    ole32 = ctypes.windll.ole32
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_GUID),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long

    should_uninit = _init_com(ole32)
    policy_ptr = ctypes.c_void_p()

    try:
        clsid = _guid_from_string(_CLSID_POLICY_CONFIG_CLIENT)

        # Try IPolicyConfig (slot 13) first, then IPolicyConfigVista (slot 12) as fallback.
        slot_index = 13
        iid = _guid_from_string(_IID_IPOLICY_CONFIG)
        hr = ole32.CoCreateInstance(
            ctypes.byref(clsid), None, _CLSCTX_ALL, ctypes.byref(iid), ctypes.byref(policy_ptr)
        )
        if hr < 0 or not policy_ptr.value:
            policy_ptr = ctypes.c_void_p()
            slot_index = 12
            iid_vista = _guid_from_string(_IID_IPOLICY_CONFIG_VISTA)
            hr = ole32.CoCreateInstance(
                ctypes.byref(clsid), None, _CLSCTX_ALL, ctypes.byref(iid_vista), ctypes.byref(policy_ptr)
            )
            if hr < 0 or not policy_ptr.value:
                return False, f"CoCreateInstance(IPolicyConfig) failed: 0x{hr & 0xFFFFFFFF:08X}"

        set_default_endpoint = _vtable_func(
            policy_ptr, slot_index, ctypes.c_long, wintypes.LPCWSTR, ctypes.c_uint
        )
        for role in (_E_CONSOLE, _E_MULTIMEDIA, _E_COMMUNICATIONS):
            hr = set_default_endpoint(policy_ptr, device_id, role)
            if hr < 0:
                return False, f"SetDefaultEndpoint(role={role}) failed: 0x{hr & 0xFFFFFFFF:08X}"
        return True, "ok"
    except Exception as exc:
        return False, str(exc)
    finally:
        _com_release(policy_ptr)
        if should_uninit:
            ole32.CoUninitialize()
