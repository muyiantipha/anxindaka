"""一次平安打卡的完整编排 + 落库日志。

流程（真实模式，对应 H5 打卡页的 submitPadk / doDk）：

  1. CAS 登录 → SSO 换 token
  2. queryKqDkbc(dklb) 查状态：
       sfydk=1        → 今日已打卡（skipped）
       sfmdk=1        → 系统标记无需打卡（skipped）
       kdk=false      → 当前不可打卡，bkyy 是原因（failed）
  3. jcqqwzsjsfndk(jd, wd) 看是否在考勤范围
       canDk=false 且不是 bxwz → 不在范围（failed）
  4. xspadk 提交：jd/wd/dkbc/dkNonce/accuracy/dwsj/dwly/wxCode
  5. 成功 code=200 → success
"""
from __future__ import annotations

import json
import math
import random
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import config, db
from .crypto import decrypt_str
from .zhxg import ZhxgClient, ZhxgError

try:
    SH = ZoneInfo("Asia/Shanghai")
except Exception:  # 精简版 Linux 镜像里可能没装 tzdata，退回固定 UTC+8
    SH = timezone(timedelta(hours=8))

STATUS_LABEL = {
    "success": "打卡成功",
    "skipped": "今日已打卡",
    "failed": "打卡失败",
}


def now_ts() -> int:
    return int(time.time())


def _day_str(ts: int) -> str:
    return datetime.fromtimestamp(ts, SH).strftime("%Y-%m-%d")


def _truthy(v) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "yes")


def _jitter_point(lat: float, lng: float, max_m: float = 100.0) -> tuple[float, float]:
    """在以 (lat, lng) 为圆心、max_m 米为半径的圆内随机取一点（让每天坐标不完全一样）。"""
    r = max_m * math.sqrt(random.random())
    theta = random.uniform(0, 2 * math.pi)
    dlat = r * math.cos(theta) / 111320.0
    dlng = r * math.sin(theta) / (111320.0 * math.cos(math.radians(lat)))
    return round(lat + dlat, 6), round(lng + dlng, 6)


def _do_real_punch(acc: dict) -> tuple[str, str, dict]:
    """真实跑一遍打卡流程，返回 (status, message, detail)。"""
    detail: dict = {}
    dklb = acc.get("dk_type") or "PA"
    client = ZhxgClient()
    try:
        password = decrypt_str(acc["password_enc"])
        client.login(acc["xh"], password)

        st = client.query_dk(dklb)
        detail["query"] = st

        if _truthy(st.get("sfydk")):
            return "skipped", "今日已打卡，无需重复", detail
        if _truthy(st.get("sfmdk")):
            return "skipped", "系统标记无需打卡", detail
        if st.get("kdk") in (False, 0, "0", "false", "False"):
            return "failed", str(st.get("bkyy") or "当前不可打卡"), detail

        lat0, lng0 = float(acc["lat"]), float(acc["lng"])
        # 每次在宿舍基点周围 100 米内随机抖一个点，别天天同一个坐标
        lat, lng = _jitter_point(lat0, lng0)
        detail["point"] = {"lat": lat, "lng": lng}
        chk = client.check_location(lng, lat, dklb)
        detail["check_location"] = chk
        if not _truthy(chk.get("canDk")) and not _truthy(chk.get("bxwz")):
            # 随机点没中就用账号里填的基点再试一次
            chk = client.check_location(lng0, lat0, dklb)
            detail["check_location_base"] = chk
            if _truthy(chk.get("canDk")) or _truthy(chk.get("bxwz")):
                lat, lng = lat0, lng0
                detail["point"] = {"lat": lat0, "lng": lng0, "fallback": True}
            else:
                return "failed", "不在考勤范围内：" + str(chk.get("msg") or ""), detail

        # dwsj 用服务器时间校正（前端是 locatedAt + (fwqsj - Date.now())）
        # 其余字段对齐 H5 普通浏览器打卡（doDk）实际提交的值：
        #   dwly=navigator（浏览器定位；另两种取值 navigator-coarse / miniprogram）
        #   dkdz/dksf/dkcs = 逆地理编码出来的地址 / 省 / 市+区
        def _submit(ticket: dict) -> dict:
            fwqsj = 0.0
            try:
                fwqsj = float(ticket.get("fwqsj") or 0)
            except Exception:  # noqa: BLE001
                fwqsj = 0.0
            offset = (fwqsj - time.time() * 1000) if fwqsj > 0 else 0.0
            dwsj = int(time.time() * 1000 + offset)
            return client.submit_padk(
                jd=lng,
                wd=lat,
                dkbc=ticket.get("dkbc"),
                dk_nonce=str(ticket.get("dkNonce") or ""),
                accuracy=30,
                dwsj=dwsj,
                dwly="navigator",
                wx_code="",
                dkdz=str(acc.get("address") or "中南大学升华学生公寓"),
                dksf="湖南省",
                dkcs="长沙市岳麓区",
            )

        try:
            res = _submit(st)
        except ZhxgError as exc:
            if "请刷新页面后重新打卡" not in str(exc):
                raise
            # H5 遇到这个提示也是刷新状态再打：重新查一次状态、换新 nonce 再提交一次
            st2 = client.query_dk(dklb)
            detail["query_refresh"] = st2
            if _truthy(st2.get("sfydk")):
                return "skipped", "今日已打卡，无需重复", detail
            res = _submit(st2)
        detail["submit"] = res

        code = res.get("code")
        if code is None or str(code) in ("200", "0"):
            return "success", str(res.get("message") or "打卡成功"), detail
        return "failed", str(res.get("message") or f"打卡接口返回 code={code}"), detail

    except ZhxgError as exc:
        return "failed", str(exc), detail
    finally:
        client.close()


_punch_locks: dict[int, threading.Lock] = {}
_punch_locks_guard = threading.Lock()


def _account_lock(aid) -> threading.Lock:
    """同一个账号同一时刻只允许跑一次打卡（手动点「立即打卡」和后台自动到点撞上时排队，不重复提交）。"""
    key = int(aid)
    with _punch_locks_guard:
        lk = _punch_locks.get(key)
        if lk is None:
            lk = threading.Lock()
            _punch_locks[key] = lk
        return lk


def run_punch(acc: dict, trigger: str = "manual") -> dict:
    """对 accounts 表的一行执行一次打卡，写入 punch_logs，返回日志行。"""
    with _account_lock(acc["id"]):
        return _run_punch_locked(acc, trigger)


def _run_punch_locked(acc: dict, trigger: str = "manual") -> dict:
    ts = now_ts()
    detail: dict = {}

    if config.MOCK_PUNCH:
        time.sleep(1.0)
        status, message = "success", "模拟打卡成功（演示模式，未连接智慧学工）"
        detail = {"mock": True}
    else:
        try:
            status, message, detail = _do_real_punch(acc)
        except Exception as exc:  # noqa: BLE001
            status = "failed"
            message = f"意外错误：{exc}"
            detail = {"trace": traceback.format_exc()[-1500:]}

    log_id = db.execute(
        "INSERT INTO punch_logs(account_id, user_id, ts, day, trigger, status, message, detail) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (
            acc["id"],
            acc["user_id"],
            ts,
            _day_str(ts),
            trigger,
            status,
            message,
            json.dumps(detail, ensure_ascii=False)[:20000],
        ),
    )
    row = db.query_one("SELECT * FROM punch_logs WHERE id=?", (log_id,))
    return row or {}


def log_to_json(row: dict | None) -> dict | None:
    if not row:
        return None
    point = None
    try:
        dj = json.loads(row.get("detail") or "{}")
        if isinstance(dj, dict):
            point = dj.get("point") or None
    except Exception:  # noqa: BLE001
        pass
    return {
        "id": row["id"],
        "account_id": row["account_id"],
        "ts": row["ts"],
        "time": datetime.fromtimestamp(row["ts"], SH).strftime("%m-%d %H:%M:%S"),
        "day": row["day"],
        "trigger": row["trigger"],
        "status": row["status"],
        "status_label": STATUS_LABEL.get(row["status"], row["status"]),
        "message": row["message"],
        "point": point,
    }
