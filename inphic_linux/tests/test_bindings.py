import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from inphic_linux import bindings as B


class BindingTests(unittest.TestCase):
    class FakeTransport:
        def __init__(self):
            self.packets = []

        def transaction(self, packet, **kwargs):
            self.packets.append(bytes(packet))
            return bytes([0x0E, 0x60, 0, 0]) + b"\x00" * 28

    def real_layer0(self):
        return bytes.fromhex(
            "81 41 82 41 84 41 2f 20 12 20 ff ff ff ff 01 48 01 42 ff 42 "
            "ff ff ff ff ff ff ff ff ff ff 00 16"
        ) + b"\xff" * (0x100 - 32)

    def test_parse_real_layer(self):
        values = B.parse_layer_bank(self.real_layer0(), 0)
        self.assertEqual(values[:5], [0x4181, 0x4182, 0x4184, 0x202F, 0x2012])
        self.assertEqual(values[7:10], [0x4801, 0x4201, 0x42FF])

    def test_update_and_checksum(self):
        original = self.real_layer0()
        values = B.default_values()
        values[3] = 0x50B6
        changed = B.apply_values_to_bank(original, 0, values)
        self.assertEqual(B.parse_layer_bank(changed, 0), values)
        self.assertEqual(changed[30], 0)
        self.assertEqual(changed[31], B.layer_checksum8(changed[:31]))

    def test_keyboard_encoding_matches_original(self):
        copy = B.make_keyboard_option(0x06, ["ctrl"])
        self.assertEqual(copy.value, 0x3106)
        self.assertEqual(B.decode_keyboard_value(copy.value), "Ctrl+C")
        self.assertEqual(B.value_label(0x311B), "剪切")

    def test_shift_is_not_decoded_as_ctrl(self):
        shift_a = B.make_keyboard_option(0x04, ["shift"])
        self.assertEqual(B.decode_keyboard_value(shift_a.value), "Shift+A")

    def test_left_click_must_remain(self):
        values = [0xFFFF] * 12
        with self.assertRaises(ValueError):
            B.validate_values(values)
        with self.assertRaises(ValueError):
            B.apply_values_to_bank(self.real_layer0(), 0, values)

    def test_known_value_labels(self):
        self.assertEqual(B.value_label(0x4188), "后退")
        self.assertEqual(B.value_label(0x4802), "DPI 循环")
        self.assertEqual(B.value_label(0x1234), "0x1234")

    def test_checksum16(self):
        self.assertEqual(B.checksum16(bytes.fromhex("01 00 02 00")), 0xFA24)
        self.assertEqual(B.checksum16(bytes.fromhex("81 41 82 41")), 0x7D24)

    def test_backup_store(self):
        with tempfile.TemporaryDirectory() as d:
            store = B.BindingBackupStore(d)
            path = store.save(2, b"\xff" * 0x1000)
            self.assertTrue(path.exists())
            self.assertEqual(path.stat().st_size, 0x1000)
            self.assertEqual(store.latest(2), path)

    def test_reload_keymap_uses_original_selector(self):
        transport = self.FakeTransport()
        B.BindingFlashIO(transport).reload_keymap()
        self.assertEqual(transport.packets, [bytes.fromhex("0e608000")])


if __name__ == "__main__":
    unittest.main()
