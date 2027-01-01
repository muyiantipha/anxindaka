"""站长后台（/admin 与 /api/admin/*）的离线测试。

运行：
  .venv\\Scripts\\python.exe -m unittest tests.test_admin -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="axdk_test_admin_")
os.environ["DATA_DIR"] = _TMP
os.environ.setdefault("SECRET_KEY", "test-secret")
# 离线测试不走真实 SMTP（即使项目根目录 .env 里配了发信邮箱）
os.environ["SMTP_HOST"] = ""
os.environ["SMTP_USER"] = ""
os.environ["SMTP_PASSWORD"] = ""

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient  # noqa: E402

from app import config, db  # noqa: E402
from app import main as app_main  # noqa: E402
from app.punch import run_punch  # noqa: E402


class AdminTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app_main.app)
        cls.client.__enter__()
        cls._mock = config.MOCK_PUNCH
        cls._limit = config.REGISTER_LIMIT
        cls._admins = list(config.ADMIN_EMAILS)

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        config.MOCK_PUNCH = cls._mock
        config.REGISTER_LIMIT = cls._limit
        config.ADMIN_EMAILS = cls._admins

    def setUp(self):
        config.MOCK_PUNCH = True
        config.REGISTER_LIMIT = 50
        config.ADMIN_EMAILS = []
        db.init_db()
        for t in ("sessions", "login_codes", "punch_logs", "accounts", "users"):
            db.execute(f"DELETE FROM {t}")
        app_main._failed_logins.clear()
        self._allowed = mock.patch.object(config, "ALLOWED_EMAILS", [])
        self._allowed.start()

    def tearDown(self):
        self._allowed.stop()

    # ------------------------------------------------------------ 工具
    def _code(self, email):
        r = self.client.post("/api/auth/send-code", json={"email": email})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["dev_code"]

    def _register(self, email, xh, pwd="pw"):
        code = self._code(email)
        return self.client.post("/api/auth/login", json={"email": email, "code": code, "xh": xh, "password": pwd})

    def _login_existing(self, email):
        db.execute("UPDATE login_codes SET created_at=created_at-600 WHERE email=?", (email,))
        code = self._code(email)
        r = self.client.post("/api/auth/login", json={"email": email, "code": code})
        self.assertEqual(r.status_code, 200, r.text)

    def _logout(self):
        self.client.post("/api/auth/logout")

    # ------------------------------------------------------------ 测试
    def test_first_user_is_admin_and_sees_all_users(self):
        # 第一个注册的人（站长）自动成为管理员
        r = self._register("owner@test.com", "8206251016")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(self.client.get("/api/me").json()["is_admin"])

        # 给站长的账号补上位置/启用，并跑一次（演示模式）打卡留下日志
        acc = db.query_one("SELECT * FROM accounts WHERE xh=?", ("8206251016",))
        db.execute(
            "UPDATE accounts SET lat=28.1587, lng=112.9352, address='升华学生公寓', "
            "punch_time='20:05', punch_time_end='20:55', enabled=1 WHERE id=?",
            (acc["id"],),
        )
        run_punch(db.query_one("SELECT * FROM accounts WHERE id=?", (acc["id"],)), trigger="auto")

        # 第二个注册的人：不是管理员，进不了站长后台
        self._logout()
        r = self._register("friend@test.com", "8206251017")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(self.client.get("/api/me").json()["is_admin"])
        self.assertEqual(self.client.get("/api/admin/users").status_code, 403)
        self.assertEqual(self.client.get("/api/admin/logs").status_code, 403)
        self.assertEqual(self.client.get("/admin").status_code, 403)

        # 未登录：接口 401，页面跳登录
        self._logout()
        self.assertEqual(self.client.get("/api/admin/users").status_code, 401)
        self.assertEqual(self.client.get("/api/admin/logs").status_code, 401)
        r = self.client.get("/admin", follow_redirects=False)
        self.assertIn(r.status_code, (302, 303, 307))
        self.assertEqual(r.headers.get("location"), "/login")

        # 站长登录：能看到 2 个用户、各自邮箱与账号，不泄露密码
        self._login_existing("owner@test.com")
        self.assertEqual(self.client.get("/admin").status_code, 200)
        r = self.client.get("/api/admin/users")
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertEqual(d["stats"]["user_count"], 2)
        self.assertEqual(d["stats"]["limit"], 50)
        self.assertEqual(d["stats"]["left"], 48)
        self.assertEqual(d["stats"]["account_count"], 2)
        self.assertEqual(d["stats"]["enabled_count"], 1)
        self.assertEqual(d["stats"]["today_done"], 1)
        self.assertEqual(d["stats"]["today_failed"], 0)
        emails = [u["email"] for u in d["users"]]
        self.assertEqual(emails, ["owner@test.com", "friend@test.com"])
        self.assertTrue(d["users"][0]["is_admin"])
        self.assertFalse(d["users"][1]["is_admin"])
        owner_acc = d["users"][0]["accounts"][0]
        self.assertEqual(owner_acc["xh"], "8206251016")
        self.assertTrue(owner_acc["enabled"])
        self.assertTrue(owner_acc["has_location"])
        self.assertEqual(owner_acc["last_log"]["status"], "success")
        friend_acc = d["users"][1]["accounts"][0]
        self.assertEqual(friend_acc["xh"], "8206251017")
        self.assertFalse(friend_acc["has_location"])
        self.assertFalse(friend_acc["enabled"])
        raw = json.dumps(d)
        for banned in ("password_enc", "password", "secret"):
            self.assertNotIn(banned, raw)

        # 全站打卡记录：带上注册邮箱
        r = self.client.get("/api/admin/logs")
        self.assertEqual(r.status_code, 200, r.text)
        logs = r.json()["logs"]
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["email"], "owner@test.com")
        self.assertEqual(logs[0]["status"], "success")

    def test_admin_emails_env_override(self):
        config.ADMIN_EMAILS = ["boss@test.com"]
        self._register("owner@test.com", "8206251016")
        self.assertFalse(self.client.get("/api/me").json()["is_admin"])
        self.assertEqual(self.client.get("/api/admin/users").status_code, 403)
        self._logout()
        self._register("boss@test.com", "8206251017")
        self.assertTrue(self.client.get("/api/me").json()["is_admin"])
        r = self.client.get("/api/admin/users")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["stats"]["user_count"], 2)
        self.assertEqual(self.client.get("/admin").status_code, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
