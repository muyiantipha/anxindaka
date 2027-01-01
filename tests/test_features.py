"""新功能离线测试：打卡结果邮件通知、个人通知开关、SMTP 发信失败不回显验证码、
并发打卡、gzip、过期数据清理。

运行：
  .venv\\Scripts\\python.exe -m unittest tests.test_features -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="axdk_test_features_")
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

from app import config, db, mailer, notify, scheduler  # noqa: E402
from app import main as app_main  # noqa: E402
from app.punch import now_ts  # noqa: E402


def _clear_db():
    db.init_db()
    for t in ("sessions", "login_codes", "punch_logs", "accounts", "users"):
        db.execute(f"DELETE FROM {t}")
    app_main._failed_logins.clear()


class FeatureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 不用 with TestClient：不触发 lifespan，免得后台 APScheduler 线程在测试里乱跑
        cls.client = TestClient(app_main.app)
        cls._mock = config.MOCK_PUNCH
        cls._limit = config.REGISTER_LIMIT
        cls._admins = list(config.ADMIN_EMAILS)
        cls._allowed = list(config.ALLOWED_EMAILS)

    @classmethod
    def tearDownClass(cls):
        config.MOCK_PUNCH = cls._mock
        config.REGISTER_LIMIT = cls._limit
        config.ADMIN_EMAILS = cls._admins
        config.ALLOWED_EMAILS = cls._allowed

    def setUp(self):
        db.init_db()
        _clear_db()
        config.MOCK_PUNCH = True
        config.REGISTER_LIMIT = 50
        config.ADMIN_EMAILS = []
        config.ALLOWED_EMAILS = []

    # ------------------------------------------------------------ 工具
    def _register(self, email, xh, pwd="pw"):
        r = self.client.post("/api/auth/send-code", json={"email": email})
        self.assertEqual(r.status_code, 200, r.text)
        code = r.json()["dev_code"]
        r = self.client.post(
            "/api/auth/login", json={"email": email, "code": code, "xh": xh, "password": pwd}
        )
        self.assertEqual(r.status_code, 200, r.text)
        return r

    def _logout(self):
        self.client.post("/api/auth/logout")

    def _add_account(self, xh="8206251016", **kw):
        user = db.query_one("SELECT * FROM users ORDER BY id LIMIT 1")
        now = now_ts()
        row = dict(
            user_id=user["id"], label="", xh=xh, password_enc="x", dk_type="PA",
            lat=28.1587, lng=112.9352, address="升华学生公寓", punch_time="00:00",
            punch_time_end="", enabled=1, created_at=now, updated_at=now,
        )
        row.update(kw)
        aid = db.execute(
            "INSERT INTO accounts(user_id, label, xh, password_enc, dk_type, lat, lng, address, "
            "punch_time, punch_time_end, enabled, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (row["user_id"], row["label"], row["xh"], row["password_enc"], row["dk_type"], row["lat"],
             row["lng"], row["address"], row["punch_time"], row["punch_time_end"], row["enabled"],
             row["created_at"], row["updated_at"]),
        )
        return db.query_one("SELECT * FROM accounts WHERE id=?", (aid,))

    # ------------------------------------------------------------ 个人设置
    def test_me_prefs_toggle(self):
        self._register("u1@test.com", "8206251016")
        me = self.client.get("/api/me").json()
        self.assertTrue(me["notify_punch"])
        self.assertFalse(me["smtp_ok"])

        r = self.client.put("/api/me/prefs", json={"notify_punch": False})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["notify_punch"])
        self.assertEqual(db.query_one("SELECT notify_punch FROM users")["notify_punch"], 0)
        self.assertFalse(self.client.get("/api/me").json()["notify_punch"])

        r = self.client.put("/api/me/prefs", json={"notify_punch": True})
        self.assertTrue(r.json()["notify_punch"])
        self.assertTrue(self.client.get("/api/me").json()["notify_punch"])
        self.assertEqual(self.client.put("/api/me/prefs", json={}).status_code, 422)

        self._logout()
        self.assertEqual(self.client.put("/api/me/prefs", json={"notify_punch": False}).status_code, 401)

    # ------------------------------------------------------------ SMTP 发信
    def test_send_code_smtp_failure_does_not_leak_dev_code(self):
        with mock.patch.object(mailer, "smtp_configured", return_value=True), \
             mock.patch.object(mailer, "send_login_code", side_effect=RuntimeError("smtp down")):
            r = self.client.post("/api/auth/send-code", json={"email": "a@test.com"})
        self.assertEqual(r.status_code, 502, r.text)
        self.assertNotIn("dev_code", r.json())
        # 没发出去的那条验证码删掉了，用户可以马上重试，不被 60 秒冷却卡住
        self.assertEqual(db.query_one("SELECT COUNT(*) AS c FROM login_codes")["c"], 0)

        sent_codes = []

        def fake_send(to, code):
            sent_codes.append((to, code))
            return True

        with mock.patch.object(mailer, "smtp_configured", return_value=True), \
             mock.patch.object(mailer, "send_login_code", side_effect=fake_send):
            r = self.client.post("/api/auth/send-code", json={"email": "a@test.com"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["sent"])
        self.assertNotIn("dev_code", r.json())
        self.assertEqual(len(sent_codes), 1)
        self.assertEqual(sent_codes[0][0], "a@test.com")
        # 用邮件里的验证码能正常注册
        r = self.client.post(
            "/api/auth/login",
            json={"email": "a@test.com", "code": sent_codes[0][1], "xh": "8206251016", "password": "pw"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["registered"])

    # ------------------------------------------------------------ 通知邮件
    def _punch_log(self, status="success", **kw):
        now = now_ts()
        row = dict(
            account_id=1, user_id=1, ts=now, day=datetime.now(scheduler.SH).strftime("%Y-%m-%d"),
            trigger="auto", status=status, message="打卡成功" if status == "success" else "失败原因",
            detail="{}",
        )
        row.update(kw)
        lid = db.execute(
            "INSERT INTO punch_logs(account_id, user_id, ts, day, trigger, status, message, detail) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (row["account_id"], row["user_id"], row["ts"], row["day"], row["trigger"],
             row["status"], row["message"], row["detail"]),
        )
        return db.query_one("SELECT * FROM punch_logs WHERE id=?", (lid,))

    def test_notify_punch_result_rules(self):
        self._register("n1@test.com", "8206251016")
        uid = db.query_one("SELECT id FROM users")["id"]
        acc = {"user_id": uid, "xh": "8206251016", "label": "张三"}
        calls = []

        def fake_notice(to, name, status, message, when_text, day):
            calls.append((to, name, status, message))
            return True

        with mock.patch.object(mailer, "smtp_configured", return_value=True), \
             mock.patch.object(mailer, "send_punch_notice", side_effect=fake_notice):
            # 成功 → 发
            self.assertTrue(notify.notify_punch_result(acc, self._punch_log("success")))
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][0], "n1@test.com")
            self.assertEqual(calls[0][2], "success")
            self.assertIn("张三", calls[0][1])

            # 失败但不是最终失败（还会自动重试）→ 不发
            self.assertFalse(notify.notify_punch_result(acc, self._punch_log("failed"), final_failure=False))
            self.assertEqual(len(calls), 1)

            # 失败且自动重试用完 → 发
            self.assertTrue(notify.notify_punch_result(acc, self._punch_log("failed"), final_failure=True))
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[1][2], "failed")

            # skipped 不发
            self.assertFalse(notify.notify_punch_result(acc, self._punch_log("skipped")))

            # 用户关了通知 → 不发
            db.execute("UPDATE users SET notify_punch=0 WHERE id=?", (uid,))
            self.assertFalse(notify.notify_punch_result(acc, self._punch_log("success")))
            db.execute("UPDATE users SET notify_punch=1 WHERE id=?", (uid,))
            self.assertEqual(len(calls), 2)

        # 没配 SMTP → 不发
        with mock.patch.object(mailer, "smtp_configured", return_value=False), \
             mock.patch.object(mailer, "send_punch_notice", side_effect=fake_notice):
            self.assertFalse(notify.notify_punch_result(acc, self._punch_log("success")))
        self.assertEqual(len(calls), 2)

        # 发信抛异常 → 吞掉返回 False，不往外炸
        with mock.patch.object(mailer, "smtp_configured", return_value=True), \
             mock.patch.object(mailer, "send_punch_notice", side_effect=RuntimeError("boom")):
            self.assertFalse(notify.notify_punch_result(acc, self._punch_log("success")))

    # ------------------------------------------------------------ 调度：并发 + 通知
    def test_scheduler_runs_due_accounts_concurrently(self):
        self._register("c1@test.com", "8206251016")
        for i in range(4):
            self._add_account(xh=f"xh{i}", label=f"a{i}")

        runs = []
        lock = threading.Lock()

        def fake_run(acc, trigger="auto"):
            time.sleep(0.3)
            with lock:
                runs.append(acc["id"])
            now = now_ts()
            return self._punch_log("success", account_id=acc["id"], user_id=acc["user_id"], ts=now)

        dispatched = []
        old_conc = config.PUNCH_CONCURRENCY
        config.PUNCH_CONCURRENCY = 4
        try:
            with mock.patch.object(scheduler, "run_punch", side_effect=fake_run), \
                 mock.patch.object(scheduler, "_dispatch_notify",
                                   side_effect=lambda acc, log, ff: dispatched.append((acc["id"], log["status"], ff))):
                t0 = time.time()
                scheduler.tick()
                cost = time.time() - t0
        finally:
            config.PUNCH_CONCURRENCY = old_conc

        expected_ids = sorted(a["id"] for a in db.query("SELECT id FROM accounts WHERE enabled=1"))
        self.assertEqual(len(expected_ids), 4)
        self.assertEqual(sorted(runs), expected_ids)
        # 4 个账号每个睡 0.3 秒：串行要 1.2 秒，并发应该 ~0.3 秒
        self.assertLess(cost, 0.9)
        self.assertEqual(len(dispatched), 4)
        self.assertTrue(all(x[1] == "success" and x[2] is False for x in dispatched))

    def test_scheduler_marks_final_failure_for_notify(self):
        self._register("f1@test.com", "8206251016")
        acc = self._add_account()

        sent = []

        def fake_run(acc, trigger="auto"):
            return self._punch_log("failed", account_id=acc["id"], user_id=acc["user_id"])

        with mock.patch.object(scheduler, "run_punch", side_effect=fake_run), \
             mock.patch.object(scheduler, "_dispatch_notify",
                               side_effect=lambda a, log, ff: sent.append(ff)):
            scheduler.tick()          # 第 1 次失败：还会重试 → 不是最终失败
            self.assertEqual(sent, [False])
            db.execute("UPDATE punch_logs SET ts=ts-301")
            scheduler.tick()          # 第 2 次失败
            self.assertEqual(sent, [False, False])
            self.assertEqual(
                db.query_one("SELECT COUNT(*) AS c FROM punch_logs WHERE account_id=?", (acc["id"],))["c"], 2
            )
            db.execute("UPDATE punch_logs SET ts=ts-301 WHERE id=(SELECT MAX(id) FROM punch_logs)")
            scheduler.tick()          # 第 3 次失败：自动重试用完 → 最终失败
            self.assertEqual(sent, [False, False, True])

    # ------------------------------------------------------------ gzip / 清理
    def test_gzip_and_admin_system_info(self):
        r = self.client.get("/api/dorms", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("content-encoding"), "gzip")

        self._register("boss@test.com", "8206251016")
        d = self.client.get("/api/admin/users").json()
        self.assertEqual(d["system"]["smtp_ok"], False)
        self.assertEqual(d["system"]["mock"], True)
        self.assertGreaterEqual(d["system"]["punch_concurrency"], 1)
        self.assertEqual(d["system"]["log_retention_days"], config.LOG_RETENTION_DAYS)

    def test_housekeeping_prunes_expired_rows(self):
        now = 2_000_000_000
        db.execute("INSERT INTO login_codes(email, code, created_at, expires_at, used) VALUES(?,?,?,?,0)",
                   ("x@test.com", "123456", now - 90000, now - 2 * 86400))
        db.execute("INSERT INTO login_codes(email, code, created_at, expires_at, used) VALUES(?,?,?,?,0)",
                   ("y@test.com", "123456", now, now + 600))
        db.execute("INSERT INTO sessions(token, user_id, created_at, expires_at) VALUES(?,?,?,?)",
                   ("oldtok", 1, now - 90000, now - 10))
        db.execute("INSERT INTO sessions(token, user_id, created_at, expires_at) VALUES(?,?,?,?)",
                   ("newtok", 1, now, now + 86400))
        db.execute("INSERT INTO punch_logs(account_id, user_id, ts, day, trigger, status, message, detail) "
                   "VALUES(1,1,?,'2026-01-01','auto','success','m','{}')", (now - 200 * 86400,))
        db.execute("INSERT INTO punch_logs(account_id, user_id, ts, day, trigger, status, message, detail) "
                   "VALUES(1,1,?,'2027-01-01','auto','success','m','{}')", (now - 10 * 86400,))

        res = db.housekeeping(180, now_ts=now)
        self.assertEqual(res["login_codes"], 1)
        self.assertEqual(res["sessions"], 1)
        self.assertEqual(res["logs"], 1)
        self.assertEqual(db.query_one("SELECT COUNT(*) AS c FROM sessions")["c"], 1)
        self.assertEqual(db.query_one("SELECT COUNT(*) AS c FROM punch_logs")["c"], 1)
        # 0 = 永久保留，不删打卡记录
        self.assertEqual(db.housekeeping(0, now_ts=now)["logs"], 0)
        self.assertEqual(db.query_one("SELECT COUNT(*) AS c FROM punch_logs")["c"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
