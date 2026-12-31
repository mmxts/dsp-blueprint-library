"""头像接口使用临时库，验证新旧编号、原上传路径与重新登录。"""

import secrets
import tempfile
import unittest

from dspm import server
from dspm.avatars import PRESETS


class AvatarPresetTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = server.App(tmp.name, local_enabled=False, auto_sync=False)
        self.addCleanup(self.app.stop)
        self.credentials = {"username": "pilot", "password": secrets.token_urlsafe()}
        self.account = server.api_setup(self.app, {"body": self.credentials})
        self.user = self.account["user"]

    def change(self, avatar):
        return server.api_account_avatar(self.app, {"user": self.user, "body": {"avatar": avatar}})["user"]

    def test_new_and_legacy_presets_survive_profile_read_and_relogin(self):
        self.assertEqual(set(PRESETS), {f"default:{n}" for n in range(4, 9)})
        for n in range(1, 9):
            code = f"default:{n}"
            self.assertEqual(self.change(code)["avatar"], code)
            profile = server.api_user_profile(self.app, {"user": None}, str(self.user["id"]))
            self.assertEqual(profile["user"]["avatar"], code)
        server.api_logout(self.app, {"token": self.account["token"]})
        reopened = server.App(self.app.data_dir, local_enabled=False, auto_sync=False)
        self.addCleanup(reopened.stop)
        account = server.api_login(reopened, {"body": self.credentials})
        self.assertEqual(account["user"]["avatar"], "default:8")
        # 旧客户端更新个人资料时不传头像，仍应保留新编号。
        updated = server.api_account_profile(reopened, {"user": account["user"], "body": {"bio": "探索中"}})
        self.assertEqual(updated["user"]["avatar"], "default:8")

    def test_invalid_selection_never_replaces_previous_upload(self):
        png = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/"
               "x8AAusB9Y9ZlzgAAAAASUVORK5CYII=")
        self.assertEqual(self.change(png)["avatar"], png)
        for invalid in (None, True, 4, {}, ["default:4"], "", "default:0", "default:9", "default:04",
                        "default:４", "default:4 ", "default:4/extra", "default:4\x00", "data:image/png;base64,eA=="):
            with self.subTest(value=invalid), self.assertRaises(server.ApiError) as rejected:
                self.change(invalid)
            self.assertEqual(rejected.exception.status, 400)
        self.assertEqual(server.api_me(self.app, {"user": self.user})["user"]["avatar"], png)

    def test_only_the_signed_in_member_can_change_their_avatar(self):
        peer = self.app.store.create_user("other", "unused", "访客", level=6)
        body = {"avatar": "default:4", "user_id": peer}
        for user, status in ((None, 401), (self.app.store.get_user(peer), 403)):
            with self.assertRaises(server.ApiError) as rejected:
                server.api_account_avatar(self.app, {"user": user, "body": body})
            self.assertEqual(rejected.exception.status, status)
        server.api_account_avatar(self.app, {"user": self.user, "body": body})
        self.assertEqual(self.app.store.get_user(self.user["id"])["avatar"], "default:4")
        self.assertEqual(self.app.store.get_user(peer)["avatar"], "")
