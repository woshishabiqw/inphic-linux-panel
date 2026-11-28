from __future__ import annotations

import errno
import fcntl
import glob
import os
import select
import struct
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

VID = 0x32C2
PID = 0x0027
REPORT_ID = 0x0E
WRITE_LEN = 16
READ_LEN = 32

# The vendor collection in the receiver's report descriptor:
#   06 0f ff 09 01 a1 01 85 0e ...
# A plain prefix search is enough here and much simpler than a full HID
# report-descriptor parser.
VENDOR_COLLECTION = bytes.fromhex("060fff0901a101850e")


@dataclass(frozen=True)
class HidrawInfo:
    path: str
    sysfs: str
    name: str
    vendor: int
    product: int
    interface: str | None = None

    @property
    def exists(self) -> bool:
        return os.path.exists(self.path)

    def __str__(self) -> str:
        return f"{self.path}  {self.vendor:04x}:{self.product:04x}  {self.name}"


def _read_text(path: str) -> str:
    try:
        return Path(path).read_text(errors="replace").strip()
    except OSError:
        return ""


def _parse_hid_id(value: str) -> tuple[int, int] | None:
    # HID_ID=0003:000032C2:00000027
    try:
        _, vid, pid = value.strip().split(":")
        return int(vid, 16), int(pid, 16)
    except (ValueError, TypeError):
        return None


def _interface_name(sysfs: str) -> str | None:
    p = Path(sysfs)
    # .../1-1/1-1:1.2/0003:32C2:0027.000B/hidraw/hidraw4
    for parent in [p, *p.parents]:
        if parent.name.startswith("1-") and ":" in parent.name:
            return parent.name
    return None


def enumerate_hidraw() -> list[HidrawInfo]:
    out: list[HidrawInfo] = []
    for sysfs in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        uevent = _read_text(os.path.join(sysfs, "device", "uevent"))
        if not uevent:
            continue
        vals: dict[str, str] = {}
        for line in uevent.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                vals[k] = v
        ids = _parse_hid_id(vals.get("HID_ID", ""))
        if not ids or ids != (VID, PID):
            continue
        node = os.path.basename(sysfs)
        desc_path = os.path.join(sysfs, "device", "report_descriptor")
        try:
            desc = Path(desc_path).read_bytes()
        except OSError:
            desc = b""
        if VENDOR_COLLECTION not in desc:
            continue
        out.append(
            HidrawInfo(
                path=f"/dev/{node}",
                sysfs=sysfs,
                name=vals.get("HID_NAME", ""),
                vendor=ids[0],
                product=ids[1],
                interface=_interface_name(sysfs),
            )
        )
    return out


def choose_device(path: str | None = None) -> HidrawInfo:
    if path:
        if not os.path.exists(path):
            raise FileNotFoundError(path)
        # Verify by matching the real sysfs node when possible.
        for dev in enumerate_hidraw():
            if dev.path == path:
                return dev
        # Still allow an explicitly supplied path, but warn the caller.
        return HidrawInfo(path=path, sysfs="", name="explicit device", vendor=VID, product=PID)

    devs = enumerate_hidraw()
    if not devs:
        raise RuntimeError(
            "未找到 32c2:0027 的厂商 HID 接口。\n"
            "请确认接收器已插好，并检查 /sys/class/hidraw/ 与 /dev/hidraw*。\n"
            "如果 /sys 中有 hidraw 但 /dev 中没有，需要重新加载 udev 规则。"
        )
    # In practice there is exactly one matching vendor collection.
    return devs[0]


class HidrawTransport:
    """16-byte output / 32-byte input report transport used by this dongle."""

    def __init__(self, path: str):
        self.path = path
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        self._closed = False

    def close(self) -> None:
        if not self._closed:
            os.close(self.fd)
            self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def _drain(self) -> None:
        while True:
            try:
                data = os.read(self.fd, READ_LEN)
            except BlockingIOError:
                return
            except OSError as e:
                if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    return
                raise
            if not data:
                return

    def _write_all(self, data: bytes, timeout: float = 0.3) -> None:
        deadline = time.monotonic() + timeout
        view = memoryview(data)
        while view:
            try:
                n = os.write(self.fd, view)
                view = view[n:]
            except BlockingIOError:
                remain = deadline - time.monotonic()
                if remain <= 0:
                    raise TimeoutError("写入 hidraw 超时")
                _, w, _ = select.select([], [self.fd], [], remain)
                if not w:
                    raise TimeoutError("写入 hidraw 超时")
            except OSError as e:
                if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    continue
                raise

    def _read_report(self, timeout: float = 0.3, size: int = READ_LEN) -> bytes | None:
        deadline = time.monotonic() + timeout
        while True:
            remain = deadline - time.monotonic()
            if remain <= 0:
                return None
            r, _, _ = select.select([self.fd], [], [], remain)
            if not r:
                return None
            try:
                data = os.read(self.fd, size)
            except BlockingIOError:
                continue
            except OSError as e:
                if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    continue
                raise
            if data:
                return data

    def transaction(
        self,
        report: bytes | bytearray,
        *,
        timeout: float = 0.4,
        retries: int = 3,
        match_command: int | None = -1,
    ) -> bytes:
        data = bytearray(report)
        if not data:
            raise ValueError("empty report")
        if data[0] != REPORT_ID:
            data.insert(0, REPORT_ID)
        if len(data) > WRITE_LEN:
            raise ValueError(f"输出报告过长: {len(data)} > {WRITE_LEN}")
        data.extend(b"\x00" * (WRITE_LEN - len(data)))
        expected = data[1] if match_command == -1 else match_command

        last_error: str | None = None
        for _ in range(max(1, retries)):
            self._drain()
            self._write_all(bytes(data))
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                resp = self._read_report(max(0.01, deadline - time.monotonic()))
                if resp is None:
                    break
                if len(resp) >= 2 and resp[0] == REPORT_ID and (expected is None or resp[1] == expected):
                    return bytes(resp)
                # Stale or unrelated report; keep waiting for the expected one.
                last_error = f"收到不匹配的报告: {resp.hex(' ')}"
        label = "任意" if expected is None else f"0x{expected:02x}"
        raise TimeoutError(
            f"设备没有响应命令 {label}（已重试 {retries} 次）"
            + (f": {last_error}" if last_error else "")
        )

    def read_raw(self, timeout: float = 1.0) -> bytes | None:
        return self._read_report(timeout)


# HIDIOCGRAWINFO is available if a caller wants to inspect the kernel view.
# It is not needed for normal operation; kept as a small diagnostic helper.
def hidraw_info_ioctl(path: str) -> tuple[int, int, int] | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        # struct hidraw_devinfo: __u32 bustype; __s16 vendor; __s16 product
        buf = bytearray(8)
        # _IOR('H', 0x01, struct hidraw_devinfo)
        req = 0x80084801
        fcntl.ioctl(fd, req, buf, True)
        bustype, vendor, product = struct.unpack("<Ihh", buf)
        return bustype, vendor, product
    except OSError:
        return None
    finally:
        os.close(fd)
