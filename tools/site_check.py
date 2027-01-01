"""线上「安心打卡」小工具：查打卡记录 / 手动触发打卡 / 验证登录（本地终端或定时任务用）。

用法（在项目根目录）：
    .venv\\Scripts\\python.exe tools\\site_check.py              # 打印账号状态 + 最近打卡记录
    .venv\\Scripts\\python.exe tools\\site_check.py --run 1      # 手动触发账号 id=1 的「立即打卡」
    .venv\\Scripts\\python.exe tools\\site_check.py --verify 1   # 只验证登录（不提交打卡）
    .venv\\Scripts\\python.exe tools\\site_check.py --set-time 1 20:05 23:10  # 改账号打卡时间段（结束可写 - 表示不随机）
    .venv\\Scripts\\python.exe tools\\site_check.py --check-loc 1           # 用账号坐标做一次定位校验（窗口内有效）
    .venv\\Scripts\\python.exe tools\\site_check.py --scan-loc 1            # 在坐标周围找能通过校验的点
    .venv\\Scripts\\python.exe tools\\site_check.py --set-loc 1 28.158 112.935  # 改坐标基点
    .venv\\Scripts\\python.exe tools\\site_check.py --json       # 机器可读

登录态（cookie）存在项目根目录 .site_session.json（已 gitignore，别外传）。
没配 SMTP，所以走「获取验证码 → dev_code 直接显示」的路径登录。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import httpx

BASE = "https://anxin-daka-production.up.railway.app"
ROOT = Path(__file__).resolve().parent.parent
SESSION_FILE = ROOT / ".site_session.json"
EMAIL = "yim659155@gmail.com"


def _make_client() -> httpx.Client:
    c = httpx.Client(timeout=90, base_url=BASE)
    if SESSION_FILE.exists():
        try:
            data = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
            c.cookies.update(data.get("cookies") or {})
        except Exception:  # noqa: BLE001
            pass
    return c


def _save(c: httpx.Client) -> None:
    SESSION_FILE.write_text(
        json.dumps({"email": EMAIL, "cookies": dict(c.cookies)}, ensure_ascii=False),
        encoding="utf-8",
    )


def ensure_login(c: httpx.Client) -> None:
    r = c.get("/api/me")
    if r.status_code == 200:
        return
    r = c.post("/api/auth/send-code", json={"email": EMAIL})
    if r.status_code == 429:
        time.sleep(8)
        r = c.post("/api/auth/send-code", json={"email": EMAIL})
    r.raise_for_status()
    code = (r.json() or {}).get("dev_code")
    if not code:
        raise SystemExit("没拿到 dev_code：" + r.text[:200])
    r2 = c.post("/api/auth/login", json={"email": EMAIL, "code": code})
    r2.raise_for_status()
    _save(c)


def _find_account(c: httpx.Client, aid: int) -> dict | None:
    accs = c.get("/api/accounts").json().get("accounts", [])
    return next((a for a in accs if a["id"] == aid), None)


def _save_account(c: httpx.Client, acc: dict, **over) -> dict:
    """把账号现有字段 + over 一起 PUT 回去（password 留空 = 不改密码）。"""
    body = {
        "label": acc["label"], "xh": acc["xh"], "password": "", "dk_type": acc["dk_type"],
        "lat": acc["lat"], "lng": acc["lng"], "address": acc["address"],
        "punch_time": acc["punch_time"], "punch_time_end": acc.get("punch_time_end") or "",
        "enabled": acc["enabled"],
    }
    body.update(over)
    r = c.put(f"/api/accounts/{acc['id']}", json=body)
    r.raise_for_status()
    return r.json().get("account") or {}


def _grid_points(lat: float, lng: float) -> list[tuple[float, float]]:
    """以 (lat,lng) 为圆心的候选点：先中心，再半径 150m、300m 各 8 个方向。"""
    pts = [(lat, lng)]
    for r in (150, 300):
        for k in range(8):
            th = math.pi * 2 * k / 8
            dlat = r * math.cos(th) / 111320.0
            dlng = r * math.sin(th) / (111320.0 * math.cos(math.radians(lat)))
            pts.append((round(lat + dlat, 6), round(lng + dlng, 6)))
    return pts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", type=int, default=0, help="手动触发该 id 的账号打卡")
    ap.add_argument("--verify", type=int, default=0, help="只验证该 id 账号的登录")
    ap.add_argument("--set-time", nargs=3, metavar=("ID", "START", "END"), default=None,
                    help="改该账号的打卡时间段，END 写 - 表示不随机")
    ap.add_argument("--check-loc", type=int, default=0, help="用账号当前坐标做一次定位校验")
    ap.add_argument("--scan-loc", type=int, default=0,
                    help="在账号坐标周围试一圈候选点，找出第一个能通过定位校验的点")
    ap.add_argument("--set-loc", nargs=3, metavar=("ID", "LAT", "LNG"), default=None,
                    help="改该账号的定位基点坐标")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    c = _make_client()
    ensure_login(c)

    if args.set_time:
        aid, start, end = int(args.set_time[0]), args.set_time[1], args.set_time[2]
        acc = _find_account(c, aid)
        if not acc:
            print("找不到账号", aid)
            return 1
        new = _save_account(c, acc, punch_time=start, punch_time_end="" if end == "-" else end)
        print(json.dumps({"account": new}, ensure_ascii=False, indent=2))
        return 0

    if args.set_loc:
        aid, lat, lng = int(args.set_loc[0]), float(args.set_loc[1]), float(args.set_loc[2])
        acc = _find_account(c, aid)
        if not acc:
            print("找不到账号", aid)
            return 1
        new = _save_account(c, acc, lat=lat, lng=lng)
        print(json.dumps({"account": new}, ensure_ascii=False, indent=2))
        return 0

    if args.check_loc:
        acc = _find_account(c, args.check_loc)
        if not acc:
            print("找不到账号", args.check_loc)
            return 1
        r = c.post(f"/api/accounts/{acc['id']}/check-location",
                   json={"lat": acc["lat"], "lng": acc["lng"]}).json()
        print(json.dumps({"point": [acc["lat"], acc["lng"]], **r}, ensure_ascii=False, indent=2))
        return 0 if r.get("canDk") else 2

    if args.scan_loc:
        acc = _find_account(c, args.scan_loc)
        if not acc:
            print("找不到账号", args.scan_loc)
            return 1
        pts = _grid_points(float(acc["lat"]), float(acc["lng"]))
        r = c.post(f"/api/accounts/{acc['id']}/check-locations",
                   json={"points": [{"lat": a, "lng": b} for a, b in pts]}).json()
        if not r.get("ok"):
            print(json.dumps(r, ensure_ascii=False))
            return 2
        found = None
        for i, it in enumerate(r.get("results") or []):
            print(json.dumps({"i": i, **it}, ensure_ascii=False))
            if it.get("canDk") and found is None:
                found = (it["lat"], it["lng"])
        if found:
            print("FOUND", found[0], found[1])
            return 0
        print("NONE")
        return 2

    if args.run:
        out = c.post(f"/api/accounts/{args.run}/run").json()
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if args.verify:
        out = c.post(f"/api/accounts/{args.verify}/verify").json()
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    me = c.get("/api/me").json()
    accounts = c.get("/api/accounts").json().get("accounts", [])
    logs = c.get("/api/logs?limit=15").json().get("logs", [])
    if args.json:
        print(json.dumps({"me": me, "accounts": accounts, "logs": logs}, ensure_ascii=False, indent=2))
        return 0

    print("me:", me)
    for a in accounts:
        print(f"[账号 {a['id']}] {a['label']} 学号 {a['xh']} 时间 {a['punch_time']} "
              f"坐标 {a['lat']},{a['lng']} enabled={a['enabled']}")
        last = a.get("last_log")
        if last:
            print("   最近:", last["time"], last["status_label"], "|", last["message"])
    print("\n最近打卡记录：")
    for l in logs:
        print(f"  {l['time']}  {l.get('label') or l.get('xh')}  {l['trigger']}  "
              f"{l['status_label']}  {l['message']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
