import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from inphic_linux.autostart import AutostartManager


class AutostartTests(unittest.TestCase):
    def test_default_and_toggle(self):
        with tempfile.TemporaryDirectory() as d:
            exec_path = pathlib.Path(d) / "bin with space" / "inphic-linux-gui"
            manager = AutostartManager(d, exec_path)
            self.assertTrue(manager.is_enabled())
            self.assertTrue(manager.ensure_default_enabled())
            self.assertTrue(manager.path.exists())
            self.assertTrue(manager.is_enabled())
            text = manager.path.read_text()
            self.assertIn("X-GNOME-Autostart-enabled=true", text)
            self.assertIn('"', text)

            manager.set_enabled(False)
            self.assertFalse(manager.is_enabled())
            text = manager.path.read_text()
            self.assertIn("Hidden=true", text)
            self.assertIn("X-GNOME-Autostart-enabled=false", text)

            manager.set_enabled(True)
            self.assertTrue(manager.is_enabled())
            self.assertNotIn("Hidden=true", manager.path.read_text())

    def test_disabled_entry_is_not_recreated(self):
        with tempfile.TemporaryDirectory() as d:
            manager = AutostartManager(d, pathlib.Path("/tmp/inphic-linux-gui"))
            manager.set_enabled(False)
            self.assertFalse(manager.ensure_default_enabled())
            self.assertFalse(manager.is_enabled())


if __name__ == "__main__":
    unittest.main()
