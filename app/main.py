"""FastAPI 入口：页面 + JSON API + 启动定时任务。"""
from __future__ import annotations

import json
import re
import secrets
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, db, mailer, scheduler
from .crypto import decrypt_str, encrypt_str
from .dorms import CAMPUS, dorm_list
from .punch import log_to_json, now_ts, run_punch
from .zhxg import ZhxgClient, ZhxgError

STATIC = Path(__file__).parent / "static"
COOKIE = "axdk_session"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    try:
        db.housekeeping(config.LOG_RETENTION_DAYS)
    except Exception as exc:  # noqa: BLE001
        print(f"[housekeeping] 启动清理失败：{exc}")
    print(
        f"[startup] {config.APP_NAME} | 模式: {'mock 演示' if config.MOCK_PUNCH else 'real 真实打卡'} | "
        f"发信: {'SMTP 已配置' if mailer.smtp_configured() else '未配置 SMTP（验证码显示在登录页）'} | "
        f"并发: {config.PUNCH_CONCURRENCY} | 数据目录: {config.DATA_DIR}",
        flush=True,
    )
    scheduler.start()
    yield
    scheduler.shutdown()


app = FastAPI(title="安心打卡", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=500)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


# --------------------------------------------------------------------- 会话
def _user_from_cookie(request: Request) -> dict | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    row = db.query_one(
        "SELECT s.user_id, s.expires_at, u.email FROM sessions s JOIN users u ON u.id=s.user_id "
        "WHERE s.token=?",
        (token,),
    )
    if not row:
        return None
    if row["expires_at"] < now_ts():
        db.execute("DELETE FROM sessions WHERE token=?", (token,))
        return None
    return {"id": row["user_id"], "email": row["email"], "token": token}


def _require_user(request: Request) -> dict:
    u = _user_from_cookie(request)
    if not u:
        raise HTTPException(status_code=401, detail="请先登录")
    return u


# --------------------------------------------------------------------- 站长（管理员）
def _is_admin(email: str) -> bool:
    """站长邮箱在 ADMIN_EMAILS 里；没配这个环境变量时，最早注册的用户（建站人）就是站长。"""
    e = (email or "").strip().lower()
    if config.ADMIN_EMAILS:
        return e in config.ADMIN_EMAILS
    first = db.query_one("SELECT email FROM users ORDER BY id LIMIT 1")
    return bool(first) and first["email"].strip().lower() == e


def _require_admin(request: Request) -> dict:
    u = _require_user(request)
    if not _is_admin(u["email"]):
        raise HTTPException(status_code=403, detail="只有站长能看这个")
    return u


# --------------------------------------------------------------------- 页面
@app.get("/")
def page_root(request: Request):
    if _user_from_cookie(request):
        return RedirectResponse("/dashboard")
    return RedirectResponse("/login")


@app.get("/login")
def page_login():
    return FileResponse(STATIC / "login.html")


@app.get("/dashboard")
def page_dashboard(request: Request):
    if not _user_from_cookie(request):
        return RedirectResponse("/login")
    return FileResponse(STATIC / "dashboard.html")


@app.get("/admin")
def page_admin(request: Request):
    """站长后台：一页看全站注册用户、绑定账号、今日打卡情况。只有站长能进。"""
    u = _user_from_cookie(request)
    if not u:
        return RedirectResponse("/login")
    if not _is_admin(u["email"]):
        return HTMLResponse(
            "<!doctype html><meta charset='utf-8'><title>403</title>"
            "<div style='font-family:sans-serif;padding:40px;text-align:center'>"
            "<h2>403 · 这个页面只有站长能看</h2><p><a href='/dashboard'>回控制台</a></p></div>",
            status_code=403,
        )
    return FileResponse(STATIC / "admin.html")


@app.get("/api/dorms")
def api_dorms():
    """可选宿舍楼列表（中南大学麓南校区），控制台弹窗里选楼直接用它的坐标。"""
    return {"campus": CAMPUS, "dorms": dorm_list()}


# --------------------------------------------------------------------- 登录
class SendCodeIn(BaseModel):
    email: str


class LoginIn(BaseModel):
    email: str
    code: str
    xh: str = ""
    password: str = ""


def _user_count() -> int:
    return db.query_one("SELECT COUNT(*) AS c FROM users")["c"]


def _can_register(email: str) -> tuple[bool, str]:
    """这个新邮箱现在能不能注册，不能的话返回原因。"""
    if config.ALLOWED_EMAILS and email not in config.ALLOWED_EMAILS:
        return False, "这个邮箱不在白名单里"
    if config.REGISTER_LIMIT and _user_count() >= config.REGISTER_LIMIT:
        return False, f"注册名额已满（上限 {config.REGISTER_LIMIT} 人），暂时不接受新注册"
    return True, ""


@app.post("/api/auth/precheck")
def api_precheck(data: SendCodeIn):
    """登录页用：看这个邮箱注册过没有、还能不能注册、剩几个名额。"""
    email = data.email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "邮箱格式不对")
    exists = bool(db.query_one("SELECT id FROM users WHERE email=?", (email,)))
    limit = config.REGISTER_LIMIT
    left = max(0, limit - _user_count()) if limit else None
    out = {"exists": exists, "limit": limit, "left": left, "can_register": False, "reason": ""}
    if not exists:
        ok, why = _can_register(email)
        out["can_register"] = ok
        out["reason"] = why
    return out


@app.post("/api/auth/send-code")
def api_send_code(data: SendCodeIn):
    email = data.email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "邮箱格式不对")
    if config.ALLOWED_EMAILS and email not in config.ALLOWED_EMAILS:
        raise HTTPException(403, "这个邮箱不在白名单里")

    now = now_ts()
    last = db.query_one(
        "SELECT created_at FROM login_codes WHERE email=? ORDER BY id DESC LIMIT 1", (email,)
    )
    if last and now - last["created_at"] < config.CODE_RESEND_SECONDS:
        wait = config.CODE_RESEND_SECONDS - (now - last["created_at"])
        raise HTTPException(429, f"发送太频繁，{wait} 秒后再试")

    code = f"{secrets.randbelow(10 ** 6):06d}"
    db.execute(
        "INSERT INTO login_codes(email, code, created_at, expires_at, used) VALUES(?,?,?,?,0)",
        (email, code, now, now + config.CODE_TTL_SECONDS),
    )

    if mailer.smtp_configured():
        # 配了发信邮箱就必须真的发出去；发失败也不把验证码回给页面（否则谁都能拿别人的验证码）
        try:
            sent = mailer.send_login_code(email, code)
        except Exception as exc:  # noqa: BLE001
            print(f"[mailer] 发信失败：{exc}")
            sent = False
        if not sent:
            # 没发出去就把这条验证码删掉，别让用户被 60 秒冷却卡住
            db.execute("DELETE FROM login_codes WHERE email=? AND code=? AND used=0", (email, code))
            raise HTTPException(502, "验证码邮件发送失败，请稍后再试，或联系站长")
        return {"ok": True, "sent": True}

    # 没配 SMTP：验证码直接给到页面（只适合本机演示 / 白名单小范围自用）
    print(f"[login] {email} 的验证码：{code}")
    return {"ok": True, "sent": False, "dev_code": code}


_failed_logins: dict[str, list[int]] = {}


def _too_many_fails(email: str, now: int) -> bool:
    """10 分钟内同一邮箱验证码输错 8 次就先拦住，防着有人穷举 6 位码。"""
    arr = [t for t in _failed_logins.get(email, []) if now - t < 600]
    _failed_logins[email] = arr
    if len(_failed_logins) > 500:  # 顺手清一下早就过期的记录，别让内存一直涨
        for k in [k for k, v in _failed_logins.items() if not any(now - t < 600 for t in v)]:
            _failed_logins.pop(k, None)
    return len(arr) >= 8


_register_lock = threading.Lock()


def _verify_zhxg_creds(xh: str, password: str) -> tuple[bool, str]:
    """用智慧学工真实登录校验学号 + 密码对不对（mock 演示模式直接放行）。"""
    if config.MOCK_PUNCH:
        return True, ""
    c = ZhxgClient()
    try:
        c.login(xh, password)
        return True, ""
    except ZhxgError as exc:
        return False, str(exc)
    except Exception as exc:  # noqa: BLE001
        return False, f"校验时出错：{exc}"
    finally:
        c.close()


def _start_session(request: Request, response: Response, uid: int, now: int) -> None:
    token = secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO sessions(token, user_id, created_at, expires_at) VALUES(?,?,?,?)",
        (token, uid, now, now + config.SESSION_DAYS * 86400),
    )
    response.set_cookie(
        COOKIE, token, max_age=config.SESSION_DAYS * 86400, httponly=True, samesite="lax",
        secure=request.url.scheme == "https",
    )


@app.post("/api/auth/login")
def api_login(data: LoginIn, request: Request, response: Response):
    email = data.email.strip().lower()
    code = data.code.strip()
    now = now_ts()
    if _too_many_fails(email, now):
        raise HTTPException(429, "验证码错误次数太多，请 10 分钟后再试")
    row = db.query_one(
        "SELECT * FROM login_codes WHERE email=? AND code=? AND used=0 AND expires_at>? "
        "ORDER BY id DESC LIMIT 1",
        (email, code, now),
    )
    if not row:
        _failed_logins.setdefault(email, []).append(now)
        raise HTTPException(400, "验证码不对或已过期")

    user = db.query_one("SELECT * FROM users WHERE email=?", (email,))
    if user:
        _failed_logins.pop(email, None)
        db.execute("UPDATE login_codes SET used=1 WHERE email=? AND used=0", (email,))
        db.execute("UPDATE users SET last_login_at=? WHERE id=?", (now, user["id"]))
        _start_session(request, response, user["id"], now)
        return {"ok": True, "registered": False}

    # 新邮箱 = 注册：必须带正确的学号 + 统一身份认证密码，验证不过不给注册、不占名额
    xh = data.xh.strip()
    password = data.password.strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{3,30}", xh):
        raise HTTPException(400, "新邮箱注册需要填写学号")
    if not password:
        raise HTTPException(400, "新邮箱注册需要填写统一身份认证密码")

    with _register_lock:
        ok, why = _can_register(email)
        if not ok:
            raise HTTPException(403, why)
        if db.query_one("SELECT 1 AS x FROM accounts WHERE xh=?", (xh,)):
            raise HTTPException(400, "这个学号已经被绑定过了，不能重复注册")
        passed, why = _verify_zhxg_creds(xh, password)
        if not passed:
            _failed_logins.setdefault(email, []).append(now)
            raise HTTPException(400, "学号或密码验证没通过，没有注册成功：" + why)
        _failed_logins.pop(email, None)
        db.execute("UPDATE login_codes SET used=1 WHERE email=? AND used=0", (email,))
        uid = db.execute(
            "INSERT INTO users(email, created_at, last_login_at) VALUES(?,?,?)", (email, now, now)
        )
        # 注册时顺手建好托管账号（位置还没填，先停用；登录后在控制台点「编辑」填经纬度再启用）
        db.execute(
            "INSERT INTO accounts(user_id, label, xh, password_enc, dk_type, lat, lng, address, "
            "punch_time, punch_time_end, enabled, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                uid, "", xh, encrypt_str(password), "PA", 0.0, 0.0, "",
                config.DEFAULT_PUNCH_TIME, "", 0, now, now,
            ),
        )
    _start_session(request, response, uid, now)
    return {"ok": True, "registered": True}


@app.post("/api/auth/logout")
def api_logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE)
    if token:
        db.execute("DELETE FROM sessions WHERE token=?", (token,))
    response.delete_cookie(COOKIE)
    return {"ok": True}


@app.get("/api/me")
def api_me(request: Request):
    u = _require_user(request)
    row = db.query_one("SELECT notify_punch FROM users WHERE id=?", (u["id"],)) or {}
    return {
        "email": u["email"],
        "app_name": config.APP_NAME,
        "mock": config.MOCK_PUNCH,
        "default_punch_time": config.DEFAULT_PUNCH_TIME,
        "is_admin": _is_admin(u["email"]),
        "notify_punch": bool(row.get("notify_punch", 1)),
        "smtp_ok": mailer.smtp_configured(),
    }


class PrefsIn(BaseModel):
    notify_punch: bool


@app.put("/api/me/prefs")
def api_me_prefs(data: PrefsIn, request: Request):
    """个人设置：要不要把「自动打卡成功 / 最终失败」的提醒发到登录邮箱。"""
    u = _require_user(request)
    db.execute(
        "UPDATE users SET notify_punch=? WHERE id=?", (1 if data.notify_punch else 0, u["id"])
    )
    return {"ok": True, "notify_punch": bool(data.notify_punch), "smtp_ok": mailer.smtp_configured()}


# --------------------------------------------------------------------- 账号
class AccountIn(BaseModel):
    label: str = ""
    xh: str
    password: str = ""
    dk_type: str = "PA"
    lat: float
    lng: float
    address: str = ""
    punch_time: str = "21:00"
    punch_time_end: str = ""
    enabled: bool = True


def _normalize_account(data: AccountIn) -> dict:
    xh = data.xh.strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{3,30}", xh):
        raise HTTPException(400, "学号格式不对")
    if data.dk_type not in ("PA", "LX"):
        raise HTTPException(400, "打卡类型只能是 PA（平安打卡）或 LX（留校打卡）")
    if not (-90 <= data.lat <= 90 and -180 <= data.lng <= 180):
        raise HTTPException(400, "经纬度超出范围")
    if abs(data.lat) < 1 and abs(data.lng) < 1:
        raise HTTPException(400, "请填写打卡地点的经纬度")
    m = TIME_RE.match(data.punch_time.strip())
    if not m:
        raise HTTPException(400, "打卡时间格式应为 HH:MM，比如 21:00")
    hh, mm = int(m.group(1)), int(m.group(2))
    start_str = f"{hh:02d}:{mm:02d}"
    end_raw = (data.punch_time_end or "").strip()
    end_str = ""
    if end_raw:
        m2 = TIME_RE.match(end_raw)
        if not m2:
            raise HTTPException(400, "结束时间格式应为 HH:MM，比如 23:10")
        e_hh, e_mm = int(m2.group(1)), int(m2.group(2))
        if e_hh * 60 + e_mm <= hh * 60 + mm:
            raise HTTPException(400, "结束时间要晚于开始时间")
        end_str = f"{e_hh:02d}:{e_mm:02d}"
    return {
        "label": data.label.strip()[:40],
        "xh": xh,
        "dk_type": data.dk_type,
        "lat": data.lat,
        "lng": data.lng,
        "address": data.address.strip()[:120],
        "punch_time": start_str,
        "punch_time_end": end_str,
        "enabled": 1 if data.enabled else 0,
    }


def _has_location(lat, lng) -> bool:
    """注册时预建的账号经纬度是 0,0（还没填位置）；真宿舍坐标不可能同时在 (0,0) 附近。"""
    try:
        return not (abs(float(lat)) < 1 and abs(float(lng)) < 1)
    except (TypeError, ValueError):
        return False


def _today_target_text(row: dict) -> str:
    """服务器算出来的今天随机目标打卡时刻（HH:MM:SS），方便前端/排查工具查看。"""
    from datetime import datetime

    now = datetime.now(scheduler.SH)
    sec = scheduler.daily_target_seconds(row, now.strftime("%Y-%m-%d"))
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def _account_json(row: dict, last: dict | None = None) -> dict:
    out = {
        "id": row["id"],
        "label": row["label"],
        "xh": row["xh"],
        "dk_type": row["dk_type"],
        "lat": row["lat"],
        "lng": row["lng"],
        "has_location": _has_location(row["lat"], row["lng"]),
        "address": row["address"],
        "punch_time": row["punch_time"],
        "punch_time_end": row.get("punch_time_end") or "",
        "target_time": _today_target_text(row),
        "enabled": bool(row["enabled"]),
        "created_at": row["created_at"],
        "last_log": log_to_json(last) if last else None,
    }
    return out


def _owned_account(user: dict, aid: int) -> dict:
    row = db.query_one("SELECT * FROM accounts WHERE id=? AND user_id=?", (aid, user["id"]))
    if not row:
        raise HTTPException(404, "账号不存在")
    return row


@app.get("/api/accounts")
def api_accounts(request: Request):
    u = _require_user(request)
    rows = db.query("SELECT * FROM accounts WHERE user_id=? ORDER BY id", (u["id"],))
    out = []
    for r in rows:
        last = db.query_one(
            "SELECT * FROM punch_logs WHERE account_id=? ORDER BY id DESC LIMIT 1", (r["id"],)
        )
        out.append(_account_json(r, last))
    return {"accounts": out}


@app.post("/api/accounts")
def api_account_create(data: AccountIn, request: Request):
    u = _require_user(request)
    a = _normalize_account(data)
    pwd = data.password.strip()
    if not pwd:
        raise HTTPException(400, "请填写智慧学工的登录密码")
    dup = db.query_one("SELECT user_id FROM accounts WHERE xh=?", (a["xh"],))
    if dup:
        if dup["user_id"] == u["id"]:
            raise HTTPException(400, "这个学号已经添加过了")
        raise HTTPException(400, "这个学号已经被别的账号绑定了")
    # 必须是能真正登进智慧学工的学号 + 密码才让存，防止乱填导致打卡脱靶
    passed, why = _verify_zhxg_creds(a["xh"], pwd)
    if not passed:
        raise HTTPException(400, "学号或密码验证没通过，账号没有保存：" + why)
    now = now_ts()
    aid = db.execute(
        "INSERT INTO accounts(user_id, label, xh, password_enc, dk_type, lat, lng, address, "
        "punch_time, punch_time_end, enabled, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            u["id"], a["label"], a["xh"], encrypt_str(pwd), a["dk_type"],
            a["lat"], a["lng"], a["address"], a["punch_time"], a["punch_time_end"], a["enabled"], now, now,
        ),
    )
    row = db.query_one("SELECT * FROM accounts WHERE id=?", (aid,))
    return {"account": _account_json(row)}


@app.put("/api/accounts/{aid}")
def api_account_update(aid: int, data: AccountIn, request: Request):
    u = _require_user(request)
    row = _owned_account(u, aid)
    a = _normalize_account(data)
    pwd_enc = row["password_enc"]
    pwd_raw = data.password.strip()
    # 学号或密码变了 → 必须用新信息重新验证真实登录，验证不过不保存
    if a["xh"] != row["xh"] or pwd_raw:
        dup = db.query_one("SELECT id FROM accounts WHERE xh=? AND id<>?", (a["xh"], aid))
        if dup:
            raise HTTPException(400, "这个学号已经被别的账号绑定了")
        passed, why = _verify_zhxg_creds(a["xh"], pwd_raw or decrypt_str(row["password_enc"]))
        if not passed:
            raise HTTPException(400, "学号或密码验证没通过，没有保存：" + why)
        if pwd_raw:
            pwd_enc = encrypt_str(pwd_raw)
    db.execute(
        "UPDATE accounts SET label=?, xh=?, password_enc=?, dk_type=?, lat=?, lng=?, address=?, "
        "punch_time=?, punch_time_end=?, enabled=?, updated_at=? WHERE id=?",
        (
            a["label"], a["xh"], pwd_enc, a["dk_type"], a["lat"], a["lng"], a["address"],
            a["punch_time"], a["punch_time_end"], a["enabled"], now_ts(), aid,
        ),
    )
    new = db.query_one("SELECT * FROM accounts WHERE id=?", (aid,))
    last = db.query_one(
        "SELECT * FROM punch_logs WHERE account_id=? ORDER BY id DESC LIMIT 1", (aid,)
    )
    return {"account": _account_json(new, last)}


@app.delete("/api/accounts/{aid}")
def api_account_delete(aid: int, request: Request):
    u = _require_user(request)
    _owned_account(u, aid)
    db.execute("DELETE FROM accounts WHERE id=?", (aid,))
    db.execute("DELETE FROM punch_logs WHERE account_id=?", (aid,))
    return {"ok": True}


@app.post("/api/accounts/{aid}/run")
def api_account_run(aid: int, request: Request):
    u = _require_user(request)
    acc = _owned_account(u, aid)
    if not _has_location(acc["lat"], acc["lng"]):
        raise HTTPException(400, "这个账号还没设置打卡位置，先点「编辑」选好宿舍楼")
    log = run_punch(acc, trigger="manual")
    return {"log": log_to_json(log)}


def _chk_can(chk: dict) -> bool:
    """check_location 返回里 canDk / bxwz 任一为真都算「这个点在考勤范围内」。"""
    def _t(v) -> bool:
        return v is True or str(v).strip().lower() in ("1", "true", "yes")

    return _t(chk.get("canDk")) or _t(chk.get("bxwz"))


@app.post("/api/accounts/{aid}/verify")
def api_account_verify(aid: int, request: Request):
    """只验证学号/密码能不能登进智慧学工（顺带查今天能不能打、定位校验过不过），不提交打卡。"""
    u = _require_user(request)
    acc = _owned_account(u, aid)
    dklb = acc.get("dk_type") or "PA"
    c = ZhxgClient()
    try:
        try:
            c.login(acc["xh"], decrypt_str(acc["password_enc"]))
        except ZhxgError as exc:
            return {"ok": False, "message": str(exc), "state": {}}
        try:
            st = c.query_dk(dklb)
        except ZhxgError as exc:
            return {"ok": True, "message": "登录成功，但查打卡状态失败：" + str(exc), "state": {}}
        out = {
            "ok": True,
            "message": "登录成功",
            "state": {k: st.get(k) for k in ("kdk", "bkyy", "sfydk", "sfmdk", "dksj", "dksjfw") if k in st},
            "nonce": bool(st.get("dkNonce")),
        }
        try:
            chk = c.check_location(float(acc["lng"]), float(acc["lat"]), dklb)
            out["chk"] = chk
            out["canDk"] = _chk_can(chk)
        except ZhxgError as exc:
            out["chk"] = {"error": str(exc)}
            out["canDk"] = None
        return out
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"意外错误：{exc}", "state": {}}
    finally:
        c.close()


class LocIn(BaseModel):
    lat: float
    lng: float


class LocPointsIn(BaseModel):
    points: list[LocIn]


@app.post("/api/accounts/{aid}/check-location")
def api_account_check_location(aid: int, data: LocIn, request: Request):
    """用该账号的登录态测试某个坐标在不在今天的考勤范围内（打卡窗口内才有意义）。"""
    u = _require_user(request)
    acc = _owned_account(u, aid)
    dklb = acc.get("dk_type") or "PA"
    c = ZhxgClient()
    try:
        try:
            c.login(acc["xh"], decrypt_str(acc["password_enc"]))
            chk = c.check_location(data.lng, data.lat, dklb)
        except ZhxgError as exc:
            return {"ok": False, "message": str(exc), "chk": {}}
        return {"ok": True, "canDk": _chk_can(chk), "chk": chk}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"意外错误：{exc}", "chk": {}}
    finally:
        c.close()


@app.post("/api/accounts/{aid}/check-locations")
def api_account_check_locations(aid: int, data: LocPointsIn, request: Request):
    """一次登录测多个候选坐标（1~30 个），省得每个点都重新登录一遍。"""
    u = _require_user(request)
    acc = _owned_account(u, aid)
    if not (1 <= len(data.points) <= 30):
        raise HTTPException(400, "一次给 1~30 个点就行")
    dklb = acc.get("dk_type") or "PA"
    c = ZhxgClient()
    try:
        try:
            c.login(acc["xh"], decrypt_str(acc["password_enc"]))
        except ZhxgError as exc:
            return {"ok": False, "message": str(exc), "results": []}
        results = []
        for p in data.points:
            try:
                chk = c.check_location(p.lng, p.lat, dklb)
                results.append({"lat": p.lat, "lng": p.lng, "canDk": _chk_can(chk), "msg": str(chk.get("msg") or "")})
            except ZhxgError as exc:
                results.append({"lat": p.lat, "lng": p.lng, "canDk": False, "msg": str(exc)})
        return {"ok": True, "results": results}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"意外错误：{exc}", "results": []}
    finally:
        c.close()


@app.get("/api/logs")
def api_logs(request: Request, limit: int = 50):
    u = _require_user(request)
    limit = max(1, min(limit, 200))
    rows = db.query(
        "SELECT l.*, a.label AS a_label, a.xh AS a_xh FROM punch_logs l "
        "LEFT JOIN accounts a ON a.id=l.account_id "
        "WHERE l.user_id=? ORDER BY l.id DESC LIMIT ?",
        (u["id"], limit),
    )
    logs = []
    for r in rows:
        j = log_to_json(r) or {}
        j["label"] = r.get("a_label") or ""
        j["xh"] = r.get("a_xh") or ""
        logs.append(j)
    return {"logs": logs}


@app.get("/api/admin/users")
def api_admin_users(request: Request):
    """站长后台：全部注册用户 + 每个用户名下的托管账号 + 全站概况。只有站长能看。"""
    _require_admin(request)
    from datetime import datetime

    today = datetime.now(scheduler.SH).strftime("%Y-%m-%d")
    users = db.query("SELECT id, email, created_at, last_login_at FROM users ORDER BY id")
    accounts = db.query("SELECT * FROM accounts ORDER BY user_id, id")

    by_user: dict[int, list[dict]] = {}
    out_accounts = []
    for a in accounts:
        last = db.query_one(
            "SELECT * FROM punch_logs WHERE account_id=? ORDER BY id DESC LIMIT 1", (a["id"],)
        )
        aj = _account_json(a, last)
        out_accounts.append(aj)
        by_user.setdefault(a["user_id"], []).append(aj)

    out_users = []
    for u in users:
        out_users.append({
            "id": u["id"],
            "email": u["email"],
            "created_at": u["created_at"],
            "last_login_at": u["last_login_at"],
            "is_admin": _is_admin(u["email"]),
            "accounts": by_user.get(u["id"], []),
        })

    # 今日概况：启用（且已设位置）的账号里，今天已打成功的 / 只失败过的 / 还没动静的
    enabled_accounts = [a for a in out_accounts if a["enabled"] and a["has_location"]]
    today_rows = db.query("SELECT account_id, status FROM punch_logs WHERE day=?", (today,))
    by_acct: dict[int, set[str]] = {}
    for r in today_rows:
        by_acct.setdefault(r["account_id"], set()).add(r["status"])
    done = sum(1 for a in enabled_accounts if by_acct.get(a["id"], set()) & {"success", "skipped"})
    failed = sum(
        1 for a in enabled_accounts
        if a["id"] in by_acct and "failed" in by_acct[a["id"]] and not (by_acct[a["id"]] & {"success", "skipped"})
    )
    limit = config.REGISTER_LIMIT
    return {
        "day": today,
        "system": {
            "smtp_ok": mailer.smtp_configured(),
            "mock": config.MOCK_PUNCH,
            "punch_concurrency": config.PUNCH_CONCURRENCY,
            "log_retention_days": config.LOG_RETENTION_DAYS,
        },
        "stats": {
            "user_count": len(users),
            "limit": limit,
            "left": max(0, limit - len(users)) if limit else None,
            "account_count": len(out_accounts),
            "enabled_count": len(enabled_accounts),
            "today_done": done,
            "today_failed": failed,
            "today_pending": max(0, len(enabled_accounts) - done - failed),
        },
        "users": out_users,
    }


@app.get("/api/admin/logs")
def api_admin_logs(request: Request, limit: int = 100):
    """站长后台：全站最近的打卡记录（每条带注册邮箱）。"""
    _require_admin(request)
    limit = max(1, min(limit, 300))
    rows = db.query(
        "SELECT l.*, a.label AS a_label, a.xh AS a_xh, u.email AS u_email FROM punch_logs l "
        "LEFT JOIN accounts a ON a.id=l.account_id LEFT JOIN users u ON u.id=l.user_id "
        "ORDER BY l.id DESC LIMIT ?",
        (limit,),
    )
    logs = []
    for r in rows:
        j = log_to_json(r) or {}
        j["label"] = r.get("a_label") or ""
        j["xh"] = r.get("a_xh") or ""
        j["email"] = r.get("u_email") or ""
        logs.append(j)
    return {"logs": logs}


@app.get("/api/admin/backup-db")
def api_admin_backup_db(request: Request):
    """站长专用：下载一份 SQLite 数据库快照（换服务器 / 备份时用）。"""
    _require_admin(request)
    import sqlite3
    import tempfile

    from starlette.background import BackgroundTask

    snapshot = Path(tempfile.gettempdir()) / f"axdk-backup-{secrets.token_hex(6)}.db"
    src = sqlite3.connect(config.DATA_DIR / "app.db")
    dst = sqlite3.connect(str(snapshot))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return FileResponse(
        snapshot,
        filename="app.db",
        media_type="application/octet-stream",
        background=BackgroundTask(snapshot.unlink, missing_ok=True),
    )


@app.get("/api/health")
def api_health():
    return {"ok": True, "mock": config.MOCK_PUNCH, "time": now_ts()}


def _cron_key_ok(request: Request) -> bool:
    if not config.CRON_KEY:
        return False
    key = request.query_params.get("key") or request.headers.get("x-cron-key") or ""
    return secrets.compare_digest(key, config.CRON_KEY)


@app.api_route("/api/cron/tick", methods=["GET", "POST"])
def api_cron_tick(request: Request):
    """给外部定时器 / 保活服务用：带上 key 调一下，立刻跑一轮到点检查。

    云平台（如 Render 免费版）会在没人访问时休眠，内置 30 秒定时器也跟着停；
    外部每几分钟访问一次 /api/health 就能让它一直醒着，或者到点来打这个接口。
    """
    if not config.CRON_KEY:
        raise HTTPException(403, "没有配置 CRON_KEY，这个接口未开放")
    if not _cron_key_ok(request):
        raise HTTPException(403, "key 不对")
    scheduler.tick()
    return {"ok": True, "time": now_ts()}
