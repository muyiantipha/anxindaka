"""全局配置：从项目根目录 .env 读取，缺省值适用于本机演示。"""
from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    p = BASE_DIR / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


_load_dotenv()

# 数据目录：默认项目下的 data/；云平台上用 DATA_DIR 指到挂载盘（例如 /data）
DATA_DIR = Path(os.environ.get("DATA_DIR") or (BASE_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


APP_NAME = os.environ.get("APP_NAME", "安心打卡")
PORT = int(os.environ.get("PORT", "8787") or 8787)

# 打卡模式：real（默认）= 真的登录智慧学工提交打卡；mock = 演示模式（不联网，只写一条模拟成功记录）
# 2026-12-31 起默认切到真实打卡：旧的 MOCK_PUNCH 环境变量不再读取（云平台残留的 MOCK_PUNCH=1 会被忽略），
# 真想回演示模式就在环境变量里设 PUNCH_MODE=mock
MOCK_PUNCH = (os.environ.get("PUNCH_MODE") or "real").strip().lower() == "mock"

# 可登录邮箱白名单（逗号分隔；留空 = 不限制，任何邮箱都能注册）
ALLOWED_EMAILS = [e.strip().lower() for e in os.environ.get("ALLOWED_EMAILS", "").split(",") if e.strip()]

# 站长（管理员）邮箱：逗号分隔。管理员登录后能打开 /admin 看全部注册用户和打卡情况。
# 留空 = 最早注册的那个用户（id 最小的邮箱，也就是建站的人）自动就是管理员。
ADMIN_EMAILS = [e.strip().lower() for e in os.environ.get("ADMIN_EMAILS", "").split(",") if e.strip()]


def _env_int(name: str, default: int) -> int:
    v = (os.environ.get(name) or "").strip()
    if not v:
        return default
    try:
        return int(v)
    except ValueError:
        return default


# 注册上限：全站最多允许注册多少个用户（0 = 不限制）。名额满了以后新邮箱不能再注册，老用户照常登录。
# 新邮箱注册时必须填正确的学号 + 统一身份认证密码（会真的登录一次智慧学工验证），错了不给注册。
REGISTER_LIMIT = max(0, _env_int("REGISTER_LIMIT", 50))

DEFAULT_PUNCH_TIME = os.environ.get("DEFAULT_PUNCH_TIME", "21:00")
CODE_TTL_SECONDS = 600          # 验证码 10 分钟有效
CODE_RESEND_SECONDS = 60        # 同一邮箱重发间隔
SESSION_DAYS = 30

# 到点自动打卡时同时最多处理几个账号（同一个账号永远串行；调大能扛更多人同一时段到点）
PUNCH_CONCURRENCY = min(16, max(1, _env_int("PUNCH_CONCURRENCY", 4)))

# 打卡记录保留天数（超过自动清理；0 = 永久保留）
LOG_RETENTION_DAYS = max(0, _env_int("LOG_RETENTION_DAYS", 180))

# 发信 SMTP（不配也能用：验证码会直接显示在页面上，仅适合本机演示）
SMTP_HOST = os.environ.get("SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "465") or 465)
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
SMTP_FROM = os.environ.get("SMTP_FROM", "") or SMTP_USER
SMTP_USE_SSL = _bool("SMTP_USE_SSL", True)

# 给外部定时器 / 保活服务用的钥匙：带 key 请求 /api/cron/tick 会立刻跑一轮到点检查；留空 = 不开放
CRON_KEY = os.environ.get("CRON_KEY", "").strip()


def secret_key() -> bytes:
    """站点主密钥：优先 .env 的 SECRET_KEY，否则首次运行生成存到 data/secret.key。"""
    env_key = os.environ.get("SECRET_KEY", "").strip()
    if env_key:
        return env_key.encode()
    key_file = DATA_DIR / "secret.key"
    if key_file.exists():
        return key_file.read_bytes().strip()
    key = secrets.token_urlsafe(32).encode()
    key_file.write_bytes(key)
    return key
