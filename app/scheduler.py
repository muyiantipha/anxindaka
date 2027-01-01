"""定时任务：每 30 秒看一眼有没有到点该打卡的账号。

规则（对齐用户要求“不卡点，早点打掉”，默认 21:00）：
- 账号启用、当前时间已过当天的“随机目标时刻”
- 随机目标时刻：在 [punch_time, punch_time_end] 这个时间段里按 (账号, 日期) 抽一个精确到秒的时刻，
  同一天每次 tick 抽到的都一样（seed 固定），第二天重新抽；punch_time_end 为空 = 就在 punch_time 那一秒
- 今天还没有 success / skipped 的日志
- 当天自动尝试不超过 3 次，两次之间至少隔 5 分钟（避免疯狂重试把学工账号搞封）
"""
from __future__ import annotations

import random
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler

from . import config, db, mailer, notify
from .punch import run_punch

try:
    SH = ZoneInfo("Asia/Shanghai")
except Exception:  # 精简版 Linux 镜像里可能没装 tzdata，退回固定 UTC+8
    from datetime import timedelta, timezone

    SH = timezone(timedelta(hours=8))

MAX_AUTO_ATTEMPTS = 3
COOLDOWN_SECONDS = 5 * 60

_sched: BackgroundScheduler | None = None
_tick_lock = threading.Lock()
_last_prune_day: str | None = None


def _parse_hm(s: str) -> int:
    hh, mm = (s or "21:00").split(":")[:2]
    return int(hh) * 60 + int(mm)


def daily_target_seconds(acc: dict, day: str) -> int:
    """当天这个账号的随机目标时刻（从 0 点起的秒数）。

    [punch_time, punch_time_end] 闭区间内均匀抽一秒，seed 用 (账号 id, 日期)，
    所以同一天里反复 tick 都是同一个时刻（不会每次重抽一直拖），跨天会换一个新时刻。
    punch_time_end 为空或早于开始时间 → 不随机，就在 punch_time:00 那一秒。
    """
    start = _parse_hm(acc["punch_time"]) * 60
    end_raw = (acc.get("punch_time_end") or "").strip()
    end = _parse_hm(end_raw) * 60 if end_raw else start
    if end <= start:
        return start
    rng = random.Random(f"axdk|{acc['id']}|{day}")
    return rng.randrange(start, end + 1)


def tick() -> None:
    """跑一轮检查。单独拿出来方便测试。

    同一时刻只允许一个 tick 在跑（后台 30 秒定时和外部 /api/cron/tick 可能撞上）。
    """
    if not _tick_lock.acquire(blocking=False):
        return
    try:
        _tick_once()
    finally:
        _tick_lock.release()


def _dispatch_notify(acc: dict, log: dict | None, final_failure: bool) -> None:
    """异步发打卡结果通知邮件（单独开线程，别让发信拖慢打卡）。没配 SMTP 直接跳过。"""
    if not log:
        return
    try:
        if not mailer.smtp_configured():
            return
    except Exception:  # noqa: BLE001
        return
    try:
        threading.Thread(
            target=notify.notify_punch_result,
            args=(acc, log, final_failure),
            daemon=True,
            name="axdk-notify",
        ).start()
    except Exception:  # noqa: BLE001
        traceback.print_exc()


def _punch_one(acc: dict) -> None:
    """给一个到点的账号打一次自动卡；成功后 / 最后一次失败后发通知邮件。"""
    try:
        log = run_punch(acc, trigger="auto")
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return
    try:
        status = (log or {}).get("status")
        if status not in ("success", "failed"):
            return
        final_failure = False
        if status == "failed":
            day = (log or {}).get("day") or datetime.now(SH).strftime("%Y-%m-%d")
            row = db.query_one(
                "SELECT COUNT(*) AS c FROM punch_logs WHERE account_id=? AND day=? AND trigger='auto'",
                (acc["id"], day),
            )
            final_failure = bool(row) and int(row["c"]) >= MAX_AUTO_ATTEMPTS
        _dispatch_notify(acc, log, final_failure)
    except Exception:  # noqa: BLE001
        traceback.print_exc()


def _maybe_housekeeping(day: str) -> None:
    """每天第一次 tick 时顺手清一次过期验证码 / 会话 / 超期的旧打卡记录。"""
    global _last_prune_day
    if _last_prune_day == day:
        return
    _last_prune_day = day
    try:
        db.housekeeping(config.LOG_RETENTION_DAYS)
    except Exception:  # noqa: BLE001
        traceback.print_exc()


def _tick_once() -> None:
    now = datetime.now(SH)
    day = now.strftime("%Y-%m-%d")
    now_sec = now.hour * 3600 + now.minute * 60 + now.second
    _maybe_housekeeping(day)

    # 注册预建、还没填位置的账号（经纬度 0,0）不参与自动打卡
    rows = db.query("SELECT * FROM accounts WHERE enabled=1 AND NOT (ABS(lat) < 1 AND ABS(lng) < 1)")
    due: list[dict] = []
    for acc in rows:
        try:
            if now_sec < daily_target_seconds(acc, day):
                continue
            logs = db.query(
                "SELECT * FROM punch_logs WHERE account_id=? AND day=? ORDER BY id",
                (acc["id"], day),
            )
            if any(l["status"] in ("success", "skipped") for l in logs):
                continue
            auto = [l for l in logs if l["trigger"] == "auto"]
            if len(auto) >= MAX_AUTO_ATTEMPTS:
                continue
            if auto:
                last_ts = auto[-1]["ts"]
                if now.timestamp() - last_ts < COOLDOWN_SECONDS:
                    continue
            due.append(acc)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    if not due:
        return
    workers = min(max(1, int(getattr(config, "PUNCH_CONCURRENCY", 4) or 1)), len(due))
    if workers <= 1:
        for acc in due:
            _punch_one(acc)
        return
    # 多个账号同一时刻到点：并发打（同一个账号有 per-account 锁，永远串行不重复提交）
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="axdk-punch") as pool:
        list(pool.map(_punch_one, due))


def start() -> None:
    global _sched
    if _sched is not None:
        return
    _sched = BackgroundScheduler(timezone="Asia/Shanghai")
    _sched.add_job(tick, "interval", seconds=30, id="punch_tick", max_instances=1, coalesce=True)
    _sched.start()


def shutdown() -> None:
    global _sched
    if _sched is not None:
        try:
            _sched.shutdown(wait=False)
        except Exception:  # noqa: BLE001
            pass
        _sched = None
