from __future__ import annotations

import argparse
import glob
import math
import os
import select
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")

from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gsk, Gtk, Pango  # noqa: E402

from . import __version__
from .autostart import AutostartManager
from . import bindings as BM
from . import protocol as P
from .hidraw import HidrawTransport, choose_device, enumerate_hidraw
from .macros import DEFAULT_CATEGORY, MacroStore

ASSETS = Path(__file__).resolve().parent / "assets"
MODELS = P.load_models()
RATE_COLORS = {
    125: "#40df87",
    250: "#22d3ee",
    500: "#facc15",
    1000: "#ff5a5f",
}
RATE_COLOR_NAMES = {
    125: "绿色",
    250: "青蓝色",
    500: "黄色",
    1000: "红色",
}
DPI_LEVEL_COLORS = {
    1: "#ff5a5f",
    2: "#40df87",
    3: "#3b82f6",
    4: "#c084fc",
    5: "#facc15",
    6: "#22d3ee",
}
DPI_LEVEL_COLOR_NAMES = {
    1: "红色",
    2: "绿色",
    3: "蓝色",
    4: "紫色",
    5: "黄色",
    6: "青蓝色",
}


def mouse_image_for_rate(model_id: str | None, wireless_rate: int | None) -> Path:
    base = ASSETS / "mice" / f"{model_id}.png"
    if model_id and wireless_rate in RATE_COLORS:
        variant = ASSETS / "mice" / f"{model_id}-{wireless_rate}.png"
        if variant.exists():
            return variant
    if base.exists():
        return base
    return ASSETS / "generic-mouse.png"


def mouse_image_for_dpi_level(model_id: str | None, dpi_level: int | None) -> Path:
    base = ASSETS / "mice" / f"{model_id}.png"
    if model_id and dpi_level in DPI_LEVEL_COLORS:
        variant = ASSETS / "mice" / f"{model_id}-dpi-{dpi_level}.png"
        if variant.exists():
            return variant
    if base.exists():
        return base
    return ASSETS / "generic-mouse.png"


_GDK_KEY_TO_HID = {
    "Return": 0x28, "KP_Enter": 0x58, "Escape": 0x29, "BackSpace": 0x2A,
    "Tab": 0x2B, "ISO_Left_Tab": 0x2B, "space": 0x2C,
    "minus": 0x2D, "equal": 0x2E, "bracketleft": 0x2F, "bracketright": 0x30,
    "backslash": 0x31, "semicolon": 0x33, "apostrophe": 0x34, "grave": 0x35,
    "comma": 0x36, "period": 0x37, "slash": 0x38, "Caps_Lock": 0x39,
    "Print": 0x46, "Sys_Req": 0x46, "Scroll_Lock": 0x47, "Pause": 0x48,
    "Insert": 0x49, "Home": 0x4A, "Prior": 0x4B, "Delete": 0x4C,
    "End": 0x4D, "Next": 0x4E, "Right": 0x4F, "Left": 0x50,
    "Down": 0x51, "Up": 0x52, "Num_Lock": 0x53, "KP_Divide": 0x54,
    "KP_Multiply": 0x55, "KP_Subtract": 0x56, "KP_Add": 0x57,
    "KP_Decimal": 0x63, "Menu": 0x65,
}
_GDK_SHIFTED_KEYS = {
    "exclam": 0x1E, "at": 0x1F, "numbersign": 0x20, "dollar": 0x21,
    "percent": 0x22, "asciicircum": 0x23, "ampersand": 0x24,
    "asterisk": 0x25, "parenleft": 0x26, "parenright": 0x27,
    "underscore": 0x2D, "plus": 0x2E, "braceleft": 0x2F,
    "braceright": 0x30, "bar": 0x31, "colon": 0x33, "quotedbl": 0x34,
    "asciitilde": 0x35, "less": 0x36, "greater": 0x37, "question": 0x38,
}
_GDK_MODIFIER_KEYS = {
    "Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R",
    "Super_L", "Super_R", "Meta_L", "Meta_R", "ISO_Level3_Shift",
    "ISO_Level5_Shift",
}


def gdk_keyval_to_hid_usage(keyval: int) -> int | None:
    name = Gdk.keyval_name(Gdk.keyval_to_lower(keyval))
    if not name:
        return None
    if len(name) == 1 and "a" <= name <= "z":
        return 0x04 + ord(name) - ord("a")
    if len(name) == 1 and "0" <= name <= "9":
        return 0x27 if name == "0" else 0x1E + int(name) - 1
    if name.startswith("F") and name[1:].isdigit() and 1 <= int(name[1:]) <= 12:
        return 0x3A + int(name[1:]) - 1
    if name.startswith("KP_") and len(name) == 4 and name[3].isdigit():
        digit = int(name[3])
        return 0x62 if digit == 0 else 0x59 + digit - 1
    return _GDK_SHIFTED_KEYS.get(name, _GDK_KEY_TO_HID.get(name))


def gdk_modifiers_to_names(state: Gdk.ModifierType) -> list[str]:
    names: list[str] = []
    if state & Gdk.ModifierType.CONTROL_MASK:
        names.append("ctrl")
    if state & Gdk.ModifierType.SHIFT_MASK:
        names.append("shift")
    if state & Gdk.ModifierType.ALT_MASK:
        names.append("alt")
    if state & (Gdk.ModifierType.SUPER_MASK | Gdk.ModifierType.META_MASK):
        names.append("win")
    return names


# ---------------------------------------------------------------------------
# Device layer
# ---------------------------------------------------------------------------


class DeviceUnavailable(RuntimeError):
    pass


class DeviceManager:
    """Synchronous device operations; the GUI runs these on worker threads."""

    def __init__(self) -> None:
        self.transport: HidrawTransport | None = None
        self.info = None
        self.model_id: str | None = None
        self.model: dict[str, Any] | None = None
        self.firmware: int | None = None
        self.receiver_model_id: str | None = None
        self.receiver_firmware: int | None = None
        self.dpi_state: P.DpiState | None = None
        self.usb_rates: list[int] = [1000] * 4
        self.wl_rates: list[int] = [1000] * 4
        self.dpi_levels: tuple[int, ...] = ()
        self.mode = 0
        self.advance: dict[str, Any] = {}
        self.button_bindings: list[int] = BM.default_values()
        self.last_button_backup: str | None = None
        self.demo = False
        self.last_error: str | None = None
        self._io_lock = threading.RLock()

    def close(self) -> None:
        with self._io_lock:
            if self.transport:
                try:
                    self.transport.close()
                except Exception:
                    pass
            self.transport = None

    def _default_values(self, model: dict[str, Any] | None) -> tuple[int, ...]:
        if not model:
            return tuple([8, 16, 24, 32, 48, 64, 80, 128])
        profile = model.get("default_profile", {}).get("dpis", [])
        vals: list[int] = []
        for item in profile:
            if item.get("Open", True):
                dpi = int(item.get("DPI", 0))
                try:
                    vals.append(P.dpi_to_value(model, dpi))
                except Exception:
                    # Fallback for model data where config.json was unavailable.
                    table = model.get("dpi_table", [])
                    maxd = max((int(x.get("dpi", 0)) for x in table), default=12800)
                    vals.append(round(dpi * 128 / maxd) if maxd else 0)
        vals = vals[:8]
        vals += [0xFF] * (8 - len(vals))
        return tuple(vals)

    def _demo_model(self) -> dict[str, Any]:
        return MODELS.get("0x00710107") or next(iter(MODELS.values()))

    def connect(self, demo: bool = False) -> dict[str, Any]:
        self.close()
        self.last_error = None
        if demo:
            self.demo = True
            self.model = self._demo_model()
            self.model_id = self.model.get("id")
            self.firmware = int(self.model.get("firmware_version", "0xE202"), 16) if isinstance(self.model.get("firmware_version"), str) else 0xE202
            values = self._default_values(self.model)
            count = len([v for v in values if v != 0xFF])
            selected = next((int(x.get("Level", 1)) for x in self.model.get("default_profile", {}).get("dpis", []) if x.get("Select")), 1)
            current_value = values[selected - 1] if 0 <= selected - 1 < len(values) else values[0]
            prof = self.model.get("default_profile", {})
            self.usb_rates = [P.WIRE_TO_RATE.get(int(x), int(x)) for x in prof.get("usb_reports", [3, 3, 3, 3])]
            self.wl_rates = [P.WIRE_TO_RATE.get(int(x), int(x)) for x in prof.get("wl_reports", [3, 3, 3, 3])]
            self.dpi_levels = tuple([selected - 1] + [i for i in range(count) if i != selected - 1][:3])
            self.mode = 0
            self.dpi_state = P.DpiState(
                current_value=current_value, values=values, profile_index=0,
                levels=self.dpi_levels, mode=self.mode,
            )
            self.advance = dict(prof.get("advance", {}))
            self.button_bindings = BM.default_values()
            self.receiver_model_id = "0x01660003"
            self.receiver_firmware = 0x0602
            self.info = type("DemoInfo", (), {"path": "演示模式", "name": "INPHIC V2 (demo)", "vendor": P.VID, "product": P.PID})()
            return self.snapshot()

        self.demo = False
        try:
            info = choose_device(None)
        except RuntimeError as e:
            raise DeviceUnavailable(str(e)) from e
        try:
            self.transport = HidrawTransport(info.path)
        except PermissionError as e:
            raise DeviceUnavailable(
                f"没有权限打开 {info.path}。请安装 udev 规则，或临时执行 sudo chmod a+rw {info.path}"
            ) from e
        except FileNotFoundError as e:
            raise DeviceUnavailable(
                f"设备节点 {info.path} 不存在。接收器已在 sysfs 中识别，请重新插拔接收器或重新加载 udev 规则。"
            ) from e

        self.info = info
        last_error: Exception | None = None
        mi = None
        resp = None
        for _ in range(2):
            try:
                resp = self.transport.transaction(P.packet_get_mouse_model_info(), timeout=0.5, retries=3)
                mi = P.parse_model_info(resp)
                break
            except TimeoutError as e:
                last_error = e
                try:
                    self.transport.transaction(P.packet_get_mouse_device_info(0, 0), timeout=0.35, retries=1)
                except Exception:
                    pass
        if mi is None:
            try:
                resp = self.transport.transaction(P.packet_get_model_info(), timeout=0.5, retries=3)
                fallback = P.parse_model_info(resp)
            except TimeoutError:
                self.close()
                raise DeviceUnavailable(f"鼠标本体未响应，请移动鼠标或重新开关鼠标后重试：{last_error}")
            if fallback.model_id in P.DONGLE_NAMES:
                self.close()
                raise DeviceUnavailable("鼠标本体未响应，请移动鼠标或重新开关鼠标后重试")
            mi = fallback
        self.model_id = mi.model_id
        self.firmware = mi.firmware
        try:
            dongle_resp = self.transport.transaction(P.packet_get_model_info(), timeout=0.5, retries=2)
            dmi = P.parse_model_info(dongle_resp)
            self.receiver_model_id = dmi.model_id
            self.receiver_firmware = dmi.firmware
        except Exception:
            self.receiver_model_id = None
            self.receiver_firmware = None
        self.model = MODELS.get(mi.model_id) or MODELS.get(mi.model_id.upper())
        if not self.model:
            self.model = {
                "id": mi.model_id,
                "name": "",
                "dpi_table": [],
                "default_profile": {"dpis": [], "usb_reports": [3, 3, 3, 3], "wl_reports": [3, 3, 3, 3], "led": {}, "advance": {}},
            }
        try:
            dresp = self.transport.transaction(P.packet_get_dpi_info(0), timeout=0.5, retries=2)
            self.dpi_state = P.parse_dpi_state(dresp)
        except Exception:
            values = self._default_values(self.model)
            selected = next((int(x.get("Level", 1)) for x in self.model.get("default_profile", {}).get("dpis", []) if x.get("Select")), 1)
            current_value = values[selected - 1] if 0 <= selected - 1 < len(values) else values[0]
            self.dpi_state = P.DpiState(current_value=current_value, values=values, profile_index=selected - 1)
        try:
            mresp = self.transport.transaction(P.packet_get_mouse_device_info(0, 0), timeout=0.5, retries=2)
            mdi = P.parse_mouse_device_info(mresp)
            self.mode = mdi.mode
            self.dpi_levels = mdi.dpi_levels
            if mdi.usb_rates:
                self.usb_rates = list(mdi.usb_rates)
            if mdi.wl_rates:
                self.wl_rates = list(mdi.wl_rates)
            self.advance = dict(mdi.advance)
            if self.dpi_state is not None:
                self.dpi_state = self._state_with_active_level(self.dpi_state)
        except Exception:
            pass
        prof = self.model.get("default_profile", {})
        if not self.advance:
            self.advance = dict(prof.get("advance", {}))
        try:
            self.button_bindings = self.read_button_bindings(self.mode)
        except Exception as e:
            self.button_bindings = BM.default_values()
            print(f"button map read failed: {e}", file=sys.stderr, flush=True)
        else:
            try:
                assert self.transport
                BM.BindingFlashIO(self.transport).reload_keymap()
            except Exception as e:
                print(f"button map reload on connect failed: {e}", file=sys.stderr, flush=True)
        return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        model = self.model
        return {
            "connected": self.transport is not None or self.demo,
            "demo": self.demo,
            "path": getattr(self.info, "path", ""),
            "name": getattr(self.info, "name", ""),
            "model_id": self.model_id,
            "model_name": P.model_name(model) if model else "",
            "firmware": self.firmware,
            "receiver_model_id": self.receiver_model_id,
            "receiver_firmware": self.receiver_firmware,
            "receiver_name": P.dongle_name(self.receiver_model_id),
            "model": model,
            "dpi_state": self.dpi_state,
            "usb_rates": list(self.usb_rates),
            "wl_rates": list(self.wl_rates),
            "dpi_levels": list(self.dpi_levels),
            "mode": self.mode,
            "advance": dict(self.advance),
            "button_bindings": list(self.button_bindings),
            "button_backup": self.last_button_backup,
            "error": self.last_error,
        }

    def _refresh_mouse_info_locked(self) -> None:
        assert self.transport
        try:
            resp = self.transport.transaction(P.packet_get_mouse_device_info(0, 0), timeout=0.5, retries=2)
            mdi = P.parse_mouse_device_info(resp)
            self.mode = mdi.mode
            self.dpi_levels = mdi.dpi_levels
            if mdi.usb_rates:
                self.usb_rates = list(mdi.usb_rates)
            if mdi.wl_rates:
                self.wl_rates = list(mdi.wl_rates)
            self.advance = dict(mdi.advance)
        except Exception:
            # A refresh failure must not turn a successful Flash write into a
            # write failure. The caller performs an explicit readback check.
            pass

    def read_button_bindings(self, mode: int | None = None) -> list[int]:
        self._ensure()
        with self._io_lock:
            profile = self.mode if mode is None else int(mode)
            if not 0 <= profile <= 3:
                raise ValueError("按键配置层必须在 0..3")
            if self.demo:
                return list(self.button_bindings)
            assert self.transport
            return BM.BindingFlashIO(self.transport).read_bindings(profile)

    def apply_button_bindings(self, values: list[int], mode: int | None = None) -> dict[str, Any]:
        """Write one profile key table with backup, readback, and rollback."""
        self._ensure()
        with self._io_lock:
            profile = self.mode if mode is None else int(mode)
            if not 0 <= profile <= 3:
                raise ValueError("按键配置层必须在 0..3")
            vals = BM.validate_values(values)
            if self.demo:
                self.button_bindings = vals
                return self.snapshot()

            assert self.transport
            written, backup_path = BM.BindingFlashIO(self.transport).write_bindings(profile, vals)
            self.button_bindings = written
            self.last_button_backup = str(backup_path)
            self._refresh_mouse_info_locked()
            return self.snapshot()

    def _ensure(self) -> None:
        if not (self.demo or self.transport):
            raise DeviceUnavailable("设备未连接")

    def apply_dpi(self, values: list[int], levels: list[int] | None = None) -> dict[str, Any]:
        self._ensure()
        with self._io_lock:
            if self.demo:
                vals = list(values)[:8] + [0xFF] * max(0, 8 - len(values))
                prev = self.dpi_state
                self.dpi_state = P.DpiState(prev.current_value if prev else (values[0] if values else 0), tuple(vals), prev.profile_index if prev else 0)
                return self.snapshot()
            assert self.transport
            resp = self.transport.transaction(P.packet_set_dpi_values(values), timeout=0.8, retries=3)
            try:
                self.dpi_state = self._state_with_active_level(P.parse_dpi_state(resp))
            except Exception:
                vals = list(values)[:8] + [0xFF] * max(0, 8 - len(values))
                prev = self.dpi_state
                self.dpi_state = P.DpiState(prev.current_value if prev else (values[0] if values else 0), tuple(vals), prev.profile_index if prev else 0)
            if levels is not None and len(levels) == 4:
                self.transport.transaction(P.packet_set_dpi_levels([x - 1 for x in levels]), timeout=0.8, retries=3)
            return self.snapshot()

    def _state_with_active_level(self, state: P.DpiState) -> P.DpiState:
        level = self.dpi_levels[self.mode] if 0 <= self.mode < len(self.dpi_levels) else None
        current = state.current_value
        # DPILevels from 0x60 are zero-based indexes into the 0x62 value table.
        if level is not None and 0 <= level < len(state.values):
            candidate = state.values[level]
            if candidate != 0xFF:
                current = candidate
        return P.DpiState(
            current_value=current,
            values=state.values,
            profile_index=state.profile_index,
            levels=self.dpi_levels,
            mode=self.mode,
        )

    def switch_active_level(self, level: int) -> dict[str, Any]:
        """Switch the current profile to a zero-based DPI level."""
        self._ensure()
        if not 0 <= int(level) <= 7:
            raise DeviceUnavailable("DPI 档位必须在 0..7")
        with self._io_lock:
            if self.demo:
                levels = list(self.dpi_levels) or [0, 0, 0, 0]
                if not 0 <= self.mode < len(levels):
                    self.mode = 0
                levels[self.mode] = int(level)
                self.dpi_levels = tuple(levels)
                if self.dpi_state is not None:
                    self.dpi_state = self._state_with_active_level(self.dpi_state)
                return self.snapshot()
            assert self.transport
            levels = list(self.dpi_levels)
            if len(levels) < 4:
                levels = [0, 0, 0, 0]
            if not 0 <= self.mode < len(levels):
                self.mode = 0
            levels[self.mode] = int(level)
            resp = self.transport.transaction(P.packet_set_dpi_levels(levels), timeout=0.8, retries=3)
            try:
                mdi = P.parse_mouse_device_info(resp)
                self.mode = mdi.mode
                self.dpi_levels = mdi.dpi_levels
                if mdi.usb_rates:
                    self.usb_rates = list(mdi.usb_rates)
                if mdi.wl_rates:
                    self.wl_rates = list(mdi.wl_rates)
                self.advance = dict(mdi.advance)
            except Exception:
                self.dpi_levels = tuple(levels)
            dresp = self.transport.transaction(P.packet_get_dpi_info(0), timeout=0.5, retries=2)
            self.dpi_state = self._state_with_active_level(P.parse_dpi_state(dresp))
            return self.snapshot()

    def read_dpi(self) -> P.DpiState:
        """Read DPI state without rebuilding the UI; used by the OSD poller."""
        self._ensure()
        with self._io_lock:
            if self.demo:
                assert self.dpi_state is not None
                return self.dpi_state
            assert self.transport
            try:
                mresp = self.transport.transaction(P.packet_get_mouse_device_info(0, 0), timeout=0.35, retries=1)
                mdi = P.parse_mouse_device_info(mresp)
                self.mode = mdi.mode
                self.dpi_levels = mdi.dpi_levels
                if mdi.usb_rates:
                    self.usb_rates = list(mdi.usb_rates)
                if mdi.wl_rates:
                    self.wl_rates = list(mdi.wl_rates)
                self.advance = dict(mdi.advance)
            except Exception:
                pass
            resp = self.transport.transaction(P.packet_get_dpi_info(0), timeout=0.35, retries=1)
            state = P.parse_dpi_state(resp)
            self.dpi_state = self._state_with_active_level(state)
            return self.dpi_state

    def read_dpi_fast(self) -> P.DpiState:
        """Fast DPI-level poll: only 0x60, using cached 0x62 value table."""
        self._ensure()
        with self._io_lock:
            if self.demo:
                assert self.dpi_state is not None
                return self.dpi_state
            assert self.transport
            mresp = self.transport.transaction(P.packet_get_mouse_device_info(0, 0), timeout=0.2, retries=1)
            mdi = P.parse_mouse_device_info(mresp)
            self.mode = mdi.mode
            self.dpi_levels = mdi.dpi_levels
            if mdi.usb_rates:
                self.usb_rates = list(mdi.usb_rates)
            if mdi.wl_rates:
                self.wl_rates = list(mdi.wl_rates)
            self.advance = dict(mdi.advance)
            if self.dpi_state is None:
                resp = self.transport.transaction(P.packet_get_dpi_info(0), timeout=0.2, retries=1)
                self.dpi_state = P.parse_dpi_state(resp)
            self.dpi_state = self._state_with_active_level(self.dpi_state)
            return self.dpi_state

    def apply_rates(self, usb: list[int], wl: list[int]) -> dict[str, Any]:
        self._ensure()
        with self._io_lock:
            if self.demo:
                self.usb_rates, self.wl_rates = list(usb), list(wl)
                return self.snapshot()
            assert self.transport
            self.transport.transaction(P.packet_set_report_rate(usb, wl), timeout=0.8, retries=3)
            self.usb_rates, self.wl_rates = list(usb), list(wl)
            return self.snapshot()

    def apply_advance(self, adv: dict[str, Any]) -> dict[str, Any]:
        self._ensure()
        with self._io_lock:
            if self.demo:
                self.advance = dict(adv)
                return self.snapshot()
            assert self.transport
            resp = self.transport.transaction(P.packet_set_advance(adv), timeout=0.8, retries=3)
            try:
                self.advance = dict(P.parse_mouse_device_info(resp).advance)
            except Exception:
                self.advance = dict(adv)
            return self.snapshot()

    def reset(self) -> dict[str, Any]:
        self._ensure()
        with self._io_lock:
            if self.demo:
                return self.snapshot()
            assert self.transport
            self.transport.transaction(P.packet_reset(), timeout=0.8, retries=2)
            return self.snapshot()


# ---------------------------------------------------------------------------
# Styling and small widget helpers
# ---------------------------------------------------------------------------


CSS = """
* {
  font-family: "Noto Sans CJK SC", "Noto Sans SC", "Noto Sans", sans-serif;
}
window, .inphic-window {
  background-color: #0b0e13;
  color: #eef2f8;
}
headerbar {
  background-color: #0b0e13;
  border-bottom: 1px solid #202634;
  min-height: 62px;
  box-shadow: none;
}
headerbar button {
  min-height: 34px;
  min-width: 34px;
  border-radius: 10px;
}
.sidebar {
  background-color: #10141c;
  border-right: 1px solid #202634;
  padding: 18px 12px 14px 12px;
}
.brand-row {
  padding: 8px 8px 20px 8px;
}
.brand-logo {
  margin: 0;
}
.brand-mark {
  font-size: 22px;
  font-weight: 900;
  letter-spacing: 2px;
  color: #ffffff;
}
.brand-accent {
  color: #ff6a2a;
}
.brand-sub {
  color: #7f8ba0;
  font-size: 10px;
  letter-spacing: 1px;
}
.nav-list {
  background: transparent;
}
.nav-row {
  border-radius: 11px;
  margin: 2px 0;
  padding: 1px 2px;
}
.nav-row:hover {
  background-color: #1a2130;
}
.nav-row.selected {
  background-color: #242c3c;
}
.nav-content {
  padding: 10px 12px;
}
.nav-label {
  color: #aab3c3;
  font-size: 13px;
  font-weight: 600;
}
.nav-row.selected .nav-label {
  color: #ffffff;
}
.nav-row.selected .nav-icon {
  color: #ff7a3d;
}
.nav-icon {
  color: #7f8ba0;
}
.sidebar-footer {
  border-top: 1px solid #202634;
  padding-top: 12px;
}
.connection-pill {
  border-radius: 999px;
  padding: 5px 10px;
  font-size: 11px;
  font-weight: 700;
  background-color: #2a1b20;
  color: #ff9b9b;
}
.connection-pill.connected {
  background-color: #133326;
  color: #6ee7ad;
}
.connection-pill.demo {
  background-color: #322714;
  color: #ffc46b;
}
.page {
  background-color: #0b0e13;
}
.page-header {
  margin-bottom: 2px;
}
.page-title {
  font-size: 25px;
  font-weight: 800;
  color: #f7f9fd;
}
.page-subtitle {
  color: #8792a6;
  font-size: 12px;
}
.card {
  background-color: #151a24;
  border: 1px solid #252d3c;
  border-radius: 18px;
  padding: 20px;
}
.card.soft {
  background-color: #111620;
}
.card-title {
  font-size: 15px;
  font-weight: 700;
  color: #f4f7fc;
}
.card-subtitle {
  font-size: 11px;
  color: #7d899d;
}
.muted {
  color: #8792a6;
  font-size: 11px;
}
.tiny {
  color: #6d788b;
  font-size: 10px;
}
.big-model {
  font-size: 30px;
  font-weight: 800;
  color: #ffffff;
}
.model-id {
  font-size: 12px;
  color: #8792a6;
}
.mouse-stage {
  background-color: #10151f;
  border: 1px solid #222b3a;
  border-radius: 18px;
}
.stat-grid {
  background: transparent;
}
.stat-card {
  background-color: #101520;
  border: 1px solid #232b3a;
  border-radius: 13px;
  padding: 12px 14px;
}
.stat-label {
  font-size: 10px;
  color: #7f8ba0;
  letter-spacing: 0.5px;
}
.stat-value {
  font-size: 21px;
  font-weight: 800;
  color: #ff7a3d;
}
.stat-value.small {
  font-size: 14px;
  color: #e5ebf5;
}
.stat-value.rate-125,
.overview-rate-caption.rate-125 {
  color: #40df87;
}
.stat-value.rate-250,
.overview-rate-caption.rate-250 {
  color: #22d3ee;
}
.stat-value.rate-500,
.overview-rate-caption.rate-500 {
  color: #facc15;
}
.stat-value.rate-1000,
.overview-rate-caption.rate-1000 {
  color: #ff5a5f;
}
.stat-value.dpi-1,
.overview-rate-caption.dpi-1 {
  color: #ff5a5f;
}
.stat-value.dpi-2,
.overview-rate-caption.dpi-2 {
  color: #40df87;
}
.stat-value.dpi-3,
.overview-rate-caption.dpi-3 {
  color: #3b82f6;
}
.stat-value.dpi-4,
.overview-rate-caption.dpi-4 {
  color: #c084fc;
}
.stat-value.dpi-5,
.overview-rate-caption.dpi-5 {
  color: #facc15;
}
.stat-value.dpi-6,
.overview-rate-caption.dpi-6 {
  color: #22d3ee;
}
.overview-rate-caption {
  font-size: 10px;
  font-weight: 700;
  padding-bottom: 12px;
}
.pill {
  border-radius: 999px;
  padding: 5px 10px;
  background-color: #1d2534;
  color: #aeb8c8;
  font-size: 10px;
  font-weight: 600;
}
.primary {
  background-color: #ff6a2a;
  color: #ffffff;
  border-radius: 10px;
  font-weight: 700;
  padding: 8px 14px;
}
.primary:hover {
  background-color: #ff7d46;
}
.secondary {
  background-color: #202838;
  color: #d9e1ee;
  border-radius: 10px;
  font-weight: 600;
  padding: 8px 14px;
}
.secondary:hover {
  background-color: #283246;
}
.danger {
  background-color: #321d22;
  color: #ff9b9b;
  border-radius: 10px;
  font-weight: 600;
}
.field-label {
  color: #bbc5d4;
  font-size: 12px;
  font-weight: 600;
}
.section-rule {
  background-color: #232b3a;
  min-height: 1px;
}
.dropdown {
  min-height: 34px;
}
.scale {
  color: #ff7a3d;
}
.preview-card {
  background-color: #0e131d;
  border: 1px solid #232c3d;
  border-radius: 16px;
}
.buttons-stage {
  background-color: #0e131d;
  border: 1px solid #232c3d;
  border-radius: 16px;
  padding: 12px;
}
.key-hotspot {
  background-color: transparent;
  border: 1px solid transparent;
  border-radius: 8px;
  padding: 2px 5px;
  min-height: 24px;
  min-width: 92px;
  box-shadow: none;
}
.key-hotspot:hover {
  background-color: rgba(255, 122, 61, 0.12);
  border-color: rgba(255, 122, 61, 0.55);
}
.key-hotspot.active {
  background-color: rgba(255, 106, 42, 0.24);
  border-color: #ff7a3d;
}
.key-hotspot label {
  color: #c4cddd;
  font-size: 10px;
  font-weight: 700;
}
.key-hotspot.active label,
.key-hotspot:hover label {
  color: #ffab7f;
}
.binding-editor {
  background-color: #111721;
  border: 1px solid #252e3e;
  border-radius: 16px;
  padding: 16px;
}
.binding-selected {
  color: #ff8a4c;
  font-size: 22px;
  font-weight: 900;
}
.binding-meta {
  color: #7f8ba0;
  font-size: 10px;
}
.category-toggle {
  background-color: #1a2230;
  color: #aeb8c8;
  border: 1px solid #293447;
  border-radius: 999px;
  padding: 5px 10px;
  min-height: 24px;
  font-size: 11px;
}
.category-toggle:checked {
  background-color: #ff6a2a;
  border-color: #ff6a2a;
  color: #ffffff;
}
.category-toggle.selected {
  background-color: #ff6a2a;
  border-color: #ff6a2a;
  color: #ffffff;
}
.binding-option {
  background-color: #17202d;
  color: #d9e1ee;
  border: 1px solid #293447;
  border-radius: 9px;
  padding: 7px 10px;
  min-height: 28px;
  font-size: 11px;
}
.binding-option:hover {
  background-color: #213047;
  border-color: #ff7a3d;
}
.binding-option.selected {
  background-color: rgba(255, 106, 42, 0.24);
  border-color: #ff7a3d;
  color: #ffad83;
}
.key-capture {
  background-color: #0d121b;
  color: #f3f6fb;
  border: 1px solid #344258;
  border-radius: 10px;
  min-height: 48px;
  padding: 8px 12px;
}
.key-capture:hover,
.key-capture:focus {
  border-color: #ff7a3d;
  background-color: #141c28;
}
.key-capture label {
  color: #f3f6fb;
  font-size: 14px;
  font-weight: 700;
}
.binding-note {
  background-color: #191714;
  border: 1px solid #4b3829;
  border-radius: 10px;
  padding: 10px;
  color: #d7a986;
  font-size: 11px;
}
.empty-card {
  background-color: #131923;
  border: 1px solid #252e3e;
  border-radius: 20px;
  padding: 38px;
}
.empty-title {
  font-size: 20px;
  font-weight: 800;
  color: #f1f5fb;
}
.empty-text {
  color: #8792a6;
  font-size: 12px;
}
.warning-text {
  color: #ffb86c;
  font-size: 11px;
}
.dpi-bubble {
  background-color: rgba(19, 24, 33, 0.98);
  border: 1px solid #34405a;
  border-radius: 20px;
  padding: 16px 20px 15px 20px;
  min-width: 300px;
  box-shadow: 0 14px 38px rgba(0, 0, 0, 0.48);
}
.dpi-bubble-eyebrow {
  color: #8b96aa;
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 1.2px;
}
.dpi-bubble-number {
  color: #ff8a4c;
  font-size: 44px;
  font-weight: 900;
}
.dpi-bubble-unit {
  color: #aeb8c8;
  font-size: 14px;
  font-weight: 700;
}
.dpi-bubble-model {
  color: #7f8ba0;
  font-size: 11px;
}
.dpi-bubble progressbar trough {
  background-color: #2a3345;
  min-height: 8px;
  border-radius: 99px;
}
.dpi-bubble progressbar progress {
  background-color: #ff6a2a;
  min-height: 8px;
  border-radius: 99px;
}
.global-actionbar {
  background-color: #0f141d;
  border-top: 1px solid #202634;
  padding: 10px 18px;
}
"""


def hbox(spacing: int = 8, **kwargs) -> Gtk.Box:
    b = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=spacing)
    for k, v in kwargs.items():
        setattr(b, k, v) if hasattr(b, k) else None
    return b


def vbox(spacing: int = 8) -> Gtk.Box:
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)


def label(text: str, css: str | None = None, xalign: float = 0.0, wrap: bool = False) -> Gtk.Label:
    w = Gtk.Label(label=text, xalign=xalign)
    if wrap:
        w.set_wrap(True)
        w.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if css:
        w.add_css_class(css)
    return w


def css_class(widget: Gtk.Widget, *classes: str) -> Gtk.Widget:
    for c in classes:
        widget.add_css_class(c)
    return widget


def button(text: str, css: str | None = None, icon: str | None = None) -> Gtk.Button:
    b = Gtk.Button()
    child = hbox(6)
    if icon:
        child.append(Gtk.Image.new_from_icon_name(icon))
    child.append(label(text))
    b.set_child(child)
    if css:
        b.add_css_class(css)
    return b


def set_button_text(widget: Gtk.Widget, text: str) -> None:
    if isinstance(widget, Gtk.Label):
        widget.set_text(text)
        return
    child = widget.get_first_child()
    while child is not None:
        set_button_text(child, text)
        child = child.get_next_sibling()


def icon_button(icon: str, tooltip: str) -> Gtk.Button:
    b = Gtk.Button()
    b.set_child(Gtk.Image.new_from_icon_name(icon))
    b.set_tooltip_text(tooltip)
    return b


def separator() -> Gtk.Separator:
    s = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
    s.add_css_class("section-rule")
    return s


def clear_box(box: Gtk.Box) -> None:
    child = box.get_first_child()
    while child:
        box.remove(child)
        child = box.get_first_child()


def field(label_text: str, widget: Gtk.Widget, hint: str | None = None) -> Gtk.Box:
    row = hbox(14)
    left = vbox(2)
    left.set_size_request(160, -1)
    left.append(label(label_text, "field-label"))
    if hint:
        left.append(label(hint, "tiny"))
    row.append(left)
    row.append(widget)
    if isinstance(widget, Gtk.Switch):
        widget.set_hexpand(False)
        widget.set_halign(Gtk.Align.START)
    else:
        widget.set_hexpand(True)
    return row


def scroll_page() -> tuple[Gtk.ScrolledWindow, Gtk.Box]:
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.set_vexpand(True)
    clamp = Adw.Clamp()
    clamp.set_maximum_size(980)
    clamp.set_tightening_threshold(760)
    box = vbox(18)
    box.set_margin_top(28)
    box.set_margin_bottom(34)
    box.set_margin_start(34)
    box.set_margin_end(34)
    box.add_css_class("page")
    clamp.set_child(box)
    scroll.set_child(clamp)
    return scroll, box


def page_header(title: str, subtitle: str) -> Gtk.Box:
    box = vbox(4)
    box.add_css_class("page-header")
    box.append(label(title, "page-title"))
    box.append(label(subtitle, "page-subtitle"))
    return box


def stat_card(label_text: str, value_text: str, small: bool = False, value_out: list[Gtk.Label] | None = None) -> Gtk.Box:
    b = vbox(3)
    b.add_css_class("stat-card")
    b.set_hexpand(True)
    b.append(label(label_text, "stat-label"))
    v = label(value_text, "stat-value" + (" small" if small else ""))
    v.set_ellipsize(Pango.EllipsizeMode.END)
    b.append(v)
    if value_out is not None:
        value_out.append(v)
    return b


class DpiBubble(Gtk.Box):
    """Floating DPI OSD styled after the original Windows DPI popup."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        self.add_css_class("dpi-bubble")
        self.set_halign(Gtk.Align.END)
        self.set_valign(Gtk.Align.END)
        self.set_margin_end(26)
        self.set_margin_bottom(82)
        self.set_size_request(300, -1)
        self.set_can_target(False)
        self.set_visible(False)
        self._hide_source = 0

        top = hbox(8)
        top.append(label("DPI 切换", "dpi-bubble-eyebrow"))
        self.level_label = label("", "dpi-bubble-eyebrow")
        self.level_label.set_hexpand(True)
        self.level_label.set_xalign(1.0)
        top.append(self.level_label)
        self.append(top)

        value_row = hbox(7)
        value_row.set_valign(Gtk.Align.END)
        self.value_label = label("?", "dpi-bubble-number")
        self.value_label.set_xalign(0.0)
        value_row.append(self.value_label)
        unit = label("DPI", "dpi-bubble-unit")
        unit.set_valign(Gtk.Align.END)
        unit.set_margin_bottom(9)
        value_row.append(unit)
        self.append(value_row)

        self.progress = Gtk.ProgressBar()
        self.progress.set_show_text(False)
        self.progress.set_fraction(0.0)
        self.append(self.progress)

        self.model_label = label("", "dpi-bubble-model")
        self.append(self.model_label)

    def show_dpi(self, dpi_text: str, fraction: float, model_text: str, level_text: str = "") -> None:
        self.value_label.set_text(dpi_text)
        self.progress.set_fraction(max(0.0, min(1.0, fraction)))
        self.model_label.set_text(model_text)
        self.level_label.set_text(level_text)
        self.set_visible(True)
        if self._hide_source:
            GLib.source_remove(self._hide_source)
        self._hide_source = GLib.timeout_add(3200, self._hide)

    def _hide(self) -> bool:
        self._hide_source = 0
        self.set_visible(False)
        return False


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------


class InphicWindow(Gtk.ApplicationWindow):
    PAGES = [
        ("overview", "设备概览", "input-mouse-symbolic"),
        ("performance", "性能设置", "power-profile-performance-symbolic"),
        ("buttons", "按键绑定", "input-keyboard-symbolic"),
        ("advanced", "高级设置", "emblem-system-symbolic"),
        ("macros", "宏编程", "input-keyboard-symbolic"),
        ("about", "关于", "help-about-symbolic"),
    ]

    def __init__(self, app: Adw.Application, manager: DeviceManager, demo: bool = False, screenshot: str | None = None, initial_page: str = "overview"):
        super().__init__(application=app)
        self.set_title("INPHIC 控制面板")
        try:
            self.set_icon_name("io.github.inphic.linux")
        except Exception:
            pass
        self.set_default_size(1240, 800)
        self.set_size_request(1020, 680)
        self.manager = manager
        self.demo = demo
        self.screenshot_path = screenshot
        self.initial_page = initial_page
        self._snapshot_tries = 0
        self.snap: dict[str, Any] = manager.snapshot()
        self.busy = False
        self.page_boxes: dict[str, Gtk.Box] = {}
        self.current_page = "overview"
        self.dpi_rows: list[tuple[Gtk.Switch, Gtk.DropDown, int]] = []
        self.dpi_row_hints: list[Gtk.Label] = []
        self.overview_dpi_label: Gtk.Label | None = None
        self.overview_usb_label: Gtk.Label | None = None
        self.overview_wl_label: Gtk.Label | None = None
        self.overview_mouse_picture: Gtk.Picture | None = None
        self.overview_rate_caption: Gtk.Label | None = None
        self.overview_light_source = "dpi"
        self.overview_dpi_level: int | None = None
        self.macro_store = MacroStore()
        self.autostart_manager = AutostartManager()
        self.macro_step_rows: list[tuple[Gtk.Entry, Gtk.Entry, Gtk.Entry, Gtk.Entry, Gtk.Widget]] = []
        self.button_pending: dict[int, int] = {}
        self.button_pending_mode: int | None = None
        self._button_auto_apply_source = 0
        self.button_selected = 0
        self.button_category = "mouse"
        self.button_hotspots: dict[int, Gtk.Button] = {}
        self.button_selected_label: Gtk.Label | None = None
        self.button_current_label: Gtk.Label | None = None
        self.button_editor_stack: Gtk.Stack | None = None
        self.usb_dd: Gtk.DropDown | None = None
        self.wl_dd: Gtk.DropDown | None = None
        self._dpi_last_rates: tuple[tuple[int, ...], tuple[int, ...]] | None = None
        self.action_buttons: list[Gtk.Button] = []
        self.toast_overlay = Adw.ToastOverlay()
        self.dpi_bubble = DpiBubble()
        self._dpi_last_signature: tuple[int, tuple[int, ...], int] | None = None
        self._dpi_last_seen: tuple[Any, ...] | None = None
        self._dpi_poll_inflight = False
        self._dpi_poll_errors = 0
        self._connect_retry_active = False
        self._closing = False
        self._dpi_button_event = threading.Event()

        self.add_css_class("inphic-window")
        self.connect("close-request", self._on_close)
        self._build_shell()
        self.toast_overlay.set_child(self.body)
        overlay = Gtk.Overlay()
        overlay.set_child(self.toast_overlay)
        overlay.add_overlay(self.dpi_bubble)
        self.set_child(overlay)
        self._apply_css()

        if demo:
            self._set_snapshot(manager.connect(demo=True))
            self._prime_dpi_bubble()
        else:
            self._set_snapshot(self.snap, disconnected=True)
            GLib.timeout_add(250, self._start_connect)

        self.nav.select_row(self.nav.get_row_at_index(0))
        if initial_page in self.page_boxes:
            self._select_page(initial_page)
        if screenshot and demo:
            GLib.timeout_add(1200, self._snapshot_and_quit)
        self._dpi_thread = threading.Thread(target=self._dpi_poll_worker, daemon=True)
        self._dpi_thread.start()
        self._button_thread = threading.Thread(target=self._button_watch_worker, daemon=True)
        self._button_thread.start()

    # -- shell ---------------------------------------------------------------

    def _build_shell(self) -> None:
        header = Adw.HeaderBar()
        title = Adw.WindowTitle(title="INPHIC 控制面板", subtitle="V2 系列 · 原生 Linux 配置")
        header.set_title_widget(title)
        self.status_badge = label("未连接", "connection-pill")
        header.pack_end(self.status_badge)
        self.refresh_btn = icon_button("view-refresh-symbolic", "重新检测设备")
        self.refresh_btn.connect("clicked", lambda *_: self._start_connect())
        header.pack_end(self.refresh_btn)
        self.test_notify_btn = icon_button("dialog-information-symbolic", "测试 DPI 系统通知")
        self.test_notify_btn.connect("clicked", lambda *_: self._test_dpi_notification())
        header.pack_end(self.test_notify_btn)
        self.set_titlebar(header)

        self.body = hbox(0)
        self.body.set_vexpand(True)
        self.body.append(self._build_sidebar())

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(180)
        self.stack.set_hexpand(True)
        self.stack.set_vexpand(True)
        for name, _title, _icon in self.PAGES:
            scroll, box = scroll_page()
            self.page_boxes[name] = box
            self.stack.add_named(scroll, name)

        main = vbox(0)
        main.set_hexpand(True)
        main.set_vexpand(True)
        main.append(self.stack)
        self.global_actionbar = hbox(10)
        self.global_actionbar.add_css_class("global-actionbar")
        self.action_hint = label("修改后点击右侧按钮写入设备", "muted")
        self.action_hint.set_hexpand(True)
        self.global_actionbar.append(self.action_hint)
        self.global_apply = button("应用当前设置", "primary", "object-select-symbolic")
        self.global_apply.connect("clicked", lambda *_: self._apply_current_page())
        self.global_actionbar.append(self.global_apply)
        self.global_actionbar.set_visible(False)
        main.append(self.global_actionbar)
        self.body.append(main)
        self._rebuild_all()

    def _build_sidebar(self) -> Gtk.Box:
        side = vbox(4)
        side.set_size_request(224, -1)
        side.set_vexpand(True)
        side.add_css_class("sidebar")

        brand = hbox(10)
        brand.add_css_class("brand-row")
        try:
            logo = Gtk.Picture.new_for_filename(str(ASSETS / "logo.png"))
            logo.set_content_fit(Gtk.ContentFit.CONTAIN)
            logo.set_can_shrink(True)
            logo.set_size_request(188, 66)
            logo.add_css_class("brand-logo")
            brand.append(logo)
        except Exception:
            mark = vbox(0)
            mark.append(label("INPHIC", "brand-mark"))
            mark.append(label("CONTROL PANEL FOR LINUX", "brand-sub"))
            brand.append(mark)
        side.append(brand)

        self.nav = Gtk.ListBox()
        self.nav.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.nav.set_show_separators(False)
        self.nav.add_css_class("nav-list")
        self.nav.connect("row-selected", self._on_nav_selected)
        for i, (name, title, icon) in enumerate(self.PAGES):
            row = Gtk.ListBoxRow()
            row.set_activatable(True)
            row.page_name = name
            content = hbox(10)
            content.add_css_class("nav-content")
            im = Gtk.Image.new_from_icon_name(icon)
            im.set_pixel_size(18)
            im.add_css_class("nav-icon")
            content.append(im)
            content.append(label(title, "nav-label"))
            row.set_child(content)
            row.add_css_class("nav-row")
            self.nav.append(row)
        side.append(self.nav)

        spacer = Gtk.Box()
        spacer.set_vexpand(True)
        side.append(spacer)

        footer = vbox(8)
        footer.add_css_class("sidebar-footer")
        self.sidebar_status = label("等待设备…", "tiny")
        footer.append(self.sidebar_status)
        if self.demo:
            footer.append(label("演示模式：不会写入硬件", "warning-text"))
        side.append(footer)
        return side

    def _on_nav_selected(self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if row is None:
            return
        for r in self.nav:
            r.remove_css_class("selected")
        row.add_css_class("selected")
        self.current_page = row.page_name
        self.stack.set_visible_child_name(row.page_name)
        self._update_actionbar()

    def _apply_css(self) -> None:
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS.encode("utf-8"))
        display = Gdk.Display.get_default()
        if display:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
        try:
            Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        except Exception:
            pass

    # -- state / pages -------------------------------------------------------

    def _set_snapshot(self, snap: dict[str, Any], disconnected: bool = False) -> None:
        self.snap = snap
        self._rebuild_all()
        if snap.get("connected"):
            mode = "演示模式" if snap.get("demo") else "已连接"
            self.status_badge.set_text(mode)
            self.status_badge.remove_css_class("connected")
            self.status_badge.remove_css_class("demo")
            self.status_badge.add_css_class("demo" if snap.get("demo") else "connected")
            self.sidebar_status.set_text(
                f"{snap.get('model_name') or snap.get('model_id') or '未知型号'}  ·  {snap.get('path','')}"
            )
        else:
            self.status_badge.set_text("未连接")
            self.status_badge.remove_css_class("connected")
            self.status_badge.remove_css_class("demo")
            self.sidebar_status.set_text(snap.get("error") or "等待设备…")
            self.dpi_bubble.set_visible(False)
            self._dpi_last_signature = None
        self._update_actionbar()

    def _rebuild_all(self) -> None:
        builders = {
            "overview": self._build_overview,
            "performance": self._build_performance,
            "buttons": self._build_buttons,
            "advanced": self._build_advanced,
            "macros": self._build_macros,
            "about": self._build_about,
        }
        for name, box in self.page_boxes.items():
            clear_box(box)
            builders[name](box)

    def _page_empty(self, box: Gtk.Box, title: str, text: str, error: str | None = None) -> None:
        card = vbox(12)
        card.add_css_class("empty-card")
        card.set_halign(Gtk.Align.CENTER)
        card.set_valign(Gtk.Align.CENTER)
        card.set_vexpand(True)
        icon = Gtk.Image.new_from_icon_name("input-mouse-symbolic")
        icon.set_pixel_size(52)
        icon.add_css_class("nav-icon")
        card.append(icon)
        card.append(label(title, "empty-title", xalign=0.5))
        t = label(text, "empty-text", xalign=0.5, wrap=True)
        t.set_max_width_chars(54)
        card.append(t)
        if error:
            warn = label(error, "warning-text", xalign=0.5, wrap=True)
            warn.set_max_width_chars(54)
            card.append(warn)
        row = hbox(10)
        row.set_halign(Gtk.Align.CENTER)
        retry = button("重新检测", "primary", "view-refresh-symbolic")
        retry.connect("clicked", lambda *_: self._start_connect())
        row.append(retry)
        demo = button("演示模式（仅预览）", "secondary")
        demo.connect("clicked", lambda *_: self._connect_demo())
        row.append(demo)
        card.append(row)
        box.append(card)

    @staticmethod
    def _set_rate_color_class(widget: Gtk.Widget | None, rate: int | None) -> None:
        if widget is None:
            return
        for known_rate in RATE_COLORS:
            widget.remove_css_class(f"rate-{known_rate}")
        if rate in RATE_COLORS:
            widget.add_css_class(f"rate-{rate}")

    @staticmethod
    def _set_dpi_color_class(widget: Gtk.Widget | None, dpi_level: int | None) -> None:
        if widget is None:
            return
        for known_level in DPI_LEVEL_COLORS:
            widget.remove_css_class(f"dpi-{known_level}")
        if dpi_level in DPI_LEVEL_COLORS:
            widget.add_css_class(f"dpi-{dpi_level}")

    @staticmethod
    def _dpi_level_from_state(state: P.DpiState | None) -> int | None:
        if state is None:
            return None
        if state.active_level is not None:
            return state.active_level + 1
        return state.profile_index + 1

    def _update_overview_light_visual(
        self,
        rate: int | None,
        dpi_level: int | None,
        source: str | None = None,
    ) -> None:
        source = source or self.overview_light_source
        self.overview_light_source = source
        self.overview_dpi_level = dpi_level
        self._set_rate_color_class(self.overview_wl_label, rate)
        self._set_dpi_color_class(self.overview_dpi_label, dpi_level)
        if self.overview_rate_caption is not None:
            for known_rate in RATE_COLORS:
                self.overview_rate_caption.remove_css_class(f"rate-{known_rate}")
            for known_level in DPI_LEVEL_COLORS:
                self.overview_rate_caption.remove_css_class(f"dpi-{known_level}")

        if source == "dpi" and dpi_level in DPI_LEVEL_COLORS:
            path = mouse_image_for_dpi_level(self.snap.get("model_id"), dpi_level)
            self._set_dpi_color_class(self.overview_rate_caption, dpi_level)
            caption = f"灯条 · DPI 档位 {dpi_level} {DPI_LEVEL_COLOR_NAMES[dpi_level]}"
        elif source == "polling" and rate in RATE_COLORS:
            path = mouse_image_for_rate(self.snap.get("model_id"), rate)
            self._set_rate_color_class(self.overview_rate_caption, rate)
            caption = f"灯条 · 无线 {rate} Hz {RATE_COLOR_NAMES[rate]}"
        else:
            path = mouse_image_for_rate(self.snap.get("model_id"), rate)
            caption = "灯条 · 当前状态未知"

        if self.overview_mouse_picture is not None:
            try:
                self.overview_mouse_picture.set_filename(str(path))
            except Exception:
                pass
        if self.overview_rate_caption is not None:
            self.overview_rate_caption.set_text(caption)

    def _update_overview_rate_visual(self, rate: int | None) -> None:
        self._update_overview_light_visual(rate, self.overview_dpi_level, "polling")

    def _build_overview(self, box: Gtk.Box) -> None:
        box.append(page_header("设备概览", "查看接收器、固件和当前性能状态"))
        if not self.snap.get("connected"):
            self._page_empty(
                box,
                "未检测到 INPHIC 接收器",
                "请插入 32C2:0027 的 2.4G 接收器并打开鼠标，然后点击重新检测。\n"
                "若系统已识别但无法打开，请安装 udev 权限规则（见 README）。",
                error=self.snap.get("error"),
            )
            return

        model = self.snap.get("model")
        wl_rates = self.snap.get("wl_rates") or []
        wl_rate = int(wl_rates[0]) if wl_rates else None
        state = self.snap.get("dpi_state")
        dpi_level = self._dpi_level_from_state(state)
        stage = hbox(24)
        stage.add_css_class("card")
        # image
        image_box = vbox(0)
        image_box.set_size_request(280, 390)
        image_box.set_halign(Gtk.Align.CENTER)
        image_box.set_valign(Gtk.Align.CENTER)
        image_box.add_css_class("mouse-stage")
        if self.overview_light_source == "dpi":
            pic_path = mouse_image_for_dpi_level(self.snap.get("model_id"), dpi_level)
        else:
            pic_path = mouse_image_for_rate(self.snap.get("model_id"), wl_rate)
        try:
            GdkPixbuf.Pixbuf.new_from_file(str(pic_path))
            pic = Gtk.Picture.new_for_filename(str(pic_path))
            pic.set_content_fit(Gtk.ContentFit.CONTAIN)
            pic.set_can_shrink(True)
            pic.set_size_request(210, 330)
            self.overview_mouse_picture = pic
        except Exception:
            try:
                generic = str(ASSETS / "generic-mouse.png")
                GdkPixbuf.Pixbuf.new_from_file(generic)
                pic = Gtk.Picture.new_for_filename(generic)
                pic.set_content_fit(Gtk.ContentFit.CONTAIN)
                pic.set_can_shrink(True)
                pic.set_size_request(210, 330)
                self.overview_mouse_picture = pic
            except Exception:
                pic = Gtk.Image.new_from_icon_name("input-mouse-symbolic")
                pic.set_pixel_size(150)
                self.overview_mouse_picture = None
        image_box.append(pic)
        self.overview_rate_caption = label("", "overview-rate-caption", xalign=0.5)
        image_box.append(self.overview_rate_caption)
        stage.append(image_box)

        info = vbox(10)
        info.set_hexpand(True)
        info.set_valign(Gtk.Align.CENTER)
        top = hbox(10)
        top.append(label(self.snap.get("model_name") or "未知型号", "big-model"))
        if self.snap.get("demo"):
            top.append(label("演示", "pill"))
        info.append(top)
        receiver = self.snap.get("receiver_model_id")
        receiver_txt = f"    ·    接收器 {receiver}" if receiver else ""
        info.append(label(f"Model ID  {self.snap.get('model_id','?')}    ·    {self.snap.get('path','')}{receiver_txt}", "model-id"))
        info.append(separator())
        stats = Gtk.Grid(column_spacing=10, row_spacing=10)
        stats.set_hexpand(True)
        dpi_now = "?"
        if state and self.snap.get("model"):
            d = P.value_to_dpi(self.snap["model"], state.current_value)
            dpi_now = f"{d}" if d else "?"
        usb = self.snap.get("usb_rates") or []
        wl = self.snap.get("wl_rates") or []
        dpi_ref: list[Gtk.Label] = []
        usb_ref: list[Gtk.Label] = []
        wl_ref: list[Gtk.Label] = []
        stats.attach(stat_card("当前 DPI", dpi_now, value_out=dpi_ref), 0, 0, 1, 1)
        self.overview_dpi_label = dpi_ref[0] if dpi_ref else None
        stats.attach(stat_card("USB 轮询", f"{usb[0] if usb else '?'} Hz", value_out=usb_ref), 1, 0, 1, 1)
        self.overview_usb_label = usb_ref[0] if usb_ref else None
        stats.attach(stat_card("无线轮询", f"{wl[0] if wl else '?'} Hz", value_out=wl_ref), 0, 1, 1, 1)
        self.overview_wl_label = wl_ref[0] if wl_ref else None
        self._update_overview_light_visual(wl_rate, dpi_level, self.overview_light_source)
        fw = f"0x{self.snap.get('firmware'):04X}" if self.snap.get("firmware") is not None else "?"
        stats.attach(stat_card("固件版本", fw, small=True), 1, 1, 1, 1)
        info.append(stats)
        actions = hbox(10)
        perf = button("调整性能", "primary", "power-profile-performance-symbolic")
        perf.connect("clicked", lambda *_: self._select_page("performance"))
        refresh = button("刷新", "secondary", "view-refresh-symbolic")
        refresh.connect("clicked", lambda *_: self._start_connect())
        actions.append(perf)
        actions.append(refresh)
        info.append(actions)
        stage.append(info)
        box.append(stage)

        # quick profile card
        quick = vbox(12)
        quick.add_css_class("card")
        head = hbox(8)
        head.append(label("快速状态", "card-title"))
        head.append(label("来自设备/安装包默认配置", "card-subtitle"))
        quick.append(head)
        quick.append(separator())
        prof = (model or {}).get("default_profile", {})
        dpis = prof.get("dpis", [])
        dpi_line = " · ".join(str(x.get("DPI")) for x in dpis if x.get("Open", True))
        quick.append(field("DPI 档位", label(dpi_line or "未读取到型号配置", "muted")))
        quick.append(field("写入状态", label("DPI 和轮询率均可写入", "muted")))
        box.append(quick)

    # -- performance ---------------------------------------------------------

    def _supported_dpis(self) -> list[int]:
        model = self.snap.get("model") or {}
        table = model.get("dpi_table") or []
        return sorted({int(x.get("dpi", 0)) for x in table if x.get("dpi")} or [800, 1200, 1600, 2400, 3200, 4800, 6400])

    def _enabled_flags(self) -> list[bool]:
        state = self.snap.get("dpi_state")
        if not state:
            return [True] * min(6, len(self._supported_dpis()))
        flags = [v != 0xFF for v in state.values]
        # If the hardware reports 0xff for unused levels, show those off.
        if any(flags):
            return flags
        return [i < max(1, state.profile_index + 1) for i in range(8)]

    def _current_dpi_values(self) -> list[int | None]:
        model = self.snap.get("model")
        state = self.snap.get("dpi_state")
        if not (model and state):
            return [None] * 8
        vals = list(state.values)
        return [P.value_to_dpi(model, int(v)) if v != 0xFF else None for v in vals]

    def _build_performance(self, box: Gtk.Box) -> None:
        box.append(page_header("性能设置", "DPI 档位、轮询率和 DPI 切换气泡"))
        if not self.snap.get("connected"):
            self._page_empty(box, "设备未连接", "连接接收器后才能写入性能设置。")
            return
        model = self.snap.get("model")
        dpis = self._supported_dpis()
        current = self._current_dpi_values()
        enabled = self._enabled_flags()
        state = self.snap.get("dpi_state")

        card = vbox(14)
        card.add_css_class("card")
        head = hbox(8)
        head.append(label("DPI 档位", "card-title"))
        head.append(label("启用需要保留的档位，选择 DPI 后点击底部应用", "card-subtitle"))
        card.append(head)
        card.append(separator())
        card.append(label(
            "DPI 写入已通过 A9 真机验证。鼠标上的 DPI 键切换档位时，右下角会弹出当前 DPI。",
            "muted", wrap=True,
        ))
        grid = Gtk.Grid(column_spacing=16, row_spacing=10)
        grid.set_hexpand(True)
        self.dpi_rows = []
        self.dpi_row_hints: list[Gtk.Label] = []
        for i in range(min(8, max(1, len(dpis)))):
            switch = Gtk.Switch()
            switch.set_active(bool(enabled[i]) if i < len(enabled) else False)
            switch.set_valign(Gtk.Align.CENTER)
            name = label(f"档位 {i + 1}", "field-label")
            dd = Gtk.DropDown.new_from_strings([f"{d} DPI" for d in dpis])
            dd.add_css_class("dropdown")
            if current[i] in dpis:
                dd.set_selected(dpis.index(current[i]))
            elif i < len(dpis):
                dd.set_selected(i if i < len(dpis) else 0)
            dd.set_hexpand(True)
            grid.attach(switch, 0, i, 1, 1)
            grid.attach(name, 1, i, 1, 1)
            grid.attach(dd, 2, i, 1, 1)
            hint = label("当前" if state is not None and i == state.active_level else "", "tiny")
            grid.attach(hint, 3, i, 1, 1)
            self.dpi_row_hints.append(hint)
            def _changed(sw, dd=dd, hint=hint):
                dd.set_sensitive(sw.get_active())
                if not sw.get_active():
                    hint.set_text("关闭")
                elif hint.get_text() == "关闭":
                    hint.set_text("")
            switch.connect("notify::active", _changed)
            _changed(switch)
            self.dpi_rows.append((switch, dd, i))
        card.append(grid)
        test_dpi = button("测试 DPI 气泡 + 系统通知", "secondary", "dialog-information-symbolic")
        test_dpi.connect("clicked", lambda *_: self._show_dpi_bubble(self.snap["dpi_state"]) if self.snap.get("dpi_state") else None)
        card.append(test_dpi)
        switch_row = hbox(8)
        self.dpi_current_dd = Gtk.DropDown.new_from_strings([f"{d} DPI" for d in dpis])
        if state is not None and state.active_level is not None and state.active_level < len(dpis):
            self.dpi_current_dd.set_selected(state.active_level)
        switch_btn = button("切换当前 DPI", "primary", "go-next-symbolic")
        switch_btn.connect("clicked", lambda *_: self._switch_dpi())
        switch_row.append(self.dpi_current_dd)
        switch_row.append(switch_btn)
        card.append(field("当前档位", switch_row, "会写入 DPILevels，并触发气泡"))
        box.append(card)

        # report rate
        rate_card = vbox(12)
        rate_card.add_css_class("card")
        rate_card.append(label("轮询率", "card-title"))
        rate_card.append(label("USB 和无线可分别设置；所有 profile 使用同一组值", "card-subtitle"))
        rate_card.append(separator())
        self.usb_dd = Gtk.DropDown.new_from_strings(["125 Hz", "250 Hz", "500 Hz", "1000 Hz"])
        self.wl_dd = Gtk.DropDown.new_from_strings(["125 Hz", "250 Hz", "500 Hz", "1000 Hz"])
        usb_cur = (self.snap.get("usb_rates") or [1000])[0]
        wl_cur = (self.snap.get("wl_rates") or [1000])[0]
        opts = [125, 250, 500, 1000]
        if usb_cur in opts: self.usb_dd.set_selected(opts.index(usb_cur))
        if wl_cur in opts: self.wl_dd.set_selected(opts.index(wl_cur))
        rate_card.append(field("USB 轮询率", self.usb_dd))
        rate_card.append(field("无线轮询率", self.wl_dd))
        box.append(rate_card)

        self.action_buttons = [self.global_apply, self.refresh_btn]

    def _collect_dpi_values(self) -> list[int]:
        model = self.snap.get("model")
        dpis = self._supported_dpis()
        values: list[int] = []
        for switch, dd, _idx in self.dpi_rows:
            if not switch.get_active():
                continue
            selected = dd.get_selected()
            if selected < 0 or selected >= len(dpis):
                continue
            values.append(P.dpi_to_value(model, dpis[selected]))
        if not values:
            raise ValueError("至少启用一个 DPI 档位")
        return values

    def _apply_performance(self) -> None:
        if self.busy:
            return
        if self.usb_dd is None or self.wl_dd is None:
            return
        try:
            values = self._collect_dpi_values()
        except Exception as e:
            self._toast(f"无法应用 DPI：{e}", 4)
            return
        usb = [125, 250, 500, 1000][self.usb_dd.get_selected()]
        wl = [125, 250, 500, 1000][self.wl_dd.get_selected()]

        def work():
            self.manager.apply_dpi(values)
            return self.manager.apply_rates([usb] * 4, [wl] * 4)

        self._run_action("正在写入 DPI 和轮询率…", work, "DPI 与轮询率已应用")

    def _switch_dpi(self) -> None:
        if self.busy or not hasattr(self, "dpi_current_dd"):
            return
        selected = self.dpi_current_dd.get_selected()
        if selected < 0:
            return
        self._run_action("正在切换 DPI…", lambda: self.manager.switch_active_level(selected), "DPI 已切换")

    # -- DPI OSD -------------------------------------------------------------

    @staticmethod
    def _dpi_signature(state: P.DpiState) -> tuple[Any, ...]:
        return (state.current_value, tuple(state.values), state.profile_index, tuple(state.levels), state.mode)

    def _prime_dpi_bubble(self) -> None:
        state = self.snap.get("dpi_state")
        self._dpi_last_signature = self._dpi_signature(state) if state else None
        self._dpi_last_seen = self._dpi_last_signature
        self._dpi_last_rates = (tuple(self.snap.get("usb_rates") or []), tuple(self.snap.get("wl_rates") or []))

    def _dpi_text(self, state: P.DpiState) -> tuple[str, int, str]:
        model = self.snap.get("model") or {}
        d = P.value_to_dpi(model, state.current_value)
        dpi_text = str(d) if d is not None else f"0x{state.current_value:02X}"
        table = model.get("dpi_table") or []
        max_value = max((int(x.get("value", 0)) for x in table), default=128) or 128
        return dpi_text, max_value, (P.model_name(model) if model else "INPHIC")

    def _send_system_notification(self, body: str) -> None:
        try:
            notification = Gio.Notification.new("DPI 切换")
            notification.set_body(body)
            notification.set_icon(Gio.ThemedIcon.new("input-mouse-symbolic"))
            app = self.get_application()
            if app is not None:
                app.send_notification("inphic-dpi", notification)
        except Exception as e:
            print(f"dpi notification failed: {e}", file=sys.stderr, flush=True)

    @staticmethod
    def _dpi_level(state: P.DpiState) -> int:
        if state.active_level is not None:
            return state.active_level + 1
        return state.profile_index + 1

    def _notify_dpi(self, state: P.DpiState) -> None:
        dpi_text, _max_value, model_text = self._dpi_text(state)
        self._send_system_notification(f"{dpi_text} DPI · 档位 {self._dpi_level(state)} · {model_text}")

    def _test_dpi_notification(self) -> None:
        state = self.snap.get("dpi_state")
        if state is not None:
            self._show_dpi_bubble(state)
        else:
            self._send_system_notification("800 DPI · 档位 1 · A9（测试）")
        self._toast("已触发 DPI 系统通知", 2)

    def _show_dpi_bubble(self, state: P.DpiState) -> None:
        dpi_text, max_value, model_text = self._dpi_text(state)
        level = self._dpi_level(state)
        level_text = f"档位 {level}" if 1 <= level <= 8 else ""
        self.dpi_bubble.show_dpi(dpi_text, state.current_value / max_value, model_text, level_text)
        self._notify_dpi(state)

    def _maybe_show_dpi_bubble(self, state: P.DpiState | None, show_initial: bool = False) -> None:
        if state is None:
            return
        signature = self._dpi_signature(state)
        if self._dpi_last_signature is None:
            self._dpi_last_signature = signature
            if show_initial:
                self._show_dpi_bubble(state)
            return
        if signature != self._dpi_last_signature:
            self._dpi_last_signature = signature
            self._dpi_last_seen = signature
            print(f"DPI changed: {state}", file=sys.stderr, flush=True)
            if not self.screenshot_path:
                self._show_dpi_bubble(state)

    @staticmethod
    def _companion_mouse_paths() -> list[str]:
        """Find the normal mouse HID interface for passive button events."""
        paths: list[str] = []
        for sysfs in glob.glob("/sys/class/hidraw/hidraw*"):
            try:
                uevent = Path(sysfs, "device", "uevent").read_text(errors="replace")
            except OSError:
                continue
            vals = {}
            for line in uevent.splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    vals[k] = v
            hid_id = vals.get("HID_ID", "")
            if not hid_id.upper().endswith("32C2:00000027"):
                continue
            desc_path = Path(sysfs, "device", "report_descriptor")
            try:
                desc = desc_path.read_bytes()
            except OSError:
                desc = b""
            if b"\x06\x0f\xff\x09\x01\xa1\x01\x85\x0e" in desc:
                continue
            paths.append(f"/dev/{Path(sysfs).name}")
        return paths

    def _button_watch_worker(self) -> None:
        """Passively watch the normal mouse interface; a DPI/side button
        report wakes the fast DPI query immediately.  This avoids flooding the
        vendor command channel at 50 Hz (which can stall the receiver).
        """
        fds: dict[int, str] = {}
        for path in self._companion_mouse_paths():
            try:
                fds[os.open(path, os.O_RDONLY | os.O_NONBLOCK)] = path
            except OSError:
                pass
        if not fds:
            return
        previous: dict[int, tuple[int, ...]] = {}
        while not self._closing:
            try:
                ready, _, _ = select.select(list(fds), [], [], 1.0)
            except (OSError, ValueError):
                break
            for fd in ready:
                try:
                    data = os.read(fd, 64)
                except BlockingIOError:
                    continue
                except OSError:
                    continue
                if not data:
                    continue
                # hidraw1 is the keyboard/consumer interface: any changed
                # report matters.  hidraw2 is the mouse: ignore pure motion,
                # but side-button bits or a consumer byte are DPI candidates.
                is_keyboard = fds[fd].endswith("hidraw1")
                key = tuple(data) if is_keyboard else (data[0], data[-1])
                old = previous.get(fd)
                previous[fd] = key
                if old is None or key == old:
                    continue
                if is_keyboard:
                    if any(data):
                        self._dpi_button_event.set()
                elif (key[0] & 0xF8) or key[1]:
                    self._dpi_button_event.set()
        for fd in fds:
            try:
                os.close(fd)
            except OSError:
                pass

    def _dpi_poll_worker(self) -> None:
        """Event-driven fast path with a light fallback poll.

        A continuous 50 Hz read/write poll can stall this receiver.  Physical
        DPI/side-button events wake this worker immediately; a 100 ms fallback
        still catches software-side changes.
        """
        while not self._closing:
            if (self.screenshot_path or self.snap.get("demo")
                    or not self.snap.get("connected") or self.manager.transport is None):
                self._dpi_button_event.clear()
                time.sleep(0.20)
                continue
            if self.busy:
                time.sleep(0.01)
                continue
            self._dpi_button_event.wait(0.10)
            self._dpi_button_event.clear()
            try:
                state = self.manager.read_dpi_fast()
            except Exception as e:
                GLib.idle_add(self._dpi_poll_failed, str(e))
            else:
                GLib.idle_add(self._dpi_poll_done, state)

    def _dpi_poll_done(self, state: P.DpiState) -> bool:
        self._dpi_poll_inflight = False
        self._dpi_poll_errors = 0
        self._connect_retry_active = False
        self.snap["dpi_state"] = state
        dpi_level = self._dpi_level_from_state(state)
        self.overview_dpi_level = dpi_level
        mode_changed = state.mode != self.snap.get("mode")
        self.snap["mode"] = state.mode
        rates = (tuple(self.manager.usb_rates), tuple(self.manager.wl_rates))
        rate_changed = rates != self._dpi_last_rates
        self._dpi_last_rates = rates
        self.snap["usb_rates"] = list(self.manager.usb_rates)
        self.snap["wl_rates"] = list(self.manager.wl_rates)
        signature = self._dpi_signature(state)
        dpi_changed = signature != self._dpi_last_seen
        if not dpi_changed and not rate_changed:
            return False
        self._dpi_last_seen = signature
        if self.overview_dpi_label is not None:
            model = self.snap.get("model")
            dpi = P.value_to_dpi(model, state.current_value) if model else None
            self.overview_dpi_label.set_text(str(dpi) if dpi is not None else "?")
        if hasattr(self, "dpi_current_dd") and state.active_level is not None:
            try:
                if 0 <= state.active_level < self.dpi_current_dd.get_model().get_n_items():
                    self.dpi_current_dd.set_selected(state.active_level)
            except Exception:
                pass
        for idx, hint in enumerate(getattr(self, "dpi_row_hints", [])):
            if idx < len(self.dpi_rows) and not self.dpi_rows[idx][0].get_active():
                hint.set_text("关闭")
            else:
                hint.set_text("当前" if state.active_level == idx else "")
        if rate_changed:
            opts = [125, 250, 500, 1000]
            if self.snap.get("usb_rates") and self.snap["usb_rates"][0] in opts and self.usb_dd is not None:
                self.usb_dd.set_selected(opts.index(self.snap["usb_rates"][0]))
            if self.snap.get("wl_rates") and self.snap["wl_rates"][0] in opts and self.wl_dd is not None:
                self.wl_dd.set_selected(opts.index(self.snap["wl_rates"][0]))
            if self.overview_usb_label is not None:
                self.overview_usb_label.set_text(f"{self.snap.get('usb_rates', ['?'])[0]} Hz")
            if self.overview_wl_label is not None:
                self.overview_wl_label.set_text(f"{self.snap.get('wl_rates', ['?'])[0]} Hz")
            self._toast(f"轮询率：USB {self.snap.get('usb_rates', ['?'])[0]} Hz / 无线 {self.snap.get('wl_rates', ['?'])[0]} Hz", 2)
        if dpi_changed:
            self.overview_light_source = "dpi"
            wl = self.snap.get("wl_rates") or []
            self._update_overview_light_visual(int(wl[0]) if wl else None, dpi_level, "dpi")
            self._maybe_show_dpi_bubble(state)
        elif rate_changed:
            self.overview_light_source = "polling"
            wl = self.snap.get("wl_rates") or []
            self._update_overview_light_visual(int(wl[0]) if wl else None, dpi_level, "polling")
        if mode_changed:
            if self._button_auto_apply_source:
                GLib.source_remove(self._button_auto_apply_source)
                self._button_auto_apply_source = 0
            self.button_pending = {}
            self.button_pending_mode = None
            if self.current_page == "buttons" and not self.busy and not self.screenshot_path:
                self._reload_button_bindings_async(state.mode)
        return False

    def _dpi_poll_failed(self, message: str) -> bool:
        self._dpi_poll_inflight = False
        self._dpi_poll_errors += 1
        # RF sleep is normal: the receiver node still exists, only the mouse
        # stops answering vendor requests.  Only mark disconnected when the
        # hidraw node itself disappears (receiver unplugged).
        path = getattr(self.manager.info, "path", "") if self.manager.info else ""
        if path and not os.path.exists(path):
            self.manager.close()
            self._set_snapshot({"connected": False, "error": "接收器已拔出，请重新插入后点击刷新"}, disconnected=True)
            self._toast("接收器已断开", 3)
        return False

    # -- button bindings -----------------------------------------------------

    def _reload_button_bindings_async(self, mode: int) -> None:
        def worker() -> None:
            try:
                values = self.manager.read_button_bindings(mode)
            except Exception as e:
                GLib.idle_add(self._button_bindings_load_failed, str(e))
            else:
                GLib.idle_add(self._button_bindings_loaded, mode, values)

        threading.Thread(target=worker, daemon=True).start()

    def _button_bindings_loaded(self, mode: int, values: list[int]) -> bool:
        if self._button_auto_apply_source:
            GLib.source_remove(self._button_auto_apply_source)
            self._button_auto_apply_source = 0
        self.snap["mode"] = mode
        self.snap["button_bindings"] = list(values)
        self._rebuild_all()
        self._update_actionbar()
        self._toast(f"已切换到配置层 {mode + 1}", 2)
        return False

    def _button_bindings_load_failed(self, message: str) -> bool:
        print(f"button map reload failed: {message}", file=sys.stderr, flush=True)
        return False

    def _binding_value(self, index: int) -> int:
        if index in self.button_pending:
            return self.button_pending[index]
        values = self.snap.get("button_bindings") or BM.default_values()
        return int(values[index]) if 0 <= index < len(values) else BM.DISABLED_VALUE

    def _button_values(self) -> list[int]:
        values = self.snap.get("button_bindings") or BM.default_values()
        out = [int(v) for v in values[:BM.KEY_ENTRY_COUNT]]
        out += [BM.DISABLED_VALUE] * (BM.KEY_ENTRY_COUNT - len(out))
        for index, value in self.button_pending.items():
            if 0 <= index < len(out):
                out[index] = int(value)
        return out

    def _selected_hotspot(self) -> BM.ButtonHotspot:
        return next((spot for spot in BM.KEYMAP if spot.location_code == self.button_selected), BM.KEYMAP[0])

    def _update_binding_selection_labels(self) -> None:
        spot = self._selected_hotspot()
        value = self._binding_value(spot.location_code)
        if self.button_selected_label is not None:
            self.button_selected_label.set_text(f"{spot.label_zh}  ·  {spot.label_en}")
        if self.button_current_label is not None:
            self.button_current_label.set_text(f"当前绑定：{BM.value_label(value)}  ·  0x{value:04X}")
        for code, hotspot_button in self.button_hotspots.items():
            if code == self.button_selected:
                hotspot_button.add_css_class("active")
            else:
                hotspot_button.remove_css_class("active")
        for value_code, option_button in getattr(self, "binding_option_buttons", {}).items():
            if value_code == value:
                option_button.add_css_class("selected")
            else:
                option_button.remove_css_class("selected")

    def _select_button_hotspot(self, index: int) -> None:
        self.button_selected = index
        option = BM.option_for_value(self._binding_value(index))
        if option is not None:
            self._select_button_category(option.category)
        elif self._binding_value(index) & 0x8000:
            self._select_button_category("macro")
        self._update_binding_selection_labels()

    def _select_button_category(self, category: str) -> None:
        self.button_category = category
        if self.button_editor_stack is not None:
            self.button_editor_stack.set_visible_child_name(category)
        for name, category_button in getattr(self, "button_category_buttons", {}).items():
            if name == category:
                category_button.add_css_class("selected")
            else:
                category_button.remove_css_class("selected")

    def _choose_binding_value(self, value: int) -> None:
        if int(value) == self._binding_value(self.button_selected):
            self._toast("该功能已经是当前绑定", 2)
            return
        if not self.button_pending:
            self.button_pending_mode = int(self.snap.get("mode", 0))
        self.button_pending[self.button_selected] = int(value)
        spot = self._selected_hotspot()
        hotspot_button = self.button_hotspots.get(spot.location_code)
        if hotspot_button is not None:
            child = hotspot_button.get_child()
            if isinstance(child, Gtk.Label):
                child.set_text(f"● {BM.value_label(value)}")
            hotspot_button.set_tooltip_text(f"{spot.label_zh} → {BM.value_label(value)}")
        self._update_binding_selection_labels()
        if self._button_auto_apply_source:
            GLib.source_remove(self._button_auto_apply_source)
        if not self.screenshot_path:
            self._button_auto_apply_source = GLib.timeout_add(650, self._auto_apply_button_binding)
        self._toast(f"{spot.label_zh} → {BM.value_label(value)}，准备自动写入", 2)

    def _auto_apply_button_binding(self) -> bool:
        self._button_auto_apply_source = 0
        if self.button_pending:
            self._apply_buttons(auto=True)
        return False

    def _binding_options_page(self, category: str) -> Gtk.Widget:
        choices = {
            "mouse": BM.MOUSE_OPTIONS,
            "shortcut": BM.SHORTCUT_OPTIONS,
            "media": BM.MEDIA_OPTIONS,
        }[category]
        grid = Gtk.Grid(column_spacing=8, row_spacing=8)
        grid.set_hexpand(True)
        current = self._binding_value(self.button_selected)
        self.binding_option_buttons = getattr(self, "binding_option_buttons", {})
        for index, option in enumerate(choices):
            option_button = Gtk.Button(label=option.zh)
            option_button.add_css_class("binding-option")
            option_button.set_hexpand(True)
            option_button.set_tooltip_text(f"{option.show} · {option.hex_value}")
            if option.value == current:
                option_button.add_css_class("selected")
            option_button.connect("clicked", lambda *_args, v=option.value: self._choose_binding_value(v))
            self.binding_option_buttons[option.value] = option_button
            grid.attach(option_button, index % 2, index // 2, 1, 1)
        return grid

    def _keyboard_binding_page(self) -> Gtk.Widget:
        page = vbox(12)
        current = self._binding_value(self.button_selected)
        current_option = BM.option_for_value(current)
        initial_text = current_option.show if current_option and current_option.category == "keyboard" else ""

        page.append(label("键盘输入", "card-title"))
        page.append(label(
            "点击下面的输入框，然后直接按下想绑定的键或组合键，例如 Ctrl+C、Shift+A、F5。"
            "修饰键也可以直接一起按。",
            "muted", wrap=True,
        ))
        capture = Gtk.Button()
        capture.add_css_class("key-capture")
        capture_label = label(initial_text or "点击后按下键盘按键", "key-capture-text", xalign=0.5)
        capture.set_child(capture_label)
        capture.set_tooltip_text("聚焦后直接按键盘按键；支持 Ctrl / Shift / Alt / Win 组合")
        page.append(capture)
        hint = label(
            "正在等待键盘输入…" if initial_text else "点击输入框开始捕获。",
            "tiny", wrap=True,
        )
        page.append(hint)

        modifier_names = {
            "Control_L": "Ctrl", "Control_R": "Ctrl",
            "Shift_L": "Shift", "Shift_R": "Shift",
            "Alt_L": "Alt", "Alt_R": "Alt",
            "Super_L": "Win", "Super_R": "Win",
            "Meta_L": "Win", "Meta_R": "Win",
            "ISO_Level3_Shift": "AltGr", "ISO_Level5_Shift": "AltGr",
        }

        def key_pressed(_controller: Gtk.EventControllerKey, keyval: int, _keycode: int, state: Gdk.ModifierType) -> bool:
            name = Gdk.keyval_name(keyval) or ""
            lower_name = Gdk.keyval_name(Gdk.keyval_to_lower(keyval)) or name
            if name in _GDK_MODIFIER_KEYS:
                pressed = set(gdk_modifiers_to_names(state))
                if name.startswith("Control"):
                    pressed.add("ctrl")
                elif name.startswith("Shift"):
                    pressed.add("shift")
                elif name.startswith("Alt"):
                    pressed.add("alt")
                elif name.startswith(("Super", "Meta")):
                    pressed.add("win")
                labels = [label for key, label in (
                    ("ctrl", "Ctrl"), ("shift", "Shift"), ("alt", "Alt"), ("win", "Win"),
                ) if key in pressed]
                capture_label.set_text(" + ".join(labels + ["请按键…"]) if labels else "请按键盘按键…")
                hint.set_text("继续按下主键即可完成组合。")
                return True

            hid_code = gdk_keyval_to_hid_usage(keyval)
            if hid_code is None:
                hint.set_text(f"暂不支持该按键：{modifier_names.get(name, name or '未知')}")
                return True
            pressed_mods = gdk_modifiers_to_names(state)
            if lower_name in _GDK_SHIFTED_KEYS and "shift" not in pressed_mods:
                pressed_mods.append("shift")
            try:
                option = BM.make_keyboard_option(hid_code, pressed_mods)
            except ValueError as e:
                hint.set_text(str(e))
                return True
            capture_label.set_text(option.show)
            hint.set_text(f"已捕获 {option.show}，正在自动写入侧键。")
            self._choose_binding_value(option.value)
            # Do not let the capture button keep swallowing the newly bound
            # keyboard report when the user immediately tests the side key.
            self.set_focus(None)
            return True

        controller = Gtk.EventControllerKey.new()
        controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        controller.connect("key-pressed", key_pressed)
        capture.add_controller(controller)
        capture.connect("clicked", lambda *_: capture.grab_focus())
        self.keyboard_capture = capture
        self.keyboard_capture_label = capture_label
        self.keyboard_capture_hint = hint
        self.keyboard_capture_controller = controller
        return page

    def _macro_binding_page(self) -> Gtk.Widget:
        page = vbox(10)
        note = label(
            "原版会把宏内容写入同一块 Flash，并记录宏偏移。当前版本只开放鼠标、键盘组合、快捷功能和多媒体映射；"
            "宏硬件写入仍保留在安全验证队列中。",
            "binding-note", wrap=True,
        )
        page.append(note)
        macro_btn = button("打开本地宏编辑器", "secondary", "input-keyboard-symbolic")
        macro_btn.connect("clicked", lambda *_: self._select_page("macros"))
        page.append(macro_btn)
        return page

    def _build_buttons(self, box: Gtk.Box) -> None:
        box.append(page_header("按键绑定", "原版 A9 鼠标热点与按键功能映射"))
        if not self.snap.get("connected"):
            self._page_empty(box, "设备未连接", "连接鼠标后才能读取和写入按键配置。")
            return

        info = vbox(8)
        info.add_css_class("card")
        info.add_css_class("soft")
        info.append(label("原版按键面板", "card-title"))
        info.append(label(
            "点击鼠标图上的按键标签，从右侧选择功能。写入只修改当前配置层的按键表；"
            "操作前会备份完整 4 KB 按键 Flash，写入后校验，失败会自动恢复。",
            "muted", wrap=True,
        ))
        box.append(info)

        layout = hbox(18)
        layout.set_hexpand(True)

        preview = vbox(10)
        preview.add_css_class("buttons-stage")
        preview.set_hexpand(False)
        preview_head = hbox(8)
        preview_head.append(label("鼠标按键", "card-title"))
        preview_head.append(label(f"配置层 {int(self.snap.get('mode', 0)) + 1}", "pill"))
        preview.append(preview_head)

        model_id = self.snap.get("model_id") or "generic"
        key_image = ASSETS / "keys" / f"{model_id}.png"
        if not key_image.exists():
            key_image = ASSETS / "keys" / "0x00710107.png"
        if not key_image.exists():
            key_image = ASSETS / "mice" / f"{model_id}.png"
        if not key_image.exists():
            key_image = ASSETS / "generic-mouse.png"
        fixed = Gtk.Fixed()
        fixed.set_size_request(506, 390)
        fixed.set_halign(Gtk.Align.CENTER)
        try:
            picture = Gtk.Picture.new_for_filename(str(key_image))
            picture.set_content_fit(Gtk.ContentFit.CONTAIN)
            picture.set_can_shrink(False)
            picture.set_size_request(506, 390)
            fixed.put(picture, 0, 0)
        except Exception:
            fallback = Gtk.Image.new_from_icon_name("input-mouse-symbolic")
            fallback.set_pixel_size(150)
            fixed.put(fallback, 180, 100)

        self.button_hotspots = {}
        for spot in BM.KEYMAP:
            value = self._binding_value(spot.location_code)
            hotspot_button = Gtk.Button()
            hotspot_button.set_child(label(f"● {BM.value_label(value)}", "key-hotspot-label"))
            hotspot_button.add_css_class("key-hotspot")
            if spot.location_code == self.button_selected:
                hotspot_button.add_css_class("active")
            hotspot_button.set_size_request(spot.width, spot.height)
            hotspot_button.set_tooltip_text(f"{spot.label_zh} · {spot.label_en} → {BM.value_label(value)}")
            hotspot_button.connect("clicked", lambda *_args, idx=spot.location_code: self._select_button_hotspot(idx))
            x = round(spot.left * 506 / 100)
            y = round(spot.top * 390 / 100)
            fixed.put(hotspot_button, x, y)
            self.button_hotspots[spot.location_code] = hotspot_button
        preview.append(fixed)
        preview.append(label("鼠标图、热点和功能名称来自原版 `mouse_keys.png` 与按键配置。", "tiny", wrap=True))
        layout.append(preview)

        editor = vbox(10)
        editor.add_css_class("binding-editor")
        editor.set_hexpand(True)
        editor.set_size_request(390, -1)
        self.button_selected_label = label("", "card-title")
        editor.append(self.button_selected_label)
        self.button_current_label = label("", "binding-selected")
        editor.append(self.button_current_label)
        editor.append(label("选择功能后约 0.6 秒自动写入；也可点击底部“应用按键绑定”立即写入。", "binding-meta", wrap=True))
        editor.append(separator())

        category_row = Gtk.FlowBox()
        category_row.set_selection_mode(Gtk.SelectionMode.NONE)
        category_row.set_column_spacing(6)
        category_row.set_row_spacing(6)
        category_row.set_max_children_per_line(5)
        category_row.set_min_children_per_line(5)
        self.button_category_buttons: dict[str, Gtk.Button] = {}
        for category in ("mouse", "shortcut", "keyboard", "media", "macro"):
            category_button = Gtk.Button(label=BM.CATEGORY_LABELS[category])
            category_button.add_css_class("category-toggle")
            if category == self.button_category:
                category_button.add_css_class("selected")
            category_button.connect("clicked", lambda *_args, c=category: self._select_button_category(c))
            self.button_category_buttons[category] = category_button
            category_row.append(category_button)
        editor.append(category_row)

        self.binding_option_buttons = {}
        self.button_editor_stack = Gtk.Stack()
        self.button_editor_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.button_editor_stack.set_transition_duration(120)
        for category in ("mouse", "shortcut", "media"):
            self.button_editor_stack.add_named(self._binding_options_page(category), category)
        self.button_editor_stack.add_named(self._keyboard_binding_page(), "keyboard")
        self.button_editor_stack.add_named(self._macro_binding_page(), "macro")
        self.button_editor_stack.set_visible_child_name(self.button_category)
        editor.append(self.button_editor_stack)
        editor.append(separator())
        backup = self.snap.get("button_backup")
        if backup:
            editor.append(label(f"最近备份：{backup}", "tiny", wrap=True))
        else:
            editor.append(label("首次写入前会自动创建 4 KB Flash 备份。", "tiny"))
        layout.append(editor)

        box.append(layout)
        self.action_buttons = [self.global_apply, self.refresh_btn]
        self._update_binding_selection_labels()

    def _apply_buttons(self, auto: bool = False) -> None:
        if self._button_auto_apply_source:
            GLib.source_remove(self._button_auto_apply_source)
            self._button_auto_apply_source = 0
        if self.busy:
            if auto:
                self._button_auto_apply_source = GLib.timeout_add(300, self._auto_apply_button_binding)
            return
        try:
            values = BM.validate_values(self._button_values())
        except Exception as e:
            self._toast(f"无法应用按键绑定：{e}", 4)
            return
        if not self.button_pending:
            if not auto:
                self._toast("按键绑定没有改动", 2)
            return
        mode = int(self.snap.get("mode", 0))
        if self.button_pending_mode is not None and self.button_pending_mode != mode:
            self.button_pending = {}
            self.button_pending_mode = None
            self._toast("配置层已切换，未应用的按键修改已取消", 4)
            return
        self._run_action(
            "正在备份并写入按键配置…",
            lambda: self.manager.apply_button_bindings(values, mode),
            "按键绑定已应用",
        )

    # -- advanced ------------------------------------------------------------

    def _build_advanced(self, box: Gtk.Box) -> None:
        box.append(page_header("高级设置", "开机自启动、休眠、低延迟和无线优化"))
        behavior = vbox(12)
        behavior.add_css_class("card")
        behavior.add_css_class("soft")
        behavior.append(label("应用行为", "card-title"))
        behavior.append(label("控制面板自身的启动方式，不写入鼠标固件", "card-subtitle"))
        behavior.append(separator())
        self.autostart_switch = Gtk.Switch()
        self.autostart_switch.set_active(self.autostart_manager.is_enabled())
        self.autostart_switch.set_valign(Gtk.Align.CENTER)
        self.autostart_switch.connect("state-set", self._on_autostart_state_set)
        behavior.append(field("开机自动启动", self.autostart_switch, "登录桌面后自动打开 INPHIC 控制面板"))
        behavior.append(label(f"配置：{self.autostart_manager.path}", "tiny", wrap=True))
        box.append(behavior)

        if not self.snap.get("connected"):
            self._page_empty(box, "设备未连接", "连接接收器后才能写入高级设置。")
            return
        adv = self.snap.get("advance") or {}
        card = vbox(12)
        card.add_css_class("card")
        card.append(label("无线 / 蓝牙休眠", "card-title"))
        card.append(label("数值越小通常越省电；具体含义由型号固件决定", "card-subtitle"))
        card.append(separator())
        self.sleep_dds: dict[str, Gtk.DropDown] = {}
        for key, title in [
            ("WLDeepSleep", "无线深度休眠"),
            ("WLPrimarySleep", "无线浅休眠"),
            ("BLEDeepSleep", "蓝牙深度休眠"),
            ("BLEPrimarySleep", "蓝牙浅休眠"),
        ]:
            dd = Gtk.DropDown.new_from_strings([str(x) for x in range(8)])
            dd.set_selected(int(adv.get(key, 0)) % 8)
            self.sleep_dds[key] = dd
            card.append(field(title, dd))
        box.append(card)

        game = vbox(12)
        game.add_css_class("card")
        game.append(label("游戏优化", "card-title"))
        game.append(label("写入后会从设备回读确认；超低功耗开启时轮询率会被固件限制", "card-subtitle"))
        game.append(separator())
        self.switches: dict[str, Gtk.Switch] = {}
        for key, title, hint in [
            ("UltraLowDelay", "超低延迟", "降低无线传输延迟"),
            ("UltraLowPower", "超低功耗", "降低功耗，可能影响响应"),
            ("RippleControl", "波纹控制", "平滑鼠标移动"),
            ("MoveWakeUp", "移动唤醒", "移动鼠标时唤醒设备"),
            ("LineCorrect", "直线修正", "提高直线移动稳定性"),
        ]:
            sw = Gtk.Switch()
            sw.set_active(bool(adv.get(key, False)))
            sw.set_valign(Gtk.Align.CENTER)
            self.switches[key] = sw
            game.append(field(title, sw, hint))
        sat = Gtk.DropDown.new_from_strings([str(x) for x in range(4)])
        sat.set_selected(int(adv.get("SilentAltitude", 0)) % 4)
        self.silent_dd = sat
        game.append(field("静音高度", sat, "0..3，0 表示关闭"))
        box.append(game)

        self.action_buttons = [self.global_apply, self.refresh_btn]

    def _on_autostart_state_set(self, _switch: Gtk.Switch, state: bool) -> bool:
        try:
            self.autostart_manager.set_enabled(bool(state))
        except Exception as e:
            self._toast(f"修改开机自启动失败：{e}", 4)
            return True
        self._toast("已开启开机自动启动" if state else "已关闭开机自动启动", 2)
        return False

    def _apply_advanced(self, base: dict[str, Any]) -> None:
        if self.busy:
            return
        adv = dict(base)
        for key, dd in getattr(self, "sleep_dds", {}).items():
            adv[key] = dd.get_selected()
        for key, sw in getattr(self, "switches", {}).items():
            adv[key] = bool(sw.get_active())
        adv["SilentAltitude"] = self.silent_dd.get_selected() if getattr(self, "silent_dd", None) else 0
        self._run_action("正在写入高级设置…", lambda: self.manager.apply_advance(adv), "高级设置已应用")

    # -- macros --------------------------------------------------------------

    def _clear_macro_steps(self) -> None:
        self.macro_step_rows = []
        if hasattr(self, "macro_steps_box"):
            clear_box(self.macro_steps_box)

    def _add_macro_step(self, step: dict[str, Any] | None = None) -> None:
        step = step or {}
        row = hbox(6)
        type_entry = Gtk.Entry()
        type_entry.set_width_chars(12)
        type_entry.set_text(str(step.get("Type", "Delay")))
        code_entry = Gtk.Entry()
        code_entry.set_width_chars(14)
        code_entry.set_text(str(step.get("Code", "100")))
        name_entry = Gtk.Entry()
        name_entry.set_width_chars(14)
        name_entry.set_text(str(step.get("Name", "Delay")))
        lang_entry = Gtk.Entry()
        lang_entry.set_width_chars(12)
        lang_entry.set_text(str(step.get("Lang", "")))
        for entry in (type_entry, code_entry, name_entry, lang_entry):
            entry.set_hexpand(True)
            row.append(entry)
        del_btn = icon_button("edit-delete-symbolic", "删除步骤")
        del_btn.connect("clicked", lambda *_: self._remove_macro_step(row))
        row.append(del_btn)
        self.macro_steps_box.append(row)
        self.macro_step_rows.append((type_entry, code_entry, name_entry, lang_entry, row))

    def _remove_macro_step(self, row: Gtk.Widget) -> None:
        self.macro_step_rows = [x for x in self.macro_step_rows if x[4] is not row]
        parent = row.get_parent()
        if parent is not None:
            parent.remove(row)

    def _collect_macro_steps(self) -> list[dict[str, str]]:
        content: list[dict[str, str]] = []
        for i, (type_entry, code_entry, name_entry, lang_entry, _row) in enumerate(self.macro_step_rows, 1):
            typ = type_entry.get_text().strip()
            code = code_entry.get_text().strip()
            if not typ and not code:
                continue
            if not typ or not code:
                raise ValueError(f"第 {i} 个步骤缺少 Type 或 Code")
            content.append({
                "Type": typ,
                "Name": name_entry.get_text().strip() or typ,
                "Code": code,
                "Lang": lang_entry.get_text().strip(),
            })
        if not content:
            raise ValueError("至少需要一个宏步骤")
        return content

    def _macro_load(self) -> None:
        try:
            data = self.macro_store.load(self.macro_category.get_text(), self.macro_name.get_text())
            self.macro_name.set_text(str(data.get("Name") or self.macro_name.get_text()))
            self._clear_macro_steps()
            for step in data.get("Content", []):
                self._add_macro_step(step)
            self.macro_status.set_text(f"已加载：{data.get('Name', '')}")
        except Exception as e:
            self._toast(f"加载宏失败：{e}", 4)

    def _macro_save(self) -> None:
        try:
            content = self._collect_macro_steps()
            path = self.macro_store.save(self.macro_category.get_text(), self.macro_name.get_text(), content)
            self.macro_status.set_text(f"已保存：{path}")
            self._toast("宏已保存到本地宏库", 3)
        except Exception as e:
            self._toast(f"保存宏失败：{e}", 4)

    def _macro_delete(self) -> None:
        try:
            self.macro_store.delete(self.macro_category.get_text(), self.macro_name.get_text())
            self.macro_status.set_text("宏已删除")
            self._toast("宏已删除", 2)
        except Exception as e:
            self._toast(f"删除宏失败：{e}", 4)

    def _macro_new(self) -> None:
        self.macro_category.set_text(DEFAULT_CATEGORY)
        self.macro_name.set_text("新宏")
        self._clear_macro_steps()
        self._add_macro_step({"Type": "Delay", "Name": "Delay", "Code": "100", "Lang": ""})
        self._add_macro_step({"Type": "KeyDown", "Name": "KeyDown", "Code": "0x1e", "Lang": "KeyA"})
        self._add_macro_step({"Type": "KeyUp", "Name": "KeyUp", "Code": "0x1e", "Lang": "KeyA"})
        self.macro_status.set_text("已新建本地宏")

    def _build_macros(self, box: Gtk.Box) -> None:
        box.append(page_header("宏编程", "创建、编辑和保存本地宏步骤"))
        note = vbox(8)
        note.add_css_class("card")
        note.add_css_class("soft")
        note.append(label("本地宏库", "card-title"))
        note.append(label(
            "当前版本支持宏步骤编辑、保存和本地 .mmf 管理。鼠标 Flash 宏区写入仍在验证中，"
            "不会自动写入硬件。宏步骤字段与原版一致：Type / Code / Name / Lang。",
            "muted", wrap=True,
        ))
        box.append(note)

        form = vbox(10)
        form.add_css_class("card")
        form.append(label("宏文件", "card-title"))
        form.append(separator())
        self.macro_category = Gtk.Entry()
        self.macro_category.set_text(DEFAULT_CATEGORY)
        self.macro_name = Gtk.Entry()
        self.macro_name.set_text("新宏")
        form.append(field("宏组", self.macro_category))
        form.append(field("宏名称", self.macro_name))
        buttons = hbox(8)
        load_btn = button("加载", "secondary", "document-open-symbolic")
        load_btn.connect("clicked", lambda *_: self._macro_load())
        save_btn = button("保存", "primary", "document-save-symbolic")
        save_btn.connect("clicked", lambda *_: self._macro_save())
        new_btn = button("新建", "secondary", "document-new-symbolic")
        new_btn.connect("clicked", lambda *_: self._macro_new())
        del_btn = button("删除", "danger", "edit-delete-symbolic")
        del_btn.connect("clicked", lambda *_: self._macro_delete())
        for b in (load_btn, save_btn, new_btn, del_btn):
            buttons.append(b)
        form.append(buttons)
        self.macro_status = label(str(self.macro_store.root), "tiny")
        form.append(self.macro_status)
        box.append(form)

        editor = vbox(8)
        editor.add_css_class("card")
        editor_head = hbox(8)
        editor_head.append(label("宏步骤", "card-title"))
        add_btn = button("添加步骤", "secondary", "list-add-symbolic")
        add_btn.connect("clicked", lambda *_: self._add_macro_step())
        editor_head.append(add_btn)
        editor.append(editor_head)
        editor.append(label("Type: Delay / KeyDown / KeyUp / MouseDown / MouseUp / MouseMove；Code: 延时毫秒或按键码", "card-subtitle", wrap=True))
        editor.append(separator())
        self.macro_steps_box = vbox(6)
        editor.append(self.macro_steps_box)
        box.append(editor)
        self._macro_new()

    # -- about ---------------------------------------------------------------

    def _build_about(self, box: Gtk.Box) -> None:
        box.append(page_header("关于", "INPHIC 控制面板 for Linux"))
        card = vbox(14)
        card.add_css_class("card")
        card.append(label("INPHIC 控制面板", "big-model"))
        card.append(label(f"版本 {__version__}  ·  原生 GTK4 / hidraw", "muted"))
        card.append(separator())
        card.append(label("协议来源", "card-title"))
        card.append(label(
            "从 INPHIC YU_SetupV2.2.11.exe 内层 Go 后端的厂商 HID 协议移植。"
            "鼠标输入仍由 Linux 内核 usbhid 处理，不需要额外内核模块。",
            "muted", wrap=True,
        ))
        card.append(separator())
        card.append(label("接收器", "card-title"))
        card.append(label("VID 32C2 · PID 0027 · Usage Page 0xFF0F · Report ID 0x0E", "muted", wrap=True))
        card.append(label(f"安装包支持 {len(MODELS)} 个 INPHIC 型号", "muted"))
        box.append(card)

        note = vbox(8)
        note.add_css_class("card")
        note.add_css_class("soft")
        note.append(label("尚未移植", "card-title"))
        note.append(label(
            "固件升级、硬件宏 Flash 写入和完整 Flash 配置导入导出尚未开放，"
            "以避免误写设备配置。当前面板已覆盖 DPI、轮询率、DPI 切换气泡、高级设置、"
            "按键重映射（带 4 KB 备份/回读/自动恢复）和本地宏编辑。",
            "muted", wrap=True,
        ))
        box.append(note)

    # -- actions / async -----------------------------------------------------

    def _select_page(self, name: str) -> None:
        for i, (pname, _t, _i) in enumerate(self.PAGES):
            if pname == name:
                self.nav.select_row(self.nav.get_row_at_index(i))
                break

    def _update_actionbar(self) -> None:
        visible = bool(self.snap.get("connected")) and self.current_page in ("performance", "buttons", "advanced")
        try:
            self.global_actionbar.set_visible(visible)
        except AttributeError:
            return
        if visible:
            labels = {
                "performance": "修改 DPI / 轮询率后点击应用",
                "buttons": "选择后自动写入；也可点击右侧按钮立即应用",
                "advanced": "修改休眠 / 游戏选项后点击应用",
            }
            self.action_hint.set_text(labels.get(self.current_page, "应用当前设置"))
            apply_labels = {
                "performance": "应用性能设置",
                "buttons": "应用按键绑定",
                "advanced": "应用高级设置",
            }
            set_button_text(self.global_apply, apply_labels.get(self.current_page, "应用当前设置"))
            self.global_apply.set_sensitive(not self.busy)

    def _apply_current_page(self) -> None:
        if self.current_page == "performance":
            self._apply_performance()
        elif self.current_page == "buttons":
            self._apply_buttons()
        elif self.current_page == "advanced":
            self._apply_advanced(self.snap.get("advance") or {})

    def _toast(self, message: str, timeout: int = 2) -> None:
        try:
            t = Adw.Toast.new(message)
            t.set_timeout(timeout)
            self.toast_overlay.add_toast(t)
        except Exception:
            print(message, file=sys.stderr)

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        for b in self.action_buttons:
            if b is not None:
                b.set_sensitive(not busy)
        self.refresh_btn.set_sensitive(not busy)

    def _run_action(self, message: str, fn: Callable[[], dict[str, Any]], success: str) -> None:
        if self.busy:
            return
        self._set_busy(True)
        self._toast(message, 1)

        def worker():
            try:
                result = fn()
            except Exception as e:
                GLib.idle_add(self._action_failed, str(e))
            else:
                GLib.idle_add(self._action_done, result, success)

        threading.Thread(target=worker, daemon=True).start()

    def _action_done(self, snapshot: dict[str, Any], message: str) -> bool:
        self._set_busy(False)
        if message in ("DPI 已切换", "DPI 与轮询率已应用"):
            self.overview_light_source = "dpi"
        if message == "按键绑定已应用":
            if self._button_auto_apply_source:
                GLib.source_remove(self._button_auto_apply_source)
                self._button_auto_apply_source = 0
            self.button_pending = {}
            self.button_pending_mode = None
        self._set_snapshot(snapshot)
        self._maybe_show_dpi_bubble(snapshot.get("dpi_state"))
        self._toast(message, 3)
        return False

    def _action_failed(self, message: str) -> bool:
        self._set_busy(False)
        self._toast(f"操作失败：{message}", 5)
        return False

    def _start_connect(self) -> bool:
        if self.busy:
            return False
        self._set_busy(True)
        self.status_badge.set_text("检测中…")
        self.status_badge.remove_css_class("connected")
        self.status_badge.remove_css_class("demo")

        def worker():
            try:
                result = self.manager.connect(demo=False)
            except Exception as e:
                GLib.idle_add(self._connect_failed, str(e))
            else:
                GLib.idle_add(self._connect_done, result)
            return

        threading.Thread(target=worker, daemon=True).start()
        return False

    def _connect_done(self, snapshot: dict[str, Any]) -> bool:
        self._set_busy(False)
        self.overview_light_source = "dpi"
        if self._button_auto_apply_source:
            GLib.source_remove(self._button_auto_apply_source)
            self._button_auto_apply_source = 0
        self.button_pending = {}
        self.button_pending_mode = None
        self._set_snapshot(snapshot)
        self._prime_dpi_bubble()
        self._connect_retry_active = False
        print(f"device connected: {snapshot.get('model_id')} {snapshot.get('model_name')}", file=sys.stderr, flush=True)
        if self.screenshot_path:
            GLib.timeout_add(900, self._snapshot_and_quit)
        else:
            self._toast("设备已连接", 2)
        return False

    def _connect_failed(self, message: str) -> bool:
        self._set_busy(False)
        self._set_snapshot({"connected": False, "error": message})
        print(f"device connect failed: {message}", file=sys.stderr, flush=True)
        if self.screenshot_path:
            GLib.timeout_add(300, self._snapshot_and_quit)
        else:
            if not self._connect_retry_active:
                self._toast("未连接：移动鼠标唤醒后会自动重试", 4)
                self._connect_retry_active = True
            GLib.timeout_add(2500, self._auto_retry_connect)
        return False

    def _auto_retry_connect(self) -> bool:
        if self.snap.get("connected") or self.busy:
            self._connect_retry_active = False
            return False
        self._start_connect()
        return False

    def _connect_demo(self) -> None:
        if self.busy:
            return
        self._set_busy(True)
        def worker():
            try:
                result = self.manager.connect(demo=True)
            except Exception as e:
                GLib.idle_add(self._action_failed, str(e))
            else:
                GLib.idle_add(self._connect_done, result)
        threading.Thread(target=worker, daemon=True).start()

    def _on_close(self, *_args):
        self._closing = True
        if self._button_auto_apply_source:
            GLib.source_remove(self._button_auto_apply_source)
            self._button_auto_apply_source = 0
        self.manager.close()
        return False

    # -- screenshot ----------------------------------------------------------

    def _snapshot_and_quit(self) -> bool:
        if not self.screenshot_path:
            return False
        if self._snapshot_tries >= 12:
            print("screenshot failed: no render node after retries", file=sys.stderr)
            self.get_application().quit()
            return False
        self._snapshot_tries += 1
        if not self.get_mapped():
            GLib.timeout_add(250, self._snapshot_and_quit)
            return False
        renderer = None
        retry = False
        try:
            display = Gdk.Display.get_default()
            renderer = Gsk.CairoRenderer.new()
            renderer.realize_for_display(display)
            paintable = Gtk.WidgetPaintable.new(self)
            snapshot = Gtk.Snapshot.new()
            paintable.snapshot(snapshot, self.get_width(), self.get_height())
            node = snapshot.to_node()
            if node is None:
                raise RuntimeError("window has no render node yet")
            texture = renderer.render_texture(node, None)
            if texture is None:
                raise RuntimeError("renderer returned no texture")
            texture.save_to_png(self.screenshot_path)
            print(f"screenshot: {self.screenshot_path}", file=sys.stderr)
        except Exception as e:
            print(f"screenshot attempt {self._snapshot_tries}: {e}", file=sys.stderr)
            retry = True
        finally:
            if renderer is not None:
                try:
                    if renderer.is_realized():
                        renderer.unrealize()
                except Exception:
                    pass
        if retry:
            GLib.timeout_add(250, self._snapshot_and_quit)
            return False
        self.get_application().quit()
        return False


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------


class InphicApplication(Adw.Application):
    def __init__(self, demo: bool = False, screenshot: str | None = None, page: str = "overview", app_id: str = "io.github.inphic.linux"):
        super().__init__(application_id=app_id, flags=0)
        self.demo = demo
        self.screenshot = screenshot
        self.page = page
        self.manager = DeviceManager()
        self.window: InphicWindow | None = None

    def do_activate(self) -> None:
        if self.window is None:
            self.window = InphicWindow(self, self.manager, demo=self.demo, screenshot=self.screenshot, initial_page=self.page)
        self.window.present()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="inphic-linux-gui", description="INPHIC 控制面板 for Linux")
    parser.add_argument("--demo", action="store_true", help="演示模式：不访问硬件，用于查看面板")
    parser.add_argument("--screenshot", metavar="PATH", help="启动演示面板并保存截图后退出")
    parser.add_argument("--page", choices=["overview", "performance", "buttons", "advanced", "macros", "about"], default="overview", help="启动时显示的页面")
    parser.add_argument("--offline", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--hardware", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    demo = args.demo or (bool(args.screenshot) and not args.offline and not args.hardware)
    app = InphicApplication(demo=demo, screenshot=args.screenshot, page=args.page)
    return app.run([sys.argv[0]])


if __name__ == "__main__":
    raise SystemExit(main())
