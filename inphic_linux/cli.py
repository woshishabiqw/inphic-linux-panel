from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any, Iterable

from . import __version__
from .autostart import AutostartManager
from . import bindings as BM
from . import protocol as P
from .hidraw import HidrawInfo, HidrawTransport, choose_device, enumerate_hidraw

MODELS = P.load_models()


def eprint(*args: Any) -> None:
    print(*args, file=sys.stderr)


def hexdump(data: bytes) -> str:
    return " ".join(f"{b:02x}" for b in data)


def open_transport(args: argparse.Namespace) -> tuple[HidrawInfo, HidrawTransport]:
    try:
        info = choose_device(args.device)
    except RuntimeError as e:
        raise SystemExit(str(e))
    try:
        transport = HidrawTransport(info.path)
    except PermissionError:
        raise SystemExit(
            f"没有权限打开 {info.path}。\n"
            "请安装 udev 规则（见 README），或临时用：\n"
            f"  sudo chmod a+rw {info.path}"
        )
    except FileNotFoundError:
        raise SystemExit(
            f"设备节点 {info.path} 不存在。\n"
            "接收器已在 sysfs 中识别，但 /dev/hidraw* 没生成；请重新插拔或重新加载 udev。"
        )
    return info, transport


def query_model_info(tr: HidrawTransport) -> tuple[P.ModelInfo, bytes]:
    # 0x61 returns the actual mouse model.  0x21 returns the receiver/dongle
    # model (for this receiver: BYKC 6239), so the mouse must be queried first.
    last_error: Exception | None = None
    for _ in range(2):
        try:
            resp = tr.transaction(P.packet_get_mouse_model_info(), timeout=0.5, retries=3)
            return P.parse_model_info(resp), resp
        except TimeoutError as e:
            last_error = e
            # A mouse that just woke from sleep can miss the first request.
            try:
                tr.transaction(P.packet_get_mouse_device_info(0, 0), timeout=0.35, retries=1)
            except Exception:
                pass
    try:
        resp = tr.transaction(P.packet_get_model_info(), timeout=0.5, retries=3)
        mi = P.parse_model_info(resp)
        if mi.model_id in P.DONGLE_NAMES:
            raise TimeoutError("鼠标本体未响应，请移动鼠标或重新开关鼠标后重试")
        return mi, resp
    except TimeoutError:
        if last_error:
            raise TimeoutError(f"鼠标本体未响应：{last_error}") from last_error
        raise


def query_dongle_info(tr: HidrawTransport) -> tuple[P.ModelInfo, bytes]:
    resp = tr.transaction(P.packet_get_model_info(), timeout=0.4, retries=2)
    return P.parse_model_info(resp), resp


def query_dpi(tr: HidrawTransport, profile: int = 0) -> tuple[P.DpiState, bytes]:
    resp = tr.transaction(P.packet_get_dpi_info(profile), timeout=0.5, retries=3)
    return P.parse_dpi_state(resp), resp


def with_active_level(tr: HidrawTransport, state: P.DpiState) -> P.DpiState:
    """Augment 0x62 output with the active DPILevel from 0x60.

    The byte at offset 2 of 0x62 is SensorID, not the current DPI.  The
    current level lives in CMD_GetMouseDeviceInfo (0x60), in DPILevels[Mode].
    """
    try:
        md = query_mouse_device(tr)
        info = P.parse_mouse_device_info(md)
        level = info.dpi_levels[info.mode] if info.mode < len(info.dpi_levels) else None
        current = state.current_value
        if level is not None and 0 <= level < len(state.values) and state.values[level] != 0xFF:
            current = state.values[level]
        return P.DpiState(current, state.values, state.profile_index, info.dpi_levels, info.mode)
    except Exception:
        return state


def query_mouse_device(tr: HidrawTransport, profile: int = 0) -> bytes:
    return tr.transaction(P.packet_get_mouse_device_info(profile, 0), timeout=0.5, retries=3)


def model_for(model_id: str | None) -> dict[str, Any] | None:
    if not model_id:
        return None
    key = model_id.replace("0X", "0x").upper().replace("0X", "0x")
    return MODELS.get(model_id) or MODELS.get(key)


def model_choices() -> str:
    rows = []
    for mid, m in sorted(MODELS.items()):
        rows.append(f"{mid}  {P.model_name(m)}")
    return "\n".join(rows)


def cmd_doctor(args: argparse.Namespace) -> int:
    devs = enumerate_hidraw()
    print(f"INPHIC Linux  {__version__}")
    print(f"looking for: {P.VID:04x}:{P.PID:04x}, usage page 0xff0f, report id 0x0e")
    if not devs:
        print("未找到匹配的厂商 HID 接口。")
        print("sysfs 中现有的 hidraw：")
        for p in sorted(__import__("glob").glob("/sys/class/hidraw/hidraw*")):
            print(" ", p)
        return 1
    missing = 0
    for d in devs:
        print("找到:", d)
        try:
            st = os.stat(d.path)
            rw = os.access(d.path, os.R_OK | os.W_OK)
            print(f"  node: {oct(st.st_mode)} uid={st.st_uid} gid={st.st_gid} rw={rw}")
            if not rw:
                missing += 1
        except OSError as e:
            print(f"  node: 不存在/不可访问 ({e})")
            missing += 1
        print(f"  sysfs: {d.sysfs}")
        try:
            desc = open(os.path.join(d.sysfs, "device", "report_descriptor"), "rb").read()
            print("  report descriptor:", hexdump(desc))
        except OSError:
            pass
    return 1 if missing else 0


def cmd_models(args: argparse.Namespace) -> int:
    if args.json:
        print(json.dumps(MODELS, ensure_ascii=False, indent=2))
        return 0
    for mid, m in sorted(MODELS.items()):
        name = P.model_name(m)
        extra = []
        if m.get("sensor"):
            extra.append(m["sensor"])
        if m.get("default_profile", {}).get("dpis"):
            extra.append(f"{len(m['default_profile']['dpis'])} DPI 档")
        print(f"{mid}  {name:16s}  {' / '.join(extra)}")
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    if args.dry_run:
        print("info 是只读命令，--dry-run 不适用")
        return 0
    info, tr = open_transport(args)
    out: dict[str, Any] = {"device": info.path, "name": info.name, "vendor": f"{info.vendor:04x}", "product": f"{info.product:04x}"}
    try:
        mi, model_resp = query_model_info(tr)
        out["model_id"] = mi.model_id
        out["firmware"] = f"0x{mi.firmware:04X}"
        model = model_for(mi.model_id)
        out["model_name"] = P.model_name(model) if model else ""
        if args.raw:
            out["model_response"] = hexdump(model_resp)
        try:
            dmi, dongle_resp = query_dongle_info(tr)
            out["receiver_model_id"] = dmi.model_id
            out["receiver_firmware"] = f"0x{dmi.firmware:04X}"
            out["receiver_name"] = P.dongle_name(dmi.model_id)
            if args.raw:
                out["receiver_response"] = hexdump(dongle_resp)
        except TimeoutError as e:
            out["receiver_error"] = str(e)
        try:
            state, dpi_resp = query_dpi(tr)
            state = with_active_level(tr, state)
            out["dpi_values"] = list(state.values)
            out["dpi_current_value"] = state.current_value
            out["dpi_profile_index"] = state.profile_index
            if model:
                out["dpi"] = P.values_to_dpi_table(model, state.values)
                out["dpi_current"] = P.value_to_dpi(model, state.current_value)
            if args.raw:
                out["dpi_response"] = hexdump(dpi_resp)
        except TimeoutError as e:
            out["dpi_error"] = str(e)
        try:
            md = query_mouse_device(tr)
            usb, wl = P.parse_report_rates(md)
            if usb:
                out["usb_report_rates"] = usb
            if wl:
                out["wireless_report_rates"] = wl
            if args.raw:
                out["mouse_device_response"] = hexdump(md)
        except TimeoutError as e:
            out["mouse_device_error"] = str(e)
    finally:
        tr.close()

    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    print(f"设备: {info.path}  ({info.name})")
    print(f"ID: {info.vendor:04x}:{info.product:04x}")
    print(f"鼠标: {out.get('model_id', '?')}  {out.get('model_name', '')}")
    print(f"固件: {out.get('firmware', '?')}")
    if out.get("receiver_model_id"):
        print(f"接收器: {out['receiver_model_id']}  {out.get('receiver_name', '')}  固件 {out.get('receiver_firmware', '?')}")
    if "dpi_values" in out:
        vals = out["dpi_values"]
        model = model_for(out.get("model_id"))
        pretty = []
        for v in vals:
            d = P.value_to_dpi(model, int(v)) if model else None
            pretty.append(f"{d}" if d is not None else f"0x{v:02x}")
        cur = out.get("dpi_current")
        cur_txt = f"  (当前 {cur} DPI)" if cur is not None else ""
        print(f"DPI: {', '.join(pretty)}{cur_txt}")
    if "usb_report_rates" in out:
        print(f"USB 轮询: {out['usb_report_rates']}")
    if "wireless_report_rates" in out:
        print(f"无线轮询: {out['wireless_report_rates']}")
    if out.get("dpi_error"):
        print(f"DPI 查询失败: {out['dpi_error']}")
    if out.get("mouse_device_error"):
        print(f"设备状态查询失败: {out['mouse_device_error']}")
    if model := model_for(out.get("model_id")):
        if model.get("warning"):
            print(f"注意: {model['warning']}")
    return 0


def _dry_or_send(tr: HidrawTransport | None, packet: bytearray, args: argparse.Namespace) -> bytes | None:
    if args.dry_run:
        print(f"report: {hexdump(bytes(packet))}")
        print(f"padded: {hexdump(bytes(packet) + bytes(max(0, 16 - len(packet))))}")
        return None
    assert tr is not None
    return tr.transaction(packet, timeout=0.8, retries=3)


def _need_model(tr: HidrawTransport, args: argparse.Namespace) -> tuple[P.ModelInfo | None, dict[str, Any] | None]:
    if args.model:
        model = model_for(args.model)
        if not model:
            raise SystemExit(f"未知型号 {args.model}\n可用型号:\n{model_choices()}")
        return None, model
    try:
        mi, _ = query_model_info(tr)
    except TimeoutError as e:
        raise SystemExit(f"无法读取型号: {e}")
    model = model_for(mi.model_id)
    return mi, model


def cmd_dpi_get(args: argparse.Namespace) -> int:
    if args.dry_run:
        print("dpi-get 是只读命令，--dry-run 不适用")
        return 0
    _, tr = open_transport(args)
    try:
        state, resp = query_dpi(tr, args.profile)
        state = with_active_level(tr, state)
    finally:
        tr.close()
    model = model_for(args.model) if args.model else None
    result = {
        "values": list(state.values),
        "current_value": state.current_value,
        "profile_index": state.profile_index,
    }
    if model:
        result["dpi"] = P.values_to_dpi_table(model, state.values)
        result["current_dpi"] = P.value_to_dpi(model, state.current_value)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        cur = result.get("current_dpi")
        print("values:", hexdump(bytes(state.values)), "current:", f"{cur} DPI" if cur else hex(state.current_value), "level:", (state.active_level + 1) if state.active_level is not None else "?")
        if model:
            print("dpi:", ", ".join(str(x) if x is not None else "?" for x in result["dpi"]))
    if args.raw:
        print("raw:", resp.hex(" "))
    return 0


def cmd_dpi_set(args: argparse.Namespace) -> int:
    info = None
    tr = None
    if not args.dry_run:
        info, tr = open_transport(args)
    try:
        if args.dry_run:
            mi = None
            model = model_for(args.model) if args.model else None
        else:
            mi, model = _need_model(tr, args)
        if args.values:
            try:
                vals = [int(x, 0) for x in args.values.split(",") if x.strip()]
            except ValueError:
                raise SystemExit("--values 格式应为 8,16,24,...")
            if not 1 <= len(vals) <= 8:
                raise SystemExit("--values 需要 1..8 个值")
            source = "raw"
        else:
            if not args.dpi:
                raise SystemExit("请给出 DPI 列表，例如 `set-dpi 800 1600 2400 3200`，或用 --values")
            if not model:
                raise SystemExit("未识别型号，无法把 DPI 转成传感器值；请用 --values")
            vals = [P.dpi_to_value(model, int(x)) for x in args.dpi]
            source = "dpi"
        packet = P.packet_set_dpi_values(vals)
        resp = _dry_or_send(tr, packet, args)
        print(f"型号: {mi.model_id if mi else args.model or '?'}  {P.model_name(model) if model else ''}")
        print(f"写入传感器值({source}): {', '.join(hex(v) for v in vals)}")
        print(f"packet: {hexdump(bytes(packet))}")
        if resp is not None:
            print(f"响应: {resp.hex(' ')}")
            try:
                state = P.parse_dpi_state(resp)
            except Exception:
                state, _ = query_dpi(tr)
            got = P.values_to_dpi_table(model, state.values)
            print("回读: " + ", ".join(str(x) if x is not None else f"0x{v:02x}" for x, v in zip(got, state.values)))
            print(f"当前: {P.value_to_dpi(model, state.current_value) or hex(state.current_value)}  profile: {state.profile_index}")
    finally:
        if tr is not None:
            tr.close()
    return 0


def parse_rate_list(value: str | None, default: int = 1000) -> list[int]:
    if not value:
        return [default] * 4
    parts = [x.strip() for x in value.split(",") if x.strip()]
    if len(parts) == 1:
        parts *= 4
    if len(parts) != 4:
        raise SystemExit("轮询率需要 1 个或 4 个值，例如 1000 或 1000,1000,1000,1000")
    rates = []
    for p in parts:
        v = int(p)
        if v not in P.RATE_TO_WIRE:
            raise SystemExit(f"不支持的轮询率 {v}; 支持 {sorted(P.RATE_TO_WIRE)}")
        rates.append(v)
    return rates


def cmd_rate_set(args: argparse.Namespace) -> int:
    if args.rate is not None and (args.usb or args.wireless or args.usb_wire or args.wl_wire):
        raise SystemExit("--rate 不能和 --usb/--wireless/--usb-wire/--wl-wire 同时使用")
    info = None
    tr = None
    if not args.dry_run:
        info, tr = open_transport(args)
    try:
        model = model_for(args.model) if args.model else None
        default = 1000
        usb_raw = getattr(args, "usb_wire", None)
        wl_raw = getattr(args, "wl_wire", None)
        if usb_raw or wl_raw:
            def parse_wire(s: str | None) -> list[int]:
                if not s:
                    return [3] * 4
                vals = [int(x.strip(), 0) for x in s.split(",") if x.strip()]
                if len(vals) == 1:
                    vals *= 4
                if len(vals) != 4 or any(not 0 <= x <= 3 for x in vals):
                    raise SystemExit("--usb-wire/--wl-wire 需要 1 个或 4 个 0..3 的值")
                return vals
            usb_wire, wl_wire = parse_wire(usb_raw), parse_wire(wl_raw)
            # packet_set_report_rate takes human rates; map wire->human
            usb = [P.WIRE_TO_RATE[x] for x in usb_wire]
            wl = [P.WIRE_TO_RATE[x] for x in wl_wire]
        else:
            if args.rate is not None:
                usb = wl = parse_rate_list(str(args.rate), default)
            else:
                usb = parse_rate_list(args.usb, default)
                wl = parse_rate_list(args.wireless, default)
        packet = P.packet_set_report_rate(usb, wl)
        resp = _dry_or_send(tr, packet, args)
        print(f"USB 轮询率: {usb}")
        print(f"无线轮询率: {wl}")
        print(f"packet: {hexdump(bytes(packet))}")
        if resp is not None:
            print(f"响应: {resp.hex(' ')}")
    finally:
        if tr is not None:
            tr.close()
    return 0


def cmd_levels_set(args: argparse.Namespace) -> int:
    info = None
    tr = None
    if not args.dry_run:
        info, tr = open_transport(args)
    try:
        levels = [int(x) for x in args.levels.split(",") if x.strip()]
        if len(levels) != 4 or any(not 1 <= x <= 8 for x in levels):
            raise SystemExit("--levels 需要 4 个 1..8 的档位，例如 1,2,3,4")
        packet = P.packet_set_dpi_levels([x - 1 for x in levels])
        resp = _dry_or_send(tr, packet, args)
        print(f"档位: {levels}")
        print(f"packet: {hexdump(bytes(packet))}")
        if resp is not None:
            print(f"响应: {resp.hex(' ')}")
    finally:
        if tr is not None:
            tr.close()
    return 0


def cmd_advance_set(args: argparse.Namespace) -> int:
    info = None
    tr = None
    if not args.dry_run:
        info, tr = open_transport(args)
    try:
        model = model_for(args.model) if args.model else None
        if not args.dry_run and model is None:
            _, model = _need_model(tr, args)
        default = (model or {}).get("default_profile", {}).get("advance", {})
        adv = dict(default)
        for key, value in (
            ("WLDeepSleep", args.wl_deep_sleep),
            ("WLPrimarySleep", args.wl_primary_sleep),
            ("BLEDeepSleep", args.ble_deep_sleep),
            ("BLEPrimarySleep", args.ble_primary_sleep),
            ("SilentAltitude", args.silent_altitude),
        ):
            if value is not None:
                adv[key] = value
        for key, value in (
            ("UltraLowDelay", args.ultra_low_delay),
            ("UltraLowPower", args.ultra_low_power),
            ("RippleControl", args.ripple_control),
            ("MoveWakeUp", args.move_wakeup),
            ("LineCorrect", args.line_correct),
        ):
            if value is not None:
                adv[key] = value
        packet = P.packet_set_advance(adv)
        resp = _dry_or_send(tr, packet, args)
        print("Advance:", adv)
        print(f"packet: {hexdump(bytes(packet))}")
        if resp is not None:
            print(f"响应: {resp.hex(' ')}")
            try:
                print("回读:", P.parse_mouse_device_info(resp).advance)
            except Exception as e:
                print(f"回读失败: {e}")
    finally:
        if tr is not None:
            tr.close()
    return 0


def cmd_raw(args: argparse.Namespace) -> int:
    raw = args.data.replace(" ", "").replace(":", "")
    try:
        packet = bytearray.fromhex(raw)
    except ValueError:
        raise SystemExit("--data 需要十六进制，例如 0e2100")
    if packet and packet[0] != P.REPORT_ID:
        packet.insert(0, P.REPORT_ID)
    if args.dry_run:
        print("report:", hexdump(bytes(packet)))
        return 0
    _, tr = open_transport(args)
    try:
        resp = tr.transaction(
            packet,
            timeout=args.timeout,
            retries=1,
            match_command=None if args.any else (packet[1] if len(packet) > 1 else -1),
        )
        print(resp.hex(" "))
    finally:
        tr.close()
    return 0


def cmd_monitor(args: argparse.Namespace) -> int:
    if args.dry_run:
        print("monitor 是只读命令，--dry-run 不适用")
        return 0
    _, tr = open_transport(args)
    end = time.monotonic() + args.seconds if args.seconds else None
    try:
        while end is None or time.monotonic() < end:
            data = tr.read_raw(timeout=0.2)
            if data:
                print(f"{time.strftime('%H:%M:%S')}  {data.hex(' ')}", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        tr.close()
    return 0


def cmd_reset(args: argparse.Namespace) -> int:
    if not args.yes:
        raise SystemExit("这是一个危险操作；如果确定要重置，请加 --yes")
    tr = None
    if not args.dry_run:
        _, tr = open_transport(args)
    try:
        resp = _dry_or_send(tr, P.packet_reset(), args)
        print(f"packet: {hexdump(bytes(P.packet_reset()))}")
        if resp is not None:
            print(f"响应: {resp.hex(' ')}")
    finally:
        if tr is not None:
            tr.close()
    return 0


def _current_mode(tr: HidrawTransport) -> int:
    resp = query_mouse_device(tr)
    return int(P.parse_mouse_device_info(resp).mode)


def _binding_rows(values: list[int]) -> list[dict[str, Any]]:
    hotspots = {spot.location_code: spot for spot in BM.KEYMAP}
    rows: list[dict[str, Any]] = []
    for index, value in enumerate(values):
        spot = hotspots.get(index)
        rows.append({
            "slot": index,
            "key": spot.label_zh if spot else "",
            "key_en": spot.label_en if spot else "",
            "value": f"0x{value:04X}",
            "label": BM.value_label(value),
        })
    return rows


def cmd_buttons_get(args: argparse.Namespace) -> int:
    _, tr = open_transport(args)
    try:
        mode = int(args.mode) if args.mode is not None else _current_mode(tr)
        values = BM.BindingFlashIO(tr).read_bindings(mode)
    finally:
        tr.close()
    rows = _binding_rows(values)
    if args.json:
        print(json.dumps({"mode": mode, "bindings": rows}, ensure_ascii=False, indent=2))
    else:
        print(f"配置层: {mode + 1} (mode {mode})")
        for row in rows:
            key = row["key"] or f"slot {row['slot'] + 1}"
            print(f"  {row['slot']:>2}  {key:<8}  {row['value']}  {row['label']}")
    return 0


def cmd_buttons_set(args: argparse.Namespace) -> int:
    updates: dict[int, int] = {}
    if args.bindings:
        for part in args.bindings.split(","):
            part = part.strip()
            if not part:
                continue
            if "=" not in part:
                raise SystemExit("--bindings 格式应为 3=0x50B6,4=0x50B5")
            slot_text, value_text = part.split("=", 1)
            updates[int(slot_text, 0)] = int(value_text, 0)
    if args.slot is not None or args.value is not None:
        if args.slot is None or args.value is None:
            raise SystemExit("--slot 与 --value 必须同时给出")
        updates[int(args.slot)] = int(args.value, 0)
    if not updates:
        raise SystemExit("请用 --slot/--value 或 --bindings 指定至少一个映射")

    if args.dry_run:
        mode = int(args.mode or 0)
        values = BM.default_values()
        for slot, value in updates.items():
            if not 0 <= slot < BM.KEY_ENTRY_COUNT:
                raise SystemExit(f"slot 必须在 0..{BM.KEY_ENTRY_COUNT - 1}")
            values[slot] = value
        BM.validate_values(values)
        print(f"dry-run: mode {mode}")
        for row in _binding_rows(values):
            if row["slot"] in updates:
                print(f"  {row['slot']}: {row['value']}  {row['label']}")
        return 0

    if not args.yes:
        raise SystemExit("按键绑定会写入鼠标 Flash；确认后请加 --yes")
    _, tr = open_transport(args)
    try:
        mode = int(args.mode) if args.mode is not None else _current_mode(tr)
        io = BM.BindingFlashIO(tr)
        values = io.read_bindings(mode)
        for slot, value in updates.items():
            if not 0 <= slot < BM.KEY_ENTRY_COUNT:
                raise SystemExit(f"slot 必须在 0..{BM.KEY_ENTRY_COUNT - 1}")
            if not 0 <= value <= 0xFFFF:
                raise SystemExit(f"slot {slot} 的值超出 0..0xffff")
            values[slot] = value
        values, backup = io.write_bindings(mode, values)
        try:
            query_mouse_device(tr)
        except Exception:
            pass
    finally:
        tr.close()
    print(f"已写入配置层 {mode + 1}；备份: {backup}")
    for row in _binding_rows(values):
        if row["slot"] in updates:
            print(f"  {row['slot']}: {row['value']}  {row['label']}")
    return 0


def cmd_buttons_backup(args: argparse.Namespace) -> int:
    _, tr = open_transport(args)
    try:
        data = BM.BindingFlashIO(tr).read_flash(0, 0x1000)
    finally:
        tr.close()
    if args.output:
        path = os.path.abspath(args.output)
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    else:
        mode = int(args.mode or 0)
        path = str(BM.BindingBackupStore().save(mode, data))
    print(f"按键 Flash 备份: {path}  ({len(data)} bytes)")
    return 0


def cmd_autostart(args: argparse.Namespace) -> int:
    manager = AutostartManager()
    if args.action == "status":
        state = "开启" if manager.is_enabled() else "关闭"
        print(f"开机自启动: {state}")
        print(f"配置: {manager.path}")
        return 0
    manager.set_enabled(args.action == "on")
    state = "开启" if args.action == "on" else "关闭"
    print(f"已{state}开机自启动")
    print(f"配置: {manager.path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="inphic-linux",
        description="INPHIC V2 / YU 鼠标 Linux 原生配置工具（通过 hidraw 厂商接口）",
    )
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--device", help="指定 /dev/hidrawN（默认自动匹配 32c2:0027 的 0xff0f 接口）")
    p.add_argument("--dry-run", action="store_true", help="只打印要发送的报告，不打开设备")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--device", default=argparse.SUPPRESS, help="指定 /dev/hidrawN")
    common.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS, help="只打印报告，不打开设备")
    sub = p.add_subparsers(dest="cmd", required=True)

    x = sub.add_parser("doctor", parents=[common], help="检查设备节点、权限和报告描述符")
    x.set_defaults(func=cmd_doctor)

    x = sub.add_parser("models", parents=[common], help="列出安装包内支持的型号")
    x.add_argument("--json", action="store_true")
    x.set_defaults(func=cmd_models)

    x = sub.add_parser("info", parents=[common], help="读取型号、固件和当前 DPI")
    x.add_argument("--raw", action="store_true")
    x.add_argument("--json", action="store_true")
    x.set_defaults(func=cmd_info)

    x = sub.add_parser("dpi-get", parents=[common], help="读取当前 DPI 档位")
    x.add_argument("--model", help="型号 ID，例如 0x00710407")
    x.add_argument("--profile", type=int, default=0)
    x.add_argument("--json", action="store_true")
    x.add_argument("--raw", action="store_true")
    x.set_defaults(func=cmd_dpi_get)

    x = sub.add_parser("set-dpi", parents=[common], help="写入 DPI 档位传感器值")
    x.add_argument("dpi", nargs="*", type=int, help="实际 DPI，例如 800 1600 2400 3200")
    x.add_argument("--model", help="型号 ID（默认从设备读取）")
    x.add_argument("--values", help="直接给 1..8 个传感器值，例如 8,16,24,32")
    x.set_defaults(func=cmd_dpi_set)

    x = sub.add_parser("set-rate", parents=[common], help="设置 USB/无线轮询率")
    x.add_argument("--rate", type=int, help="同时设置 USB 和无线，例如 1000")
    x.add_argument("--usb", help="USB 轮询率，1 个或 4 个值")
    x.add_argument("--wireless", help="无线轮询率，1 个或 4 个值")
    x.add_argument("--usb-wire", help="直接写 0..3 的 USB 原始值")
    x.add_argument("--wl-wire", help="直接写 0..3 的无线原始值")
    x.add_argument("--model", help="型号 ID（默认从设备读取）")
    x.set_defaults(func=cmd_rate_set)

    x = sub.add_parser("set-levels", parents=[common], help="设置 4 个可切换 DPI 档位")
    x.add_argument("--levels", required=True, help="4 个 1..8 档位，例如 1,2,3,4")
    x.set_defaults(func=cmd_levels_set)

    x = sub.add_parser("set-advance", parents=[common], help="设置高级选项（休眠/低延迟等）")
    x.add_argument("--wl-deep-sleep", type=int)
    x.add_argument("--wl-primary-sleep", type=int)
    x.add_argument("--ble-deep-sleep", type=int)
    x.add_argument("--ble-primary-sleep", type=int)
    x.add_argument("--silent-altitude", type=int)
    x.add_argument("--ultra-low-delay", action=argparse.BooleanOptionalAction, default=None)
    x.add_argument("--ultra-low-power", action=argparse.BooleanOptionalAction, default=None)
    x.add_argument("--ripple-control", action=argparse.BooleanOptionalAction, default=None)
    x.add_argument("--move-wakeup", action=argparse.BooleanOptionalAction, default=None)
    x.add_argument("--line-correct", action=argparse.BooleanOptionalAction, default=None)
    x.add_argument("--model", help="型号 ID（默认从设备读取）")
    x.set_defaults(func=cmd_advance_set)

    x = sub.add_parser("buttons-get", parents=[common], help="读取鼠标按键绑定")
    x.add_argument("--mode", type=int, help="配置层 0..3（默认读取当前层）")
    x.add_argument("--json", action="store_true")
    x.set_defaults(func=cmd_buttons_get)

    x = sub.add_parser("buttons-set", parents=[common], help="写入鼠标按键绑定（自动备份/校验/回滚）")
    x.add_argument("--mode", type=int, help="配置层 0..3（默认使用当前层）")
    x.add_argument("--slot", type=int, help="按键槽位，例如侧键前进=4")
    x.add_argument("--value", help="原版 16 位值，例如后退 0x4188")
    x.add_argument("--bindings", help="多个映射，例如 3=0x50B6,4=0x50B5")
    x.add_argument("--yes", action="store_true", help="确认写入 Flash")
    x.set_defaults(func=cmd_buttons_set)

    x = sub.add_parser("buttons-backup", parents=[common], help="备份 4 KB 按键/宏配置 Flash")
    x.add_argument("--mode", type=int, default=0)
    x.add_argument("--output", help="输出文件；省略时保存到内置备份目录")
    x.set_defaults(func=cmd_buttons_backup)

    x = sub.add_parser("autostart", help="管理登录桌面时自动启动控制面板")
    x.add_argument("action", choices=["on", "off", "status"])
    x.set_defaults(func=cmd_autostart)

    x = sub.add_parser("raw", parents=[common], help="发送一条原始 16 字节报告并打印响应")
    x.add_argument("data", help="十六进制，例如 0e2100")
    x.add_argument("--timeout", type=float, default=0.5)
    x.add_argument("--any", action="store_true", help="接受任意命令字的响应")
    x.set_defaults(func=cmd_raw)

    x = sub.add_parser("monitor", parents=[common], help="持续打印输入报告")
    x.add_argument("--seconds", type=float, default=0)
    x.set_defaults(func=cmd_monitor)

    x = sub.add_parser("reset", parents=[common], help="发送鼠标重置/保存命令")
    x.add_argument("--yes", action="store_true")
    x.set_defaults(func=cmd_reset)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except P.ProtocolError as e:
        eprint(f"协议错误: {e}")
        return 2
    except ValueError as e:
        eprint(f"参数错误: {e}")
        return 2
    except TimeoutError as e:
        eprint(f"超时: {e}")
        return 3
    except PermissionError as e:
        eprint(f"权限错误: {e}")
        return 4
    except OSError as e:
        eprint(f"设备错误: {e}")
        return 5
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
