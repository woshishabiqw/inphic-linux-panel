from __future__ import annotations

import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from . import protocol as P

KEY_LAYER_SIZE = 0x400
KEY_BANK_SIZE = 0x100
KEYMAP_OFFSET = 0x00
KEY_ENTRY_COUNT = 12
PROFILE_MARKER_OFFSET = 0x1E
LAYER_CHECKSUM_OFFSET = 0x1F
LAYER_CHECKSUM_SEED = 0x5A
FLASH_WRITE_CHUNK = 10
DISABLED_VALUE = 0xFFFF


@dataclass(frozen=True)
class ButtonHotspot:
    key_name: str
    label_zh: str
    label_en: str
    logic_code: int
    location_code: int
    left: int
    top: int
    width: int = 100
    height: int = 30


# The coordinates are percentages from the original A9 keymap.json.  They are
# intentionally not pixel coordinates: the Windows front-end places a 100px
# clickable label at these positions over the 506x390 mouse image.
KEYMAP: tuple[ButtonHotspot, ...] = (
    ButtonHotspot("mouse_key_1", "左键", "Left Click", 0, 0, 2, 27),
    ButtonHotspot("mouse_key_2", "右键", "Right Click", 1, 1, 80, 27),
    ButtonHotspot("mouse_key_3", "中键", "Middle Click", 2, 2, 80, 16),
    ButtonHotspot("mouse_key_4", "前进", "Advance", 4, 4, 2, 55),
    ButtonHotspot("mouse_key_5", "后退", "Back", 3, 3, 2, 68),
    ButtonHotspot("mouse_key_8", "DPI 切换", "DPI Loop", 7, 7, 2, 43),
    ButtonHotspot("mouse_key_9", "滚轮上", "Wheel Up", 8, 8, 80, 4),
    ButtonHotspot("mouse_key_10", "滚轮下", "Wheel Down", 9, 9, 80, 43),
)


@dataclass(frozen=True)
class BindingOption:
    value: int
    show: str
    zh: str
    lang: str
    category: str

    @property
    def hex_value(self) -> str:
        return f"0x{self.value:04X}"


# These are the built-in lists from the original front-end.
MOUSE_OPTIONS: tuple[BindingOption, ...] = (
    BindingOption(0x4181, "Left Click", "左键", "mouse_kf_mouse_left", "mouse"),
    BindingOption(0x4182, "Right Click", "右键", "mouse_kf_mouse_right", "mouse"),
    BindingOption(0x4184, "Middle Click", "中键", "mouse_kf_mouse_middle", "mouse"),
    BindingOption(0x4190, "Advance", "前进", "mouse_kf_mouse_advance", "mouse"),
    BindingOption(0x4188, "Back", "后退", "mouse_kf_mouse_back", "mouse"),
    BindingOption(0x4201, "Wheel Up", "滚轮上", "mouse_kf_mouse_wheel_up", "mouse"),
    BindingOption(0x42FF, "Wheel Down", "滚轮下", "mouse_kf_mouse_wheel_down", "mouse"),
    BindingOption(0x4302, "Fire Key", "火力键", "mouse_kf_mouse_fire_key", "mouse"),
    BindingOption(0xFFFF, "Disable Key", "禁用", "mouse_kfs_disable", "mouse"),
)

SHORTCUT_OPTIONS: tuple[BindingOption, ...] = (
    BindingOption(0x311B, "Cut", "剪切", "mouse_kf_shortcut_cut", "shortcut"),
    BindingOption(0x3106, "Copy", "复制", "mouse_kf_shortcut_copy", "shortcut"),
    BindingOption(0x3119, "Paste", "粘贴", "mouse_kf_shortcut_paste", "shortcut"),
    BindingOption(0x3112, "Open", "打开", "mouse_kf_shortcut_open", "shortcut"),
    BindingOption(0x3116, "Save", "保存", "mouse_kf_shortcut_save", "shortcut"),
    BindingOption(0x3109, "Find", "查找", "mouse_kf_shortcut_find", "shortcut"),
    BindingOption(0x311C, "Redo", "重做", "mouse_kf_shortcut_redo", "shortcut"),
    BindingOption(0x311D, "Undo", "撤销", "mouse_kf_shortcut_undo", "shortcut"),
    BindingOption(0x3104, "Select All", "全选", "mouse_kf_shortcut_select_all", "shortcut"),
    BindingOption(0x3113, "Print", "打印", "mouse_kf_shortcut_print", "shortcut"),
    BindingOption(0x506F, "Bright+", "亮度+", "mouse_kf_shortcut_brightness_plus", "shortcut"),
    BindingOption(0x5070, "Bright-", "亮度-", "mouse_kf_shortcut_brightness_sub", "shortcut"),
    BindingOption(0x5192, "Calculator", "计算器", "mouse_kf_shortcut_calculator", "shortcut"),
    BindingOption(0x5194, "Computer", "此电脑", "mouse_kf_shortcut_computer", "shortcut"),
    BindingOption(0x5223, "HomePage", "主页", "mouse_kf_shortcut_homepage", "shortcut"),
    BindingOption(0x518A, "Mail", "邮件", "mouse_kf_shortcut_mail", "shortcut"),
    BindingOption(0x4802, "DPI Loop", "DPI 循环", "mouse_kf_dpi_loop", "shortcut"),
    BindingOption(0x4801, "DPI+", "DPI+", "mouse_kf_dpi_plus", "shortcut"),
    BindingOption(0x4800, "DPI-", "DPI-", "mouse_kf_dpi_sub", "shortcut"),
    BindingOption(0x480B, "Snipe DPI-", "狙击 DPI-", "mouse_kf_advance_snipe_dpi_sub", "shortcut"),
    BindingOption(0x480A, "Snipe DPI+", "狙击 DPI+", "mouse_kf_advance_snipe_dpi_plus", "shortcut"),
)

MEDIA_OPTIONS: tuple[BindingOption, ...] = (
    BindingOption(0x50E9, "Volume+", "音量+", "mouse_kf_media_volume_plus", "media"),
    BindingOption(0x50EA, "Volume-", "音量-", "mouse_kf_media_volume_sub", "media"),
    BindingOption(0x50E2, "Mute", "静音", "mouse_kf_media_mute", "media"),
    BindingOption(0x5183, "Media", "媒体", "mouse_kf_media_media", "media"),
    BindingOption(0x50CD, "Play/Pause", "播放/暂停", "mouse_kf_media_play_pause", "media"),
    BindingOption(0x50B6, "Previous", "上一曲", "mouse_kf_media_previous", "media"),
    BindingOption(0x50B5, "Next", "下一曲", "mouse_kf_media_next", "media"),
    BindingOption(0x50B7, "Stop", "停止", "mouse_kf_media_stop", "media"),
)

# USB HID keyboard usage IDs used by the original Windows front-end.
KEY_NAMES: dict[int, str] = {
    0x04: "A", 0x05: "B", 0x06: "C", 0x07: "D", 0x08: "E", 0x09: "F",
    0x0A: "G", 0x0B: "H", 0x0C: "I", 0x0D: "J", 0x0E: "K", 0x0F: "L",
    0x10: "M", 0x11: "N", 0x12: "O", 0x13: "P", 0x14: "Q", 0x15: "R",
    0x16: "S", 0x17: "T", 0x18: "U", 0x19: "V", 0x1A: "W", 0x1B: "X",
    0x1C: "Y", 0x1D: "Z",
    0x1E: "1", 0x1F: "2", 0x20: "3", 0x21: "4", 0x22: "5",
    0x23: "6", 0x24: "7", 0x25: "8", 0x26: "9", 0x27: "0",
    0x28: "Enter", 0x29: "Esc", 0x2A: "Backspace", 0x2B: "Tab", 0x2C: "Space",
    0x2D: "-", 0x2E: "=", 0x2F: "[", 0x30: "]", 0x31: "\\", 0x33: ";",
    0x34: "'", 0x35: "`", 0x36: ",", 0x37: ".", 0x38: "/", 0x39: "Caps Lock",
    0x3A: "F1", 0x3B: "F2", 0x3C: "F3", 0x3D: "F4", 0x3E: "F5",
    0x3F: "F6", 0x40: "F7", 0x41: "F8", 0x42: "F9", 0x43: "F10",
    0x44: "F11", 0x45: "F12", 0x46: "Print Screen", 0x47: "Scroll Lock",
    0x48: "Pause", 0x49: "Insert", 0x4A: "Home", 0x4B: "Page Up",
    0x4C: "Delete", 0x4D: "End", 0x4E: "Page Down", 0x4F: "→",
    0x50: "←", 0x51: "↓", 0x52: "↑", 0x53: "Num Lock", 0x54: "/",
    0x55: "*", 0x56: "-", 0x57: "+", 0x58: "Num Enter", 0x59: "Num 1",
    0x5A: "Num 2", 0x5B: "Num 3", 0x5C: "Num 4", 0x5D: "Num 5",
    0x5E: "Num 6", 0x5F: "Num 7", 0x60: "Num 8", 0x61: "Num 9",
    0x62: "Num 0", 0x63: "Num .", 0x65: "Menu",
}

MODIFIER_BITS = {
    "ctrl": 0x1100,
    "shift": 0x1200,
    "alt": 0x1400,
    "win": 0x1800,
}

CATEGORY_LABELS = {
    "mouse": "鼠标功能",
    "shortcut": "快捷键",
    "keyboard": "键盘",
    "media": "多媒体",
    "macro": "宏命令",
}

_ALL_OPTIONS = MOUSE_OPTIONS + SHORTCUT_OPTIONS + MEDIA_OPTIONS
_OPTIONS_BY_VALUE = {opt.value: opt for opt in reversed(_ALL_OPTIONS)}


def default_values() -> list[int]:
    """Default key table used by the shipped A9 profile."""
    return [
        0x4181, 0x4182, 0x4184, 0x4188, 0x4190, DISABLED_VALUE,
        DISABLED_VALUE, 0x4802, 0x4201, 0x42FF, DISABLED_VALUE, DISABLED_VALUE,
    ]


def parse_layer_bank(data: bytes | bytearray, mode: int) -> list[int]:
    """Decode the 12 key words from the first 0x100-byte bank of a layer."""
    if len(data) < KEY_BANK_SIZE:
        raise ValueError(f"按键层数据过短: {len(data)} < {KEY_BANK_SIZE}")
    if not 0 <= mode <= 3:
        raise ValueError("按键配置层必须在 0..3")
    marker = data[PROFILE_MARKER_OFFSET]
    checksum = data[LAYER_CHECKSUM_OFFSET]
    if marker == 0xFF:
        return default_values()
    if marker != mode:
        raise ValueError(f"按键层标记异常: {marker:#04x}，预期 {mode:#04x}")
    expected = layer_checksum8(data[:LAYER_CHECKSUM_OFFSET])
    if checksum != expected:
        raise ValueError(f"按键层校验失败: {checksum:#04x} != {expected:#04x}")
    return [
        int.from_bytes(data[KEYMAP_OFFSET + i * 2:KEYMAP_OFFSET + i * 2 + 2], "little")
        for i in range(KEY_ENTRY_COUNT)
    ]


def apply_values_to_bank(data: bytes | bytearray, mode: int, values: Iterable[int]) -> bytes:
    """Return a copy of the first bank with the key table and checksum updated."""
    if len(data) < KEY_BANK_SIZE:
        raise ValueError(f"按键层数据过短: {len(data)} < {KEY_BANK_SIZE}")
    if not 0 <= mode <= 3:
        raise ValueError("按键配置层必须在 0..3")
    vals = list(values)
    if len(vals) != KEY_ENTRY_COUNT:
        raise ValueError(f"按键表必须包含 {KEY_ENTRY_COUNT} 项")
    if not any(v == 0x4181 for v in vals):
        raise ValueError("至少需要保留一个左键功能，避免鼠标无法点击")
    out = bytearray(data[:KEY_BANK_SIZE])
    for i, value in enumerate(vals):
        if not 0 <= int(value) <= 0xFFFF:
            raise ValueError(f"按键值超出范围: {value!r}")
        out[KEYMAP_OFFSET + i * 2:KEYMAP_OFFSET + i * 2 + 2] = int(value).to_bytes(2, "little")
    out[PROFILE_MARKER_OFFSET] = mode
    out[LAYER_CHECKSUM_OFFSET] = layer_checksum8(out[:LAYER_CHECKSUM_OFFSET])
    return bytes(out)


def layer_checksum8(data: bytes | bytearray) -> int:
    checksum = LAYER_CHECKSUM_SEED
    for value in data[:LAYER_CHECKSUM_OFFSET]:
        checksum ^= value
    return checksum & 0xFF


def checksum16(data: bytes | bytearray) -> int:
    checksum = 0xFA21
    for i in range(0, len(data), 2):
        pair = bytes(data[i:i + 2])
        checksum = (checksum + int.from_bytes(pair, "little")) & 0xFFFF
    return checksum


def make_keyboard_option(key_code: int, modifiers: Iterable[str] = ()) -> BindingOption:
    if key_code not in KEY_NAMES:
        raise ValueError(f"不支持的键盘按键码: {key_code:#04x}")
    value = 0x2000 | key_code
    labels: list[str] = []
    for name in modifiers:
        key = name.lower()
        if key not in MODIFIER_BITS:
            raise ValueError(f"不支持的修饰键: {name}")
        value |= MODIFIER_BITS[key]
        labels.append({"ctrl": "Ctrl", "shift": "Shift", "alt": "Alt", "win": "Win"}[key])
    labels.append(KEY_NAMES[key_code])
    show = "+".join(labels)
    return BindingOption(value, show, show, f"{show}(combination_Key)", "keyboard")


def decode_keyboard_value(value: int) -> str | None:
    if not value & 0x2000:
        return None
    key_code = value & 0xFF
    key_name = KEY_NAMES.get(key_code)
    if not key_name:
        return None
    labels: list[str] = []
    if (value & MODIFIER_BITS["ctrl"]) == MODIFIER_BITS["ctrl"]:
        labels.append("Ctrl")
    if (value & MODIFIER_BITS["shift"]) == MODIFIER_BITS["shift"]:
        labels.append("Shift")
    if (value & MODIFIER_BITS["alt"]) == MODIFIER_BITS["alt"]:
        labels.append("Alt")
    if (value & MODIFIER_BITS["win"]) == MODIFIER_BITS["win"]:
        labels.append("Win")
    labels.append(key_name)
    return "+".join(labels)


def option_for_value(value: int) -> BindingOption | None:
    option = _OPTIONS_BY_VALUE.get(int(value))
    if option is not None:
        return option
    keyboard = decode_keyboard_value(int(value))
    if keyboard:
        return BindingOption(int(value), keyboard, keyboard, f"{keyboard}(combination_Key)", "keyboard")
    return None


def value_label(value: int) -> str:
    option = option_for_value(value)
    if option is not None:
        return option.zh
    if int(value) & 0x8000:
        return "宏 / 自定义"
    return f"0x{int(value):04X}"


def validate_values(values: Iterable[int]) -> list[int]:
    vals = [int(v) for v in values]
    if len(vals) != KEY_ENTRY_COUNT:
        raise ValueError(f"按键表必须包含 {KEY_ENTRY_COUNT} 项")
    if any(v < 0 or v > 0xFFFF for v in vals):
        raise ValueError("按键值必须在 0x0000..0xFFFF")
    if not any(v == 0x4181 for v in vals):
        raise ValueError("至少需要保留一个左键功能，避免鼠标无法点击")
    return vals


class BindingBackupStore:
    """Small, atomic on-disk backup store for the 4 KiB keymap Flash block."""

    def __init__(self, root: str | os.PathLike[str] | None = None):
        if root is None:
            root = Path.home() / ".local" / "share" / "inphic-linux" / "backups" / "buttons"
        self.root = Path(root)

    def save(self, mode: int, flash: bytes) -> Path:
        if not 0 <= mode <= 3:
            raise ValueError("按键配置层必须在 0..3")
        if len(flash) != 0x1000:
            raise ValueError("按键 Flash 备份必须为 4096 字节")
        self.root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        path = self.root / f"buttons-mode{mode}-{stamp}.bin"
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(flash)
        os.chmod(tmp, 0o600)
        tmp.replace(path)
        return path

    def latest(self, mode: int | None = None) -> Path | None:
        pattern = "buttons-mode*.bin" if mode is None else f"buttons-mode{mode}-*.bin"
        paths = sorted(self.root.glob(pattern), key=lambda p: p.stat().st_mtime_ns, reverse=True)
        return paths[0] if paths else None


class BindingFlashIO:
    """Protocol-level keymap Flash access shared by the CLI and GTK panel."""

    def __init__(self, transport: Any, backup_store: BindingBackupStore | None = None):
        self.transport = transport
        self.backup_store = backup_store or BindingBackupStore()

    def read_flash(self, addr: int, length: int) -> bytes:
        out = bytearray()
        while len(out) < length:
            n = min(27, length - len(out))
            current = addr + len(out)
            packet = P.packet_read_mouse_flash(current, n)
            resp = self.transport.transaction(packet, timeout=0.6, retries=3, match_command=0x52)
            if len(resp) < 5 + n or resp[:5] != bytes(packet[:5]):
                raise RuntimeError(f"Flash 读取响应异常: {resp.hex(' ')}")
            out.extend(resp[5:5 + n])
        return bytes(out)

    def erase_bank(self, bank: int) -> None:
        packet = P.packet_erase_mouse_flash(bank)
        resp = self.transport.transaction(packet, timeout=0.8, retries=3, match_command=0x53)
        if len(resp) < 5 or resp[:3] != bytes(packet[:3]) or resp[4] != 1:
            raise RuntimeError(f"Flash 擦除被拒绝: {resp.hex(' ')}")

    def reload_keymap(self) -> None:
        """Ask the firmware to reload key definitions from Flash.

        The Windows backend sends CMD_GetMouseDeviceInfo with the special
        selector byte 0x80 immediately after WriteFlash.  Without this extra
        command the Flash content can be correct while the running firmware
        still uses the previous key mapping.
        """
        # x86 stores ``movw $0x0080`` little-endian, so the original call is
        # report[2] = 0x80 (reload selector), report[3] = 0x00 (mode).
        packet = P.packet_get_mouse_device_info(0x80, 0)
        resp = self.transport.transaction(packet, timeout=1.0, retries=3, match_command=0x60)
        if len(resp) < 2 or resp[:2] != bytes((P.REPORT_ID, 0x60)):
            raise RuntimeError(f"按键映射重载失败: {resp.hex(' ')}")

    def write_bank(self, addr: int, data: bytes | bytearray) -> None:
        if addr % KEY_BANK_SIZE or len(data) != KEY_BANK_SIZE:
            raise ValueError("按键 Flash 写入必须对齐到 0x100 字节 bank")
        self.erase_bank(addr // KEY_BANK_SIZE)
        raw = bytes(data)
        for offset in range(0, len(raw), FLASH_WRITE_CHUNK):
            chunk = raw[offset:offset + FLASH_WRITE_CHUNK]
            fifo = P.packet_write_mouse_fifo(0, chunk)
            resp = self.transport.transaction(fifo, timeout=0.8, retries=3, match_command=0x51)
            if resp[:4 + len(chunk)] != bytes(fifo[:4 + len(chunk)]):
                raise RuntimeError(f"Flash FIFO 确认失败（偏移 {offset:#x}）: {resp.hex(' ')}")

            current = addr + offset
            commit = P.packet_commit_mouse_flash(current, len(chunk), checksum16(chunk))
            resp = self.transport.transaction(commit, timeout=0.8, retries=3, match_command=0x50)
            if len(resp) < 6 or resp[:5] != bytes(commit[:5]) or resp[5] != 1:
                raise RuntimeError(f"Flash 提交失败（偏移 {offset:#x}）: {resp.hex(' ')}")
            time.sleep(0.003)

    def read_bindings(self, mode: int) -> list[int]:
        self._validate_mode(mode)
        bank = self.read_flash(mode * KEY_LAYER_SIZE, KEY_BANK_SIZE)
        return parse_layer_bank(bank, mode)

    def write_bindings(self, mode: int, values: Iterable[int]) -> tuple[list[int], Path]:
        self._validate_mode(mode)
        vals = validate_values(values)
        full_backup = self.read_flash(0, 0x1000)
        backup_path = self.backup_store.save(mode, full_backup)
        bank_addr = mode * KEY_LAYER_SIZE
        old_bank = full_backup[bank_addr:bank_addr + KEY_BANK_SIZE]
        new_bank = apply_values_to_bank(old_bank, mode, vals)
        if new_bank == old_bank:
            self.reload_keymap()
            return vals, backup_path
        try:
            self.write_bank(bank_addr, new_bank)
            if self.read_flash(bank_addr, KEY_BANK_SIZE) != new_bank:
                raise RuntimeError("按键配置写入后回读不一致")
            self.reload_keymap()
        except Exception as write_error:
            try:
                self.write_bank(bank_addr, old_bank)
                if self.read_flash(bank_addr, KEY_BANK_SIZE) != old_bank:
                    raise RuntimeError("自动恢复后回读仍不一致")
                self.reload_keymap()
            except Exception as restore_error:
                raise RuntimeError(
                    f"按键写入失败，且自动恢复失败：{write_error}; 恢复错误：{restore_error}; "
                    f"备份文件：{backup_path}"
                ) from restore_error
            raise RuntimeError(f"按键写入失败，已自动恢复原配置：{write_error}") from write_error
        return vals, backup_path

    @staticmethod
    def _validate_mode(mode: int) -> None:
        if not 0 <= int(mode) <= 3:
            raise ValueError("按键配置层必须在 0..3")
