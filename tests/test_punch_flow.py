"""本地离线测试：不连智慧学工，用假客户端把打卡全流程、随机时间、重试规则跑一遍。

运行：
  .venv\\Scripts\\python.exe -m unittest tests.test_punch_flow -v
"""
from __future__ import annotations

import math
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="axdk_test_punch_")
os.environ["DATA_DIR"] = _TMP
os.environ["PUNCH_MODE"] = "real"
os.environ.setdefault("SECRET_KEY", "test-secret")
# 离线测试不走真实 SMTP（即使项目根目录 .env 里配了发信邮箱）
os.environ["SMTP_HOST"] = ""
os.environ["SMTP_USER"] = ""
os.environ["SMTP_PASSWORD"] = ""

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import config, db, punch, scheduler  # noqa: E402
from app.crypto import encrypt_str  # noqa: E402
from app.zhxg import ZhxgError  # noqa: E402

try:
    SH = ZoneInfo = scheduler.SH
except Exception:  # pragma: no cover
    SH = timezone(timedelta(hours=8))

BASE_LAT, BASE_LNG = 28.158716, 112.935192


def _dist_m(lat1, lng1, lat2, lng2):
    dx = (lat1 - lat2) * 111320.0
    dy = (lng1 - lng2) * 111320.0 * math.cos(math.radians(lat2))
    return math.hypot(dx, dy)


class FakeZhxg:
    """可编排的假智慧学工客户端，记录所有调用。"""

    def __init__(self, *, query=None, check=None, submit=None, login=None):
        self.query_res = query if query is not None else {}
        self.check_fn = check or (lambda jd, wd: {"canDk": True, "bxwz": 0, "msg": ""})
        self.submit_fn = submit or (lambda kw: {"code": 200, "message": "打卡成功"})
        self.login_fn = login
        self.calls = {"login": [], "query": [], "check": [], "submit": []}

    def login(self, xh, password):
        self.calls["login"].append((xh, password))
        if self.login_fn:
            self.login_fn(xh, password)

    def query_dk(self, dklb="PA"):
        self.calls["query"].append(dklb)
        if callable(self.query_res):
            return self.query_res(len(self.calls["query"]))
        return self.query_res

    def check_location(self, jd, wd, dklb="PA"):
        self.calls["check"].append((jd, wd))
        return self.check_fn(jd, wd)

    def submit_padk(self, **kw):
        self.calls["submit"].append(kw)
        return self.submit_fn(kw)

    def close(self):
        pass


class PunchFlowTest(unittest.TestCase):
    def setUp(self):
        config.MOCK_PUNCH = False
        db.init_db()
        db.execute("DELETE FROM punch_logs")
        db.execute("DELETE FROM accounts")
        self.now_ms = int(time.time() * 1000)
        self.ticket = {
            "kdk": True, "sfydk": 0, "sfmdk": 0, "dkbc": "2026-12-31 20:00-23:30",
            "dkNonce": "N1", "fwqsj": self.now_ms,
        }
        self.acc_id = self._add_account()

    def _add_account(self, **kw):
        now = int(time.time())
        row = dict(
            user_id=1, label="", xh="8206251016", password_enc=encrypt_str("pw"),
            dk_type="PA", lat=BASE_LAT, lng=BASE_LNG, address="中南大学升华学生公寓",
            punch_time="20:05", punch_time_end="20:55", enabled=1, created_at=now, updated_at=now,
        )
        row.update(kw)
        aid = db.execute(
            "INSERT INTO accounts(user_id, label, xh, password_enc, dk_type, lat, lng, address, "
            "punch_time, punch_time_end, enabled, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (row["user_id"], row["label"], row["xh"], row["password_enc"], row["dk_type"], row["lat"],
             row["lng"], row["address"], row["punch_time"], row["punch_time_end"], row["enabled"],
             row["created_at"], row["updated_at"]),
        )
        return aid

    def _acc(self):
        return db.query_one("SELECT * FROM accounts WHERE id=?", (self.acc_id,))

    def _run(self, fake, trigger="auto"):
        with mock.patch.object(punch, "ZhxgClient", lambda *a, **k: fake):
            return punch.run_punch(self._acc(), trigger=trigger)

    # ------------------------------------------------------------------ 正常成功
    def test_success_flow_and_payload(self):
        fake = FakeZhxg(query=self.ticket)
        row = self._run(fake)
        self.assertEqual(row["status"], "success")
        self.assertEqual(row["message"], "打卡成功")
        self.assertEqual(len(fake.calls["submit"]), 1)
        kw = fake.calls["submit"][0]
        self.assertEqual(kw["dkbc"], "2026-12-31 20:00-23:30")
        self.assertEqual(kw["dk_nonce"], "N1")
        self.assertEqual(kw["wx_code"], "")
        self.assertEqual(kw["dwly"], "navigator")
        self.assertEqual(kw["dksf"], "湖南省")
        self.assertEqual(kw["dkcs"], "长沙市岳麓区")
        self.assertEqual(kw["dkdz"], "中南大学升华学生公寓")
        self.assertEqual(kw["accuracy"], 30)
        self.assertLessEqual(_dist_m(kw["wd"], kw["jd"], BASE_LAT, BASE_LNG), 100.5)
        self.assertLess(abs(kw["dwsj"] - int(time.time() * 1000)), 5000)
        j = punch.log_to_json(row)
        self.assertEqual(j["status_label"], "打卡成功")
        p = j["point"]
        self.assertIsNotNone(p)
        self.assertLessEqual(_dist_m(p["lat"], p["lng"], BASE_LAT, BASE_LNG), 100.5)

    # ------------------------------------------------------------------ 抖点没中退回基点
    def test_jitter_falls_back_to_base(self):
        def check(jd, wd):
            hit = abs(jd - BASE_LNG) < 1e-9 and abs(wd - BASE_LAT) < 1e-9
            return {"canDk": hit, "bxwz": 0, "msg": "" if hit else "不在考勤范围内"}

        fake = FakeZhxg(query=self.ticket, check=check)
        row = self._run(fake)
        self.assertEqual(row["status"], "success")
        self.assertEqual(len(fake.calls["check"]), 2)
        kw = fake.calls["submit"][0]
        self.assertEqual((kw["wd"], kw["jd"]), (BASE_LAT, BASE_LNG))
        self.assertTrue(row["detail"] and "fallback" in row["detail"])

    # ------------------------------------------------------------------ 都不在范围
    def test_out_of_range_fails_without_submit(self):
        fake = FakeZhxg(query=self.ticket, check=lambda jd, wd: {"canDk": False, "bxwz": 0, "msg": "不在考勤范围内"})
        row = self._run(fake)
        self.assertEqual(row["status"], "failed")
        self.assertIn("不在考勤范围内", row["message"])
        self.assertEqual(fake.calls["submit"], [])
        self.assertEqual(len(fake.calls["check"]), 2)

    # ------------------------------------------------------------------ 已打卡 / 无需打卡 / 未到时间
    def test_skip_conditions(self):
        for key, val, expect_msg in (("sfydk", 1, "已打卡"), ("sfmdk", 1, "无需打卡")):
            t = dict(self.ticket, **{key: val})
            fake = FakeZhxg(query=t)
            row = self._run(fake)
            self.assertEqual(row["status"], "skipped")
            self.assertIn(expect_msg, row["message"])
            self.assertEqual(fake.calls["check"], [])
            self.assertEqual(fake.calls["submit"], [])

    def test_kdk_false_blocks(self):
        t = dict(self.ticket, kdk=False, bkyy="未到打卡时间")
        fake = FakeZhxg(query=t)
        row = self._run(fake)
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["message"], "未到打卡时间")
        self.assertEqual(fake.calls["check"], [])

    def test_kdk_string_zero_blocks(self):
        for bad in ("0", "false", 0):
            t = dict(self.ticket, kdk=bad, bkyy="当前不可打卡")
            fake = FakeZhxg(query=t)
            row = self._run(fake)
            self.assertEqual(row["status"], "failed")
            self.assertEqual(fake.calls["submit"], [])

    # ------------------------------------------------------------------ 提交被拒
    def test_submit_rejected_mp_only(self):
        def submit(kw):
            raise ZhxgError("请在微信小程序中打卡")

        fake = FakeZhxg(query=self.ticket, submit=submit)
        row = self._run(fake)
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["message"], "请在微信小程序中打卡")
        detail = __import__("json").loads(row["detail"])
        self.assertIn("query", detail)

    def test_submit_code_non_200(self):
        fake = FakeZhxg(query=self.ticket, submit=lambda kw: {"code": 500, "message": "打卡失败：超出范围"})
        row = self._run(fake)
        self.assertEqual(row["status"], "failed")
        self.assertIn("超出范围", row["message"])

    # ------------------------------------------------------------------ 过期凭证自动刷新重试
    def test_refresh_retry_on_stale_ticket(self):
        n = {"submit": 0}

        def submit(kw):
            n["submit"] += 1
            if n["submit"] == 1:
                raise ZhxgError("请刷新页面后重新打卡")
            return {"code": 200, "message": "打卡成功"}

        def query(i):
            return dict(self.ticket, dkNonce=f"N{i}")

        fake = FakeZhxg(query=query, submit=submit)
        row = self._run(fake)
        self.assertEqual(row["status"], "success")
        self.assertEqual(len(fake.calls["submit"]), 2)
        self.assertEqual(fake.calls["submit"][1]["dk_nonce"], "N2")
        self.assertEqual(len(fake.calls["query"]), 2)

    # ------------------------------------------------------------------ 登录失败
    def test_login_error(self):
        def login(xh, pw):
            raise ZhxgError("统一身份认证登录失败，没拿到单点登录凭据")

        fake = FakeZhxg(query=self.ticket, login=login)
        row = self._run(fake)
        self.assertEqual(row["status"], "failed")
        self.assertIn("统一身份认证登录失败", row["message"])
        self.assertEqual(fake.calls["query"], [])

    # ------------------------------------------------------------------ 异常兜底
    def test_unexpected_exception(self):
        def submit(kw):
            raise ValueError("boom")

        fake = FakeZhxg(query=self.ticket, submit=submit)
        row = self._run(fake)
        self.assertEqual(row["status"], "failed")
        self.assertIn("意外错误", row["message"])

    # ------------------------------------------------------------------ 抖动点分布
    def test_jitter_points(self):
        pts = [punch._jitter_point(BASE_LAT, BASE_LNG) for _ in range(500)]
        for lat, lng in pts:
            self.assertLessEqual(_dist_m(lat, lng, BASE_LAT, BASE_LNG), 100.5)
        self.assertGreater(len(set(pts)), 400)

    # ------------------------------------------------------------------ 随机目标时刻
    def test_daily_target_seconds(self):
        acc = {"id": 1, "punch_time": "20:05", "punch_time_end": "20:55"}
        lo, hi = 20 * 3600 + 5 * 60, 20 * 3600 + 55 * 60
        vals = [scheduler.daily_target_seconds(acc, f"2026-12-{d:02d}") for d in range(1, 32)]
        for v in vals:
            self.assertGreaterEqual(v, lo)
            self.assertLessEqual(v, hi)
        self.assertEqual(scheduler.daily_target_seconds(acc, "2026-12-31"), vals[-1])
        self.assertGreater(len(set(vals)), 10)
        # 只填开始时间 → 准点
        self.assertEqual(scheduler.daily_target_seconds({"id": 2, "punch_time": "21:00", "punch_time_end": ""}, "2026-12-31"), 21 * 3600)
        # 结束早于开始 → 按开始时间
        self.assertEqual(scheduler.daily_target_seconds({"id": 2, "punch_time": "21:00", "punch_time_end": "20:00"}, "2026-12-31"), 21 * 3600)


class FakeDatetime:
    CUR: datetime = None  # type: ignore

    @classmethod
    def now(cls, tz=None):
        return cls.CUR.astimezone(tz) if tz else cls.CUR


class SchedulerTest(unittest.TestCase):
    def setUp(self):
        config.MOCK_PUNCH = False
        db.init_db()
        db.execute("DELETE FROM punch_logs")
        db.execute("DELETE FROM accounts")
        self.runs = []
        self.status = "success"

        def fake_run(acc, trigger="auto"):
            self.runs.append((acc["id"], trigger))
            ts = int(FakeDatetime.CUR.timestamp())
            day = FakeDatetime.CUR.strftime("%Y-%m-%d")
            lid = db.execute(
                "INSERT INTO punch_logs(account_id, user_id, ts, day, trigger, status, message, detail) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (acc["id"], acc["user_id"], ts, day, trigger, self.status, "m", "{}"),
            )
            return db.query_one("SELECT * FROM punch_logs WHERE id=?", (lid,))

        self.patch_dt = mock.patch.object(scheduler, "datetime", FakeDatetime)
        self.patch_run = mock.patch.object(scheduler, "run_punch", fake_run)
        self.patch_dt.start()
        self.patch_run.start()

    def tearDown(self):
        self.patch_run.stop()
        self.patch_dt.stop()

    def _acc(self, **kw):
        now = int(time.time())
        row = dict(user_id=1, label="", xh="x1", password_enc=encrypt_str("pw"), dk_type="PA",
                   lat=BASE_LAT, lng=BASE_LNG, address="", punch_time="20:05", punch_time_end="20:55",
                   enabled=1, created_at=now, updated_at=now)
        row.update(kw)
        aid = db.execute(
            "INSERT INTO accounts(user_id, label, xh, password_enc, dk_type, lat, lng, address, "
            "punch_time, punch_time_end, enabled, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (row["user_id"], row["label"], row["xh"], row["password_enc"], row["dk_type"], row["lat"],
             row["lng"], row["address"], row["punch_time"], row["punch_time_end"], row["enabled"],
             row["created_at"], row["updated_at"]),
        )
        return db.query_one("SELECT * FROM accounts WHERE id=?", (aid,))

    def _at(self, acc, delta_s):
        day = "2026-12-31"
        tgt = scheduler.daily_target_seconds(acc, day)
        base = datetime(2026, 12, 31, tzinfo=SH)
        FakeDatetime.CUR = base + timedelta(seconds=tgt + delta_s)

    def test_not_before_target(self):
        acc = self._acc()
        self._at(acc, -1)
        scheduler.tick()
        self.assertEqual(self.runs, [])

    def test_runs_at_target_then_skips_after_success(self):
        acc = self._acc()
        self._at(acc, 0)
        scheduler.tick()
        self.assertEqual(self.runs, [(acc["id"], "auto")])
        self._at(acc, 30)
        scheduler.tick()
        self.assertEqual(len(self.runs), 1)

    def test_retry_limit_and_cooldown(self):
        acc = self._acc()
        self.status = "failed"
        self._at(acc, 0)
        scheduler.tick()          # 第 1 次
        self._at(acc, 60)
        scheduler.tick()          # 冷却中，不打
        self.assertEqual(len(self.runs), 1)
        self._at(acc, 300)
        scheduler.tick()          # 第 2 次
        self.assertEqual(len(self.runs), 2)
        self._at(acc, 599)
        scheduler.tick()          # 冷却中
        self.assertEqual(len(self.runs), 2)
        self._at(acc, 601)
        scheduler.tick()          # 第 3 次
        self.assertEqual(len(self.runs), 3)
        self._at(acc, 1200)
        scheduler.tick()          # 超过 3 次不再打
        self.assertEqual(len(self.runs), 3)

    def test_disabled_and_unset_location_not_run(self):
        self._acc(enabled=0)
        self._acc(xh="x2", lat=0.0, lng=0.0)
        FakeDatetime.CUR = datetime(2026, 12, 31, 23, 0, tzinfo=SH)
        scheduler.tick()
        self.assertEqual(self.runs, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
