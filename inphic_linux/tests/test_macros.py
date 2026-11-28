import tempfile
import unittest
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from inphic_linux.macros import MacroStore


class MacroStoreTests(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            store = MacroStore(d)
            content = [
                {"Type": "Delay", "Name": "Delay", "Code": "100", "Lang": ""},
                {"Type": "KeyDown", "Name": "KeyDown", "Code": "0x1e", "Lang": "KeyA"},
                {"Type": "KeyUp", "Name": "KeyUp", "Code": "0x1e", "Lang": "KeyA"},
            ]
            path = store.save("测试组", "测试宏", content)
            self.assertTrue(path.exists())
            self.assertEqual(store.categories(), ["测试组"])
            self.assertEqual(store.macros("测试组"), ["测试宏"])
            self.assertEqual(store.load("测试组", "测试宏")["Content"], content)

    def test_rejects_empty_step(self):
        with tempfile.TemporaryDirectory() as d:
            store = MacroStore(d)
            with self.assertRaises(ValueError):
                store.save("组", "宏", [{"Type": "Delay", "Code": ""}])

    def test_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            store = MacroStore(d)
            with self.assertRaises(ValueError):
                store.save("../x", "宏", [{"Type": "Delay", "Code": "1"}])


if __name__ == "__main__":
    unittest.main()
