"""发邮件：登录验证码、自动打卡结果通知（不配 SMTP 也行：验证码会作为 dev_code 直接回给页面）。"""
from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage

from . import config


def smtp_configured() -> bool:
    return bool(config.SMTP_HOST and config.SMTP_USER)


def send_mail(to: str, subject: str, body: str) -> bool:
    """发一封纯文本邮件；没配 SMTP 返回 False，发信异常直接抛出交给调用方处理。"""
    if not smtp_configured():
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = config.SMTP_FROM
    msg["To"] = to
    msg.set_content(body)

    if config.SMTP_USE_SSL:
        with smtplib.SMTP_SSL(
            config.SMTP_HOST, config.SMTP_PORT, context=ssl.create_default_context(), timeout=15
        ) as s:
            s.login(config.SMTP_USER, config.SMTP_PASSWORD)
            s.send_message(msg)
    else:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=15) as s:
            s.starttls()
            s.login(config.SMTP_USER, config.SMTP_PASSWORD)
            s.send_message(msg)
    return True


def send_login_code(to: str, code: str) -> bool:
    if not smtp_configured():
        return False
    return send_mail(
        to,
        f"{config.APP_NAME} 登录验证码：{code}",
        f"你的登录验证码是：{code}\n\n"
        f"10 分钟内有效。如果不是你本人操作，忽略这封邮件即可。\n",
    )


def send_punch_notice(to: str, account_name: str, status: str, message: str, when_text: str,
                      day: str) -> bool:
    """给用户发「今天打卡成功了 / 自动重试都用完还是失败」的通知邮件。"""
    if not smtp_configured():
        return False
    if status == "success":
        subject = f"{config.APP_NAME} 打卡成功：{day} {account_name}"
        head = f"你的账号「{account_name}」今天（{day}）已经自动打卡成功。\n"
        tail = "今天不用再操心了，也可以打开控制台查看打卡记录。\n"
    else:
        subject = f"{config.APP_NAME} 打卡失败，请尽快手动处理：{day} {account_name}"
        head = (
            f"你的账号「{account_name}」今天（{day}）自动打卡没有成功，"
            f"自动重试次数已经用完。\n"
            f"请尽快打开控制台点「立即打卡」，或者自己登录智慧学工手动打卡。\n"
        )
        tail = ""
    body = (
        f"{head}\n"
        f"时间：{when_text}\n"
        f"结果：{message or ('打卡成功' if status == 'success' else '打卡失败')}\n\n"
        f"{tail}"
        f"—— 这是{config.APP_NAME}自动发出的通知，可在控制台关闭「打卡结果邮件通知」。\n"
    )
    return send_mail(to, subject, body)
