"""自动打卡结果邮件通知：成功一次提醒；当天自动重试都用完仍失败，再发一封让用户手动处理。"""
from __future__ import annotations

from . import db, mailer
from .punch import log_to_json


def _account_name(acc: dict) -> str:
    label = (acc.get("label") or "").strip()
    xh = str(acc.get("xh") or "").strip()
    if label and xh and label != xh:
        return f"{label}（{xh}）"
    return label or (f"学号 {xh}" if xh else "托管账号")


def notify_punch_result(acc: dict, log: dict | None, final_failure: bool = False) -> bool:
    """按用户设置发打卡结果通知；发了返回 True，没发（关掉了 / 没配 SMTP / 不需要通知）返回 False。

    只通知两种情况：
      - status == "success"：今天打成功了
      - status == "failed" 且 final_failure=True：当天自动重试次数已用完，还是失败
    skipped（今天早就打过）与「失败但还会自动重试」不发，避免刷屏。
    """
    if not log:
        return False
    status = log.get("status")
    if status == "success":
        pass
    elif status == "failed" and final_failure:
        pass
    else:
        return False

    user = db.query_one("SELECT email, notify_punch FROM users WHERE id=?", (acc["user_id"],))
    if not user or not user.get("notify_punch"):
        return False
    if not mailer.smtp_configured():
        return False

    lj = log_to_json(log) or {}
    try:
        sent = mailer.send_punch_notice(
            user["email"],
            _account_name(acc),
            status,
            str(log.get("message") or ""),
            str(lj.get("time") or ""),
            str(log.get("day") or lj.get("day") or ""),
        )
        return bool(sent)
    except Exception as exc:  # noqa: BLE001
        print(f"[notify] 发通知邮件失败（{user.get('email')}）：{exc}")
        return False
