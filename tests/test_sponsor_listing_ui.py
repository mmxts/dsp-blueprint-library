"""只对可变更名单偏好的赞助者显示开关，保存失败时还原。"""

import os
import tempfile
import unittest
from unittest.mock import patch

from dspm import server
from dspm.desktop.api import ApiError
from tests.test_cosmetics_ui import LocalShop

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QMessageBox
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class SponsorListingUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from dspm.desktop.app import WalletPage

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.window = LocalShop(temp.name)
        self.uid = self.window.user["id"]
        self.page = WalletPage(self.window)
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.page.close)

    def checkbox(self):
        self.page.refresh()
        return self.page.findChild(QCheckBox, "sponsorListed")

    def test_sponsor_can_hide_and_restore_with_clear_scope(self):
        self.assertIsNone(self.checkbox())
        self.window.store.set_sponsor(self.uid, True)

        def save(path, body):
            return server.api_sponsor_listing(self.window, {"user": self.window.user, "body": body})

        with patch.object(self.window, "post", side_effect=save) as post:
            toggle = self.checkbox()
            self.assertTrue(toggle.isChecked())
            self.assertTrue(any("仍显示赞助标记" in label.text() for label in self.page.findChildren(QLabel)))
            toggle.click()
            post.assert_called_once_with("/api/me/sponsor-listing", {"listed": False, "expected_user_id": self.uid})
            self.assertEqual(self.window.store.list_sponsors(), [])
            toggle = self.checkbox()
            self.assertFalse(toggle.isChecked())
            toggle.click()
            self.assertTrue(self.checkbox().isChecked())
        self.window.user["level"] = 6
        self.assertIsNone(self.checkbox())

    def test_old_service_and_failed_writes_never_claim_success(self):
        self.window.store.set_sponsor(self.uid, True)
        legacy = self.window.get("/api/shop")
        legacy["wallet"].pop("sponsor_listed")
        with patch.object(self.window, "get", return_value=legacy):
            self.assertIsNone(self.checkbox())
        toggle = self.checkbox()
        with patch.object(self.window, "post", side_effect=[ApiError("网络中断"), {}]), \
                patch.object(QMessageBox, "warning") as warning:
            for i in (1, 2):
                toggle.click()
                self.assertEqual(warning.call_count, i)
                self.assertTrue(toggle.isChecked())
        self.window.statusBar.assert_not_called()
