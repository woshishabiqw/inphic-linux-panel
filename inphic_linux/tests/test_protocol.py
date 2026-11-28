import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from inphic_linux import protocol as P


class ProtocolTests(unittest.TestCase):
    def test_model_info_parse(self):
        resp = bytearray(32)
        resp[0:2] = b"\x0e\x21"
        resp[14:18] = (0x00710407).to_bytes(4, "big")
        resp[18:20] = (0xE202).to_bytes(2, "big")
        mi = P.parse_model_info(bytes(resp))
        self.assertEqual(mi.model_id, "0x00710407")
        self.assertEqual(mi.firmware, 0xE202)

    def test_dpi_state_parse(self):
        resp = bytearray(32)
        resp[0:2] = b"\x0e\x62"
        resp[2] = 8
        resp[3:11] = bytes([8, 16, 24, 32, 48, 128, 0, 0])
        resp[11] = 3
        st = P.parse_dpi_state(bytes(resp))
        self.assertEqual(st.current_value, 8)
        self.assertEqual(st.profile_index, 3)
        self.assertEqual(st.values[:6], (8, 16, 24, 32, 48, 128))

    def test_mouse_device_info_parse(self):
        resp = bytes.fromhex(
            "0e 60 00 00 d1 d2 d2 d2 44 00 01 04 12 12 41 00 "
            "00 00 00 00 00 00 00 02 01 20 e1 07 d3 37 8a 81"
        )
        info = P.parse_mouse_device_info(resp)
        self.assertEqual(info.mode, 0)
        self.assertEqual(info.dpi_levels, (1, 2, 2, 2))
        self.assertEqual(info.usb_rates, (1000, 1000, 1000, 1000))
        self.assertEqual(info.wl_rates, (250, 250, 250, 250))
        self.assertEqual(info.advance["WLPrimarySleep"], 2)
        self.assertEqual(info.advance["WLDeepSleep"], 1)
        self.assertEqual(info.advance["BLEPrimarySleep"], 2)
        self.assertEqual(info.advance["BLEDeepSleep"], 1)
        self.assertEqual(info.advance["SilentAltitude"], 1)
        self.assertFalse(info.advance["LineCorrect"])
        st = P.DpiState(0x10, (16, 32, 48), 0, info.dpi_levels, info.mode)
        self.assertEqual(st.active_level, 1)

    def test_rate_packet(self):
        pkt = P.packet_set_report_rate([1000] * 4, [1000] * 4)
        self.assertEqual(bytes(pkt), bytes.fromhex("0e6000f0f0f0f0f0"))

    def test_advance_packet(self):
        pkt = P.packet_set_advance({
            "WLDeepSleep": 1, "WLPrimarySleep": 2,
            "BLEDeepSleep": 1, "BLEPrimarySleep": 2,
            "SilentAltitude": 1,
        })
        self.assertEqual(bytes(pkt), bytes.fromhex("0e604000000000000000000012120100"))

    def test_advance_flags_line_correct(self):
        pkt = P.packet_set_advance({
            "WLPrimarySleep": 2, "WLDeepSleep": 1,
            "BLEPrimarySleep": 2, "BLEDeepSleep": 1,
            "SilentAltitude": 1,
            "UltraLowDelay": True, "UltraLowPower": True,
            "RippleControl": True, "MoveWakeUp": True,
            "LineCorrect": True,
        })
        self.assertEqual(bytes(pkt), bytes.fromhex("0e60400000000000000000001212f101"))

    def test_set_dpi_padding(self):
        pkt = P.packet_set_dpi_values([8, 16, 24, 32, 48, 128])
        self.assertEqual(bytes(pkt), bytes.fromhex("0e6280081018203080ffff"))

    def test_flash_read_packet(self):
        pkt = P.packet_read_mouse_flash(0x0C00, 27)
        self.assertEqual(bytes(pkt), bytes.fromhex("0e52000c1b"))

    def test_flash_erase_packet(self):
        pkt = P.packet_erase_mouse_flash(12)
        self.assertEqual(bytes(pkt), bytes.fromhex("0e530cf355aa"))

    def test_flash_fifo_and_commit_packets(self):
        fifo = P.packet_write_mouse_fifo(0, bytes.fromhex("01020304"))
        self.assertEqual(bytes(fifo), bytes.fromhex("0e51000401020304"))
        commit = P.packet_commit_mouse_flash(0x0C10, 4, 0xBEEF)
        self.assertEqual(bytes(commit), bytes.fromhex("0e50100c04a5efbe"))

    def test_model_data(self):
        m = P.load_models()["0x00710407"]
        self.assertEqual(m["name"], "IN6 V4")
        self.assertEqual(P.dpi_to_value(m, 12800), 128)
        self.assertEqual(P.value_to_dpi(m, 128), 12800)


if __name__ == "__main__":
    unittest.main()
