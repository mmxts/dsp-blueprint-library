"""检查 Windows Qt 的预设头像、旧头像和装扮叠加。"""

import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dspm.avatars import PRESETS

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class PresetAvatarTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop import widgets

        cls.widgets = widgets
        cls.app = QApplication.instance() or QApplication([])

    def portrait(self, code, size=40, frame=""):
        user = {"avatar": code, "equipped": {"avatar_frame": frame}}
        return self.widgets.make_avatar_pixmap(user, size).toImage()

    def test_all_five_presets_are_distinct_circular_art_at_small_and_large_sizes(self):
        self.assertEqual(set(PRESETS), {f"default:{i}" for i in range(4, 9)})
        for size in (24, 40, 128, 232):
            images = [self.portrait(f"default:{i}", size) for i in range(1, 4)]
            for code in PRESETS:
                with self.subTest(size=size, code=code):
                    image = self.portrait(code, size)
                    self.assertEqual((image.width(), image.height()), (size, size))
                    self.assertNotIn(image, images)
                    self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
                    self.assertEqual(image.pixelColor(size - 1, size - 1).alpha(), 0)
                    self.assertGreater(image.pixelColor(size // 2, size // 2).alpha(), 0)
                    images.append(image)

    def test_cosmetics_overlay_does_not_change_the_cached_portrait(self):
        for code in PRESETS:
            plain = self.portrait(code)
            orbit = self.portrait(code, frame="frame_orbit")
            self.assertNotEqual(orbit, plain)
            self.assertNotEqual(orbit, self.portrait(code, frame="frame_bolt"))
            self.assertEqual(plain, self.portrait(code, frame="unknown"))
            self.assertEqual(plain, self.portrait(code))

    def test_missing_or_invalid_asset_uses_legacy_portrait(self):
        fallback = self.portrait("default:1")
        resolve = self.widgets.asset_path
        clear = self.widgets._preset_bytes.cache_clear
        self.addCleanup(clear)
        with tempfile.TemporaryDirectory() as tmp:
            asset = Path(tmp) / "4.svg"

            def lookup(name):
                return asset if name == "avatars/4.svg" else resolve(name)

            with patch.object(self.widgets, "asset_path", side_effect=lookup):
                clear()
                self.assertEqual(self.portrait("default:4"), fallback)
                asset.write_text("invalid", encoding="utf-8")
                clear()
                self.assertEqual(self.portrait("default:4"), fallback)

    def test_unknown_values_cannot_select_svg_files_or_supply_svg_content(self):
        fallback = self.portrait("default:1")
        svg = (b'<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40">'
               b'<rect width="40" height="40" fill="#ff0000"/></svg>')
        encoded = base64.b64encode(svg).decode("ascii")
        with patch.object(self.widgets, "_preset_renderer") as renderer:
            for code in ("default:04", "default:../4", "avatars/4.svg", "https://example.org/4.svg",
                         "data:image/svg+xml;base64," + encoded, "data:image/png;base64," + encoded):
                self.assertEqual(self.portrait(code), fallback)
            renderer.assert_not_called()

    def test_previous_backgrounds_and_uploaded_photos_still_render(self):
        first, second, third = (self.portrait(f"default:{i}") for i in range(1, 4))
        self.assertEqual(self.portrait(""), first)
        self.assertNotEqual(first, second)
        self.assertNotIn(third, (first, second))
        image = QImage(72, 52, QImage.Format_RGB32)
        image.fill(QColor("#ed2550"))
        for fmt in ("PNG", "JPEG"):
            buffer = QBuffer()
            buffer.open(QIODevice.WriteOnly)
            self.assertTrue(image.save(buffer, fmt))
            code = f"data:image/{fmt.lower()};base64," + base64.b64encode(bytes(buffer.data())).decode("ascii")
            uploaded = self.portrait(code)
            self.assertNotIn(uploaded, (first, second, third))
            self.assertGreater(uploaded.pixelColor(20, 20).red(), 220)
            self.assertEqual(uploaded.pixelColor(0, 0).alpha(), 0)
            self.assertNotEqual(uploaded, self.portrait(code, frame="frame_bolt"))
