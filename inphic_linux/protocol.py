from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPORT_ID = 0x0E
VID = 0x32C2
PID = 0x0027

# DPI values are written with command 0x62 and sub-selector 0x80:
#   0e 62 80 v0 v1 ... v7
# This was confirmed on real A9 hardware: the DPI readback changes immediately.
DPI_WRITE_ENABLED = True

# Report-rate wire values.  The JSON profiles use 0..3; 3 is the default on
# all shipped INPHIC profiles (1000 Hz).
RATE_TO_WIRE = {125: 0, 250: 1, 500: 2, 1000: 3}
WIRE_TO_RATE = {v: k for k, v in RATE_TO_WIRE.items()}

# Known receiver/dongle model IDs.
DONGLE_NAMES = {
    "0x01660003": "BYKC 6239 Dongle",
    "0x01660004": "BYKC 6219 Dongle",
}


class ProtocolError(RuntimeError):
    pass


def _pkt(command: int, payload: bytes | bytearray | None = None) -> bytearray:
    report = bytearray([REPORT_ID, command])
    if payload:
        report.extend(payload)
    return report


def packet_get_device_info() -> bytearray:
    return _pkt(0x20)


def packet_get_model_info() -> bytearray:
    return _pkt(0x21)


def packet_get_mouse_model_info() -> bytearray:
    return _pkt(0x61)


def packet_get_mouse_device_info(profile: int = 0, mode: int = 0) -> bytearray:
    # CMD_GetMouseDeviceInfo sets report[2]=profile and report[3]=mode.
    return _pkt(0x60, bytes((profile & 0xFF, mode & 0xFF)))


def packet_get_dpi_info(profile: int = 0) -> bytearray:
    # CMD_GetMouseDPIInfo: report[2] = profile selector; returns
    # [.., count, value0..value7, current_level].
    return _pkt(0x62, bytes((profile & 0xFF,)))


def packet_get_all_dpis(mode: int = 1) -> bytearray:
    return _pkt(0x63, bytes((mode & 0xFF,)))


def packet_read_mouse_flash(addr: int, length: int) -> bytearray:
    """Read a mouse Flash range (0x52, little-endian address)."""
    if not 0 <= int(addr) <= 0xFFFF:
        raise ValueError("Flash 地址必须在 0..0xffff")
    if not 1 <= int(length) <= 27:
        raise ValueError("单次 Flash 读取长度必须在 1..27")
    return _pkt(0x52, int(addr).to_bytes(2, "little") + bytes([int(length)]))


def packet_erase_mouse_flash(bank: int) -> bytearray:
    """Erase one 0x100-byte Flash bank selected by its 8-bit bank index."""
    if not 0 <= int(bank) <= 0xFF:
        raise ValueError("Flash bank 必须在 0..0xff")
    bank = int(bank)
    return _pkt(0x53, bytes((bank, (~bank) & 0xFF, 0x55, 0xAA)))


def packet_write_mouse_fifo(offset: int, data: bytes | bytearray) -> bytearray:
    """Fill the mouse Flash FIFO with up to 12 bytes."""
    if not 0 <= int(offset) <= 0xFF:
        raise ValueError("FIFO offset 必须在 0..0xff")
    payload = bytes(data)
    if not 1 <= len(payload) <= 12:
        raise ValueError("FIFO 数据长度必须在 1..12")
    return _pkt(0x51, bytes((int(offset), len(payload))) + payload)


def packet_commit_mouse_flash(addr: int, length: int, checksum: int) -> bytearray:
    """Commit FIFO bytes to Flash; checksum is little-endian."""
    if not 0 <= int(addr) <= 0xFFFF:
        raise ValueError("Flash 地址必须在 0..0xffff")
    if not 1 <= int(length) <= 12:
        raise ValueError("Flash 提交长度必须在 1..12")
    return _pkt(
        0x50,
        int(addr).to_bytes(2, "little")
        + bytes((int(length), 0xA5))
        + (int(checksum) & 0xFFFF).to_bytes(2, "little"),
    )


def packet_set_dpi_values(values: list[int] | tuple[int, ...]) -> bytearray:
    """Build the DPI-value write report used by CMD_SetMouseDPI.

    The Windows driver packs up to eight sensor values (not human DPI values)
    into this report and pads unused levels with 0xff.  The command byte is
    0x62 with selector 0x80; 0x80 on its own is not a valid command.
    """
    vals = list(values)
    if len(vals) > 8:
        raise ValueError("最多只能设置 8 个 DPI 档位")
    if any(not 0 <= int(v) <= 0xFF for v in vals):
        raise ValueError("DPI 传感器值必须在 0..255 之间")
    vals += [0xFF] * (8 - len(vals))
    return _pkt(0x62, bytes([0x80]) + bytes(int(v) for v in vals))


def packet_set_dpi_levels(levels: list[int] | tuple[int, ...]) -> bytearray:
    """Set the four active DPI-level selectors (wire values 0..7)."""
    vals = list(levels)
    if len(vals) != 4:
        raise ValueError("DPI level 选择必须是 4 个值")
    payload = bytearray((0x00, 0x0F))
    payload.extend((v & 7) for v in vals)
    return _pkt(0x60, payload)


def packet_set_report_rate(
    usb: list[int] | tuple[int, ...],
    wireless: list[int] | tuple[int, ...],
) -> bytearray:
    """Set USB/wireless report rates for the four on-board profiles."""
    if len(usb) != 4 or len(wireless) != 4:
        raise ValueError("USB/无线轮询率都需要 4 个档位")
    payload = bytearray((0x00, 0xF0))
    for u, w in zip(usb, wireless):
        if u not in RATE_TO_WIRE or w not in RATE_TO_WIRE:
            raise ValueError(f"不支持的轮询率: {u}/{w}")
        payload.append(((RATE_TO_WIRE[u] & 3) << 6) | ((RATE_TO_WIRE[w] & 3) << 4))
    return _pkt(0x60, payload)


def packet_set_advance(advance: dict[str, Any]) -> bytearray:
    """Build the 0x60/0x40/0x00 advance-settings packet.

    Fields are packed as in CMD_SetMouseAdvanceSetting:
      byte 12: WLDeepSleep (0..7) | WLPrimarySleep << 4
      byte 13: BLEDeepSleep (0..7) | BLEPrimarySleep << 4
      byte 14: SilentAltitude (0..3) | flags for UltraLowDelay,
               UltraLowPower, RippleControl, MoveWakeUp
      byte 15: reserved / bit 0
    """
    def nibble(value: Any, name: str) -> int:
        try:
            v = int(value)
        except (TypeError, ValueError):
            raise ValueError(f"{name} 必须是整数")
        if not 0 <= v <= 7:
            raise ValueError(f"{name} 范围应为 0..7")
        return v

    # The Windows struct order is WLPrimarySleep, WLDeepSleep,
    # BLEPrimarySleep, BLEDeepSleep; the wire nibble order follows it.
    b12 = nibble(advance.get("WLPrimarySleep", 0), "WLPrimarySleep")
    b12 |= nibble(advance.get("WLDeepSleep", 0), "WLDeepSleep") << 4
    b13 = nibble(advance.get("BLEPrimarySleep", 0), "BLEPrimarySleep")
    b13 |= nibble(advance.get("BLEDeepSleep", 0), "BLEDeepSleep") << 4

    silent = int(advance.get("SilentAltitude", 0)) & 0x03
    b14 = silent
    for bit, key in (
        (0x10, "UltraLowDelay"),
        (0x20, "UltraLowPower"),
        (0x40, "RippleControl"),
        (0x80, "MoveWakeUp"),
    ):
        if bool(advance.get(key, False)):
            b14 |= bit
    # bit 0 is LineCorrect in the original AdvanceSetting struct.
    b15 = 0x01 if bool(advance.get("LineCorrect", False)) else 0x00

    payload = bytearray(14)
    payload[0] = 0x40   # report[2]
    payload[1] = 0x00   # report[3]
    payload[10] = b12   # report[12]
    payload[11] = b13
    payload[12] = b14
    payload[13] = b15
    return _pkt(0x60, payload)


def packet_reset() -> bytearray:
    # CMD_MouseReset: [reportID, 0x5f, 0x55, 0xaa]
    return _pkt(0x5F, bytes((0x55, 0xAA)))


@dataclass(frozen=True)
class ModelInfo:
    model_id: str
    firmware: int


@dataclass(frozen=True)
class DpiState:
    # CMD_GetMouseDPIInfo returns byte2 and eight sensor values.  byte11 is
    # the sensor DPIType, not the active level.  The active level comes from
    # CMD_GetMouseDeviceInfo (0x60) and is stored in levels[mode].
    current_value: int
    values: tuple[int, ...]
    profile_index: int
    levels: tuple[int, ...] = ()
    mode: int = 0

    @property
    def active_level(self) -> int | None:
        if 0 <= self.mode < len(self.levels):
            return self.levels[self.mode]
        return None


def parse_model_info(resp: bytes) -> ModelInfo:
    if len(resp) < 20:
        raise ProtocolError(f"型号信息响应过短: {len(resp)} 字节")
    model_id = int.from_bytes(resp[14:18], "big")
    firmware = int.from_bytes(resp[18:20], "big")
    return ModelInfo(f"0x{model_id:08X}", firmware)


def parse_dpi_state(resp: bytes) -> DpiState:
    if len(resp) < 12:
        raise ProtocolError(f"DPI 信息响应过短: {len(resp)} 字节")
    return DpiState(current_value=resp[2], values=tuple(resp[3:11]), profile_index=resp[11])


def parse_report_rates(resp: bytes) -> tuple[list[int], list[int]]:
    """Extract USB/wireless rate indices from CMD_GetMouseDeviceInfo."""
    if len(resp) < 8:
        return [], []
    usb = [((resp[4 + i] >> 6) & 0x03) for i in range(4)]
    wl = [((resp[4 + i] >> 4) & 0x03) for i in range(4)]
    return [WIRE_TO_RATE.get(v, v) for v in usb], [WIRE_TO_RATE.get(v, v) for v in wl]


@dataclass(frozen=True)
class MouseDeviceState:
    mode: int
    dpi_levels: tuple[int, ...]
    usb_rates: tuple[int, ...]
    wl_rates: tuple[int, ...]
    advance: dict[str, Any] = field(default_factory=dict)


def parse_mouse_device_info(resp: bytes) -> MouseDeviceState:
    """Parse CMD_GetMouseDeviceInfo (0x60) response fields.

    The four DPILevels bytes are the level selectors (bit 0..2) for the four
    on-board profiles.  The active level is DPILevels[Mode].
    """
    if len(resp) < 16:
        raise ProtocolError(f"鼠标设备信息响应过短: {len(resp)} 字节")
    levels = tuple((resp[4 + i] & 0x07) for i in range(4))
    usb = tuple(WIRE_TO_RATE.get((resp[4 + i] >> 6) & 0x03, 0) for i in range(4))
    wl = tuple(WIRE_TO_RATE.get((resp[4 + i] >> 4) & 0x03, 0) for i in range(4))
    b12, b13, b14, b15 = resp[12], resp[13], resp[14], resp[15]
    advance = {
        "WLPrimarySleep": b12 & 0x07,
        "WLDeepSleep": (b12 >> 4) & 0x07,
        "BLEPrimarySleep": b13 & 0x07,
        "BLEDeepSleep": (b13 >> 4) & 0x07,
        "SilentAltitude": b14 & 0x03,
        "UltraLowDelay": bool(b14 & 0x10),
        "UltraLowPower": bool(b14 & 0x20),
        "RippleControl": bool(b14 & 0x40),
        "MoveWakeUp": bool(b14 & 0x80),
        "LineCorrect": bool(b15 & 0x01),
    }
    return MouseDeviceState(mode=resp[2], dpi_levels=levels, usb_rates=usb, wl_rates=wl, advance=advance)


def load_models() -> dict[str, dict[str, Any]]:
    path = Path(__file__).resolve().parent / "data" / "models.json"
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)["models"]


def dongle_name(model_id: str | None) -> str:
    if not model_id:
        return ""
    key = model_id.replace("0X", "0x").upper().replace("0X", "0x")
    return DONGLE_NAMES.get(key, DONGLE_NAMES.get(model_id, ""))


def model_name(model: dict[str, Any] | None) -> str:
    if not model:
        return "未知型号"
    name = (model.get("name") or "").strip()
    return name or model.get("id", "未知型号")


def dpi_to_value(model: dict[str, Any] | None, dpi: int) -> int:
    if not model:
        raise ProtocolError("没有该型号的 DPI 表，请用 --values 直接指定传感器值")
    for item in model.get("dpi_table", []):
        if int(item.get("dpi", -1)) == dpi:
            return int(item["value"])
    supported = ", ".join(str(x.get("dpi")) for x in model.get("dpi_table", []))
    raise ProtocolError(f"型号 {model_name(model)} 不支持 {dpi} DPI；支持: {supported}")


def value_to_dpi(model: dict[str, Any] | None, value: int) -> int | None:
    if not model:
        return None
    for item in model.get("dpi_table", []):
        if int(item.get("value", -1)) == value:
            return int(item.get("dpi"))
    return None


def values_to_dpi_table(model: dict[str, Any] | None, values: tuple[int, ...]) -> list[int | None]:
    return [value_to_dpi(model, int(v)) for v in values]


