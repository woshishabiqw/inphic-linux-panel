import pathlib
import sys
import unittest

import gi
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from inphic_linux import bindings as B
from inphic_linux.gui import gdk_keyval_to_hid_usage, gdk_modifiers_to_names


class KeyboardInputTests(unittest.TestCase):
    def test_keyval_mapping(self):
        cases = {
            "c": 0x06,
            "C": 0x06,
            "exclam": 0x1E,
            "F5": 0x3E,
            "Up": 0x52,
            "KP_Enter": 0x58,
            "KP_0": 0x62,
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                keyval = Gdk.keyval_from_name(name)
                self.assertEqual(gdk_keyval_to_hid_usage(keyval), expected)

    def test_capture_combination_encoding(self):
        state = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK
        mods = gdk_modifiers_to_names(state)
        option = B.make_keyboard_option(gdk_keyval_to_hid_usage(Gdk.keyval_from_name("c")), mods)
        self.assertEqual(option.value, 0x3306)
        self.assertEqual(option.show, "Ctrl+Shift+C")


if __name__ == "__main__":
    unittest.main()
