"""智慧学工客户端 · 真账号验证脚本（等拿到账号时跑一次，把接口逐步骤跑通）。

用法（在项目根目录）：
    .venv\\Scripts\\python.exe tools\\probe_zhxg.py --xh 2023xxxx --password 你的密码 --lng 112.93 --lat 28.14

默认只做只读步骤（CAS 登录 → 换 token → 查打卡状态 → 定位校验），
确认无误后加 --submit 才会真的提交打卡。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.zhxg import ZhxgClient, ZhxgError  # noqa: E402


def dump(title: str, obj) -> None:
    print(f"\n=== {title} ===")
    try:
        print(json.dumps(obj, ensure_ascii=False, indent=2)[:4000])
    except Exception:  # noqa: BLE001
        print(repr(obj)[:4000])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xh", required=True, help="学号")
    ap.add_argument("--password", required=True, help="统一身份认证密码")
    ap.add_argument("--lng", type=float, default=0.0, help="打卡地点经度")
    ap.add_argument("--lat", type=float, default=0.0, help="打卡地点纬度")
    ap.add_argument("--dklb", default="PA", choices=["PA", "LX"], help="PA=平安打卡 LX=留校打卡")
    ap.add_argument("--submit", action="store_true", help="真的提交打卡（默认只读）")
    args = ap.parse_args()

    c = ZhxgClient()
    try:
        print("[1/4] CAS 统一身份认证登录 …")
        t0 = time.time()
        uid, lzc = c.cas_login(args.xh, args.password)
        print(f"      OK  uid={uid[:4]}*** lzc 长度={len(lzc)}  用时 {time.time()-t0:.1f}s")

        print("[2/4] 用 uid/lzc 换 token …")
        body = c.login_other(uid, lzc)
        print(f"      OK  token 长度={len(c.token)} casual={c.casual}")
        if isinstance(body, dict):
            print("      返回键：", list(body.keys())[:12])

        print("[3/4] 查今日打卡状态 queryKqDkbc …")
        st = c.query_dk(args.dklb)
        dump("queryKqDkbc.data", st)

        if args.lng and args.lat:
            print("[4/4] 定位校验 jcqqwzsjsfndk …")
            chk = c.check_location(args.lng, args.lat, args.dklb)
            dump("check_location", chk)

        if args.submit and args.lng and args.lat:
            print("\n[!] 提交打卡 xspadk …")
            offset = 0.0
            try:
                fwqsj = float(st.get("fwqsj") or 0)
                if fwqsj > 0:
                    offset = fwqsj - time.time() * 1000
            except Exception:  # noqa: BLE001
                pass
            res = c.submit_padk(
                jd=args.lng, wd=args.lat, dkbc=st.get("dkbc"),
                dk_nonce=str(st.get("dkNonce") or ""),
                dwsj=int(time.time() * 1000 + offset),
                dwly="h5", wx_code="",
            )
            dump("xspadk 返回", res)
        else:
            print("\n（未加 --submit，只读步骤结束）")
    except ZhxgError as exc:
        print("\n[失败]", exc)
        return 1
    finally:
        c.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
