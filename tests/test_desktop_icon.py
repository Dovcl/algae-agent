"""The Windows Desktop shortcut icon must be a valid ICO and ship in releases."""
import importlib.util
from pathlib import Path
import struct
import unittest

ROOT = Path(__file__).resolve().parents[1]
ICON = ROOT / "assets/ALGENT.ico"
SPEC = importlib.util.spec_from_file_location("package_release", ROOT / "scripts/package_release.py")
package = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(package)


class DesktopIconTests(unittest.TestCase):
    def test_icon_holds_explorer_sizes_with_readable_entries(self):
        data = ICON.read_bytes()
        reserved, kind, count = struct.unpack_from("<HHH", data, 0)
        self.assertEqual((reserved, kind), (0, 1))
        sizes = {}
        for index in range(count):
            width, height, _, _, planes, bits, length, offset = struct.unpack_from("<BBBBHHII", data, 6 + 16 * index)
            side = width or 256
            self.assertEqual(width, height)
            self.assertEqual((planes, bits), (1, 32))
            self.assertLessEqual(offset + length, len(data))
            payload = data[offset:offset + length]
            if side == 256:
                self.assertTrue(payload.startswith(b"\x89PNG\r\n\x1a\n"))
            else:  # 32-bit BMP: header, doubled height for the AND mask.
                header, bmp_width, bmp_height = struct.unpack_from("<Iii", payload, 0)
                self.assertEqual((header, bmp_width, bmp_height), (40, side, side * 2))
            sizes[side] = payload
        for side in (16, 24, 32, 48, 256):
            self.assertIn(side, sizes)

    def test_icon_background_is_transparent_for_dark_wallpapers(self):
        data = ICON.read_bytes()
        count = struct.unpack_from("<H", data, 4)[0]
        for index in range(count):
            width, _, _, _, _, _, length, offset = struct.unpack_from("<BBBBHHII", data, 6 + 16 * index)
            if width == 32:  # BMP rows run bottom-up as BGRA; check the four corner pixels.
                pixels = data[offset + 40:offset + 40 + 32 * 32 * 4]
                corners = (0, 31, 31 * 32, 32 * 32 - 1)
                self.assertEqual([pixels[4 * i + 3] for i in corners], [0, 0, 0, 0])
                return
        self.fail("32 px entry missing")

    def test_release_source_includes_icon_and_shortcut_script(self):
        names = {path.relative_to(ROOT).as_posix() for path in package.source_files(ROOT)}
        self.assertIn("assets/ALGENT.ico", names)
        self.assertIn("scripts/windows-shortcut.ps1", names)

    def test_windows_scripts_with_korean_text_have_utf8_bom(self):
        # Windows PowerShell 5.1 reads BOM-less scripts in the ANSI code page.
        for script in sorted((ROOT / "scripts").glob("*.ps1")):
            data = script.read_bytes()
            if any(byte > 0x7F for byte in data):
                self.assertTrue(data.startswith(b"\xef\xbb\xbf"), f"{script.name} needs a UTF-8 BOM")


if __name__ == "__main__":
    unittest.main()
