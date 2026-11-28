import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from PIL import Image

from inphic_linux import bindings as B


ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"


class AssetTests(unittest.TestCase):
    def assert_image(self, relative, size):
        path = ASSETS / relative
        self.assertTrue(path.exists(), path)
        with Image.open(path) as image:
            image.load()
            self.assertEqual(image.size, size)
            self.assertEqual(image.mode, "RGBA")

    def test_a9_mouse_images(self):
        self.assert_image("mice/0x00710107.png", (171, 280))
        self.assert_image("keys/0x00710107.png", (506, 390))

    def test_a9_rate_indicator_variants(self):
        for rate in (125, 250, 500, 1000):
            self.assert_image(f"mice/0x00710107-{rate}.png", (171, 280))

    def test_a9_dpi_level_indicator_variants(self):
        for level in range(1, 7):
            self.assert_image(f"mice/0x00710107-dpi-{level}.png", (171, 280))

    def test_brand_assets(self):
        self.assert_image("logo.png", (860, 298))
        self.assert_image("icon.png", (256, 256))

    def test_hotspots_fit_original_image(self):
        for spot in B.KEYMAP:
            self.assertGreaterEqual(spot.left, 0)
            self.assertGreaterEqual(spot.top, 0)
            self.assertLessEqual(spot.left + 20, 100)
            self.assertLessEqual(spot.top + 8, 100)

    def test_little_endian_flash_word(self):
        bank = bytearray(b"\xff" * 0x100)
        values = B.default_values()
        encoded = B.apply_values_to_bank(bank, 0, values)
        self.assertEqual(encoded[0:2], bytes.fromhex("81 41"))
        self.assertEqual(encoded[6:8], bytes.fromhex("88 41"))


if __name__ == "__main__":
    unittest.main()
