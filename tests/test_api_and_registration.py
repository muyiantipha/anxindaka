"""本地离线测试：注册上限、学号密码校验、账号接口守卫（不连外网）。

运行：
  .venv\\Scripts\\python.exe -m unittest tests.test_api_and_registration -v
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="axdk_test_api_")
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


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app_main.app)
        cls.client.__enter__()
        cls._mock = config.MOCK_PUNCH
        cls._limit = config.REGISTER_LIMIT

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        config.MOCK_PUNCH = cls._mock
        config.REGISTER_LIMIT = cls._limit

    def setUp(self):
        config.MOCK_PUNCH = True
        config.REGISTER_LIMIT = 50
        db.init_db()
        db.execute("DELETE FROM sessions")
        db.execute("DELETE FROM login_codes")
        db.execute("DELETE FROM punch_logs")
        db.execute("DELETE FROM accounts")
        db.execute("DELETE FROM users")
        app_main._failed_logins.clear()
        self._mail = mock.patch.object(config, "ALLOWED_EMAILS", [])
        self._mail.start()

    def tearDown(self):
        self._mail.stop()

    # ------------------------------------------------------------ 工具
    def _code(self, email):
        r = self.client.post("/api/auth/send-code", json={"email": email})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["dev_code"]

    def _register(self, email, xh="8206251016", pwd="pw", code=None):
        code = code or self._code(email)
        return self.client.post("/api/auth/login", json={"email": email, "code": code, "xh": xh, "password": pwd})

    def _backdate_codes(self, email):
        db.execute("UPDATE login_codes SET created_at=created_at-600 WHERE email=?", (email,))

    def _logout(self):
        self.client.post("/api/auth/logout")

    # ------------------------------------------------------------ 注册
    def test_register_requires_valid_credentials(self):
        # 真实模式下用假校验函数控制通过与否
        config.MOCK_PUNCH = False
        with mock.patch.object(app_main, "_verify_zhxg_creds", return_value=(False, "账号或密码不对")) as m:
            r = self._register("new1@test.com", xh="8206251016", pwd="bad")
            self.assertEqual(r.status_code, 400)
            self.assertIn("验证没通过", r.json()["detail"])
            self.assertEqual(m.call_count, 1)
        # 没建成用户、不占名额、不建账号
        self.assertIsNone(db.query_one("SELECT id FROM users WHERE email=?", ("new1@test.com",)))
        self.assertIsNone(db.query_one("SELECT id FROM accounts"))
        # 同一个验证码还能再用（没被消耗）：再发一个新码，调对后注册成功
        self._backdate_codes("new1@test.com")
        with mock.patch.object(app_main, "_verify_zhxg_creds", return_value=(True, "")):
            r = self._register("new1@test.com", xh="8206251016", pwd="good")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json().get("registered"))
        u = db.query_one("SELECT id FROM users WHERE email=?", ("new1@test.com",))
        self.assertIsNotNone(u)
        acc = db.query_one("SELECT * FROM accounts WHERE user_id=?", (u["id"],))
        self.assertEqual(acc["xh"], "8206251016")
        self.assertEqual((acc["lat"], acc["lng"], acc["enabled"], acc["punch_time"]), (0.0, 0.0, 0, "21:00"))
        # 控制台看到的是「还没设置位置」
        r = self.client.get("/api/accounts")
        a = r.json()["accounts"][0]
        self.assertFalse(a["has_location"])
        self.assertFalse(a["enabled"])
        # 未设置位置不能手动打卡
        r = self.client.post(f"/api/accounts/{a['id']}/run")
        self.assertEqual(r.status_code, 400)
        self.assertIn("打卡位置", r.json()["detail"])
        # 重新登录后编辑填上位置并启用 → has_location 变 true
        self._logout()
        code = self._code_again("new1@test.com")
        r = self.client.post("/api/auth/login", json={"email": "new1@test.com", "code": code})
        self.assertEqual(r.status_code, 200)
        body = {"label": "", "xh": "8206251016", "password": "", "dk_type": "PA", "lat": 28.1587,
                "lng": 112.9352, "address": "", "punch_time": "20:05", "punch_time_end": "20:55", "enabled": True}
        with mock.patch.object(app_main, "_verify_zhxg_creds", return_value=(True, "")):
            r = self.client.put(f"/api/accounts/{a['id']}", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        a2 = r.json()["account"]
        self.assertTrue(a2["has_location"])
        self.assertTrue(a2["enabled"])

    def _code_again(self, email):
        self._backdate_codes(email)
        return self._code(email)

    def test_register_missing_fields_and_duplicate_xh(self):
        code = self._code("a@test.com")
        r = self.client.post("/api/auth/login", json={"email": "a@test.com", "code": code})
        self.assertEqual(r.status_code, 400)
        self.assertIn("学号", r.json()["detail"])
        r = self.client.post("/api/auth/login", json={"email": "a@test.com", "code": code, "xh": "8206251016"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("密码", r.json()["detail"])
        r = self._register("a@test.com", code=code)
        self.assertEqual(r.status_code, 200)
        self._logout()
        # 第二个邮箱用同一学号注册 → 被拒
        r = self._register("b@test.com", xh="8206251016")
        self.assertEqual(r.status_code, 400)
        self.assertIn("已经被绑定", r.json()["detail"])

    def test_register_limit_and_old_user_login(self):
        config.REGISTER_LIMIT = 2
        r = self.client.post("/api/auth/precheck", json={"email": "u1@test.com"})
        d = r.json()
        self.assertEqual((d["exists"], d["limit"], d["left"], d["can_register"]), (False, 2, 2, True))
        self._register("u1@test.com", xh="8206251001"); self._logout()
        self._register("u2@test.com", xh="8206251002"); self._logout()
        d = self.client.post("/api/auth/precheck", json={"email": "u3@test.com"}).json()
        self.assertEqual((d["left"], d["can_register"]), (0, False))
        r = self._register("u3@test.com", xh="8206251003")
        self.assertEqual(r.status_code, 403)
        self.assertIn("名额已满", r.json()["detail"])
        # 老用户（不带学号）照常登录；已注册邮箱 precheck 显示 exists
        d = self.client.post("/api/auth/precheck", json={"email": "u1@test.com"}).json()
        self.assertTrue(d["exists"])
        code = self._code_again("u1@test.com")
        r = self.client.post("/api/auth/login", json={"email": "u1@test.com", "code": code})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["registered"])
        self.assertEqual(self.client.get("/api/me").json()["email"], "u1@test.com")

    # ------------------------------------------------------------ 添加 / 修改账号的校验
    def test_add_account_requires_verification_and_unique_xh(self):
        self._register("c@test.com", xh="8206251010", pwd="pw")
        aid = self.client.get("/api/accounts").json()["accounts"][0]["id"]
        body = {"label": "", "xh": "8206251011", "password": "pw2", "dk_type": "PA", "lat": 28.15,
                "lng": 112.93, "address": "", "punch_time": "21:00", "punch_time_end": "", "enabled": True}
        config.MOCK_PUNCH = False
        with mock.patch.object(app_main, "_verify_zhxg_creds", return_value=(False, "密码不对")):
            r = self.client.post("/api/accounts", json=body)
            self.assertEqual(r.status_code, 400)
            self.assertIn("没有保存", r.json()["detail"])
        with mock.patch.object(app_main, "_verify_zhxg_creds", return_value=(True, "")):
            r = self.client.post("/api/accounts", json=body)
            self.assertEqual(r.status_code, 200, r.text)
            # 同一学号再加一次 → 拒
            r = self.client.post("/api/accounts", json=body)
            self.assertEqual(r.status_code, 400)
            self.assertIn("已经添加过", r.json()["detail"])
            # 换学号但改密码 → 用新密码再验证一次
            with mock.patch.object(app_main, "_verify_zhxg_creds", return_value=(False, "密码不对")) as m:
                b2 = dict(body, xh="8206251012", password="newpw")
                r = self.client.put(f"/api/accounts/{aid}", json=b2)
                self.assertEqual(r.status_code, 400)
                self.assertEqual(m.call_args[0][1], "newpw")
            # 只改位置、不改学号密码 → 不触发重新验证
            with mock.patch.object(app_main, "_verify_zhxg_creds") as m:
                b3 = {"label": "x", "xh": "8206251010", "password": "", "dk_type": "PA", "lat": 28.16,
                      "lng": 112.94, "address": "", "punch_time": "20:05", "punch_time_end": "20:55", "enabled": True}
                r = self.client.put(f"/api/accounts/{aid}", json=b3)
                self.assertEqual(r.status_code, 200, r.text)
                m.assert_not_called()

    def test_dorm_list(self):
        """/api/dorms 给出的麓南校区宿舍楼列表：不重名、坐标都在校区范围内、地址带楼名。"""
        r = self.client.get("/api/dorms")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(d["campus"], "中南大学麓南校区")
        dorms = d["dorms"]
        self.assertGreaterEqual(len(dorms), 40)
        names = [x["name"] for x in dorms]
        self.assertEqual(len(names), len(set(names)), "宿舍楼不能重名")
        for x in dorms:
            self.assertTrue(28.15 <= x["lat"] <= 28.17, x)
            self.assertTrue(112.92 <= x["lng"] <= 112.94, x)
            self.assertTrue(x["address"].startswith("中南大学麓南校区"), x)
            self.assertIn(x["name"], x["address"])
            self.assertIn(x["area"], ("升华学生公寓", "南校区"))
        for must in ("升华42栋", "升华1栋南", "升华44栋", "南五舍", "南八舍", "研究生1舍"):
            self.assertIn(must, names)

    def test_bad_inputs(self):
        self._register("d@test.com")
        aid = self.client.get("/api/accounts").json()["accounts"][0]["id"]
        base = {"label": "", "xh": "8206251010", "password": "", "dk_type": "PA", "lat": 28.16,
                "lng": 112.94, "address": "", "punch_time": "20:05", "punch_time_end": "20:04", "enabled": True}
        r = self.client.put(f"/api/accounts/{aid}", json=base)
        self.assertEqual(r.status_code, 400)
        self.assertIn("晚于", r.json()["detail"])
        r = self.client.put(f"/api/accounts/{aid}", json=dict(base, punch_time_end="20:55", lat=0, lng=0))
        self.assertEqual(r.status_code, 400)
        r = self.client.put(f"/api/accounts/{aid}", json=dict(base, punch_time_end="", dk_type="XX", lat=28.16, lng=112.94))
        self.assertEqual(r.status_code, 400)
        # 未登录不能访问
        self._logout()
        self.assertEqual(self.client.get("/api/accounts").status_code, 401)


if __name__ == "__main__":
    unittest.main(verbosity=2)
