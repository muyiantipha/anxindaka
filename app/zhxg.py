"""中南大学「智慧学工」客户端。

按 2026-12 线上前端代码逆向整理，尚未用真账号实测（等有账号后再用 tools/probe_zhxg.py 验证）。

链路（详见 docs/智慧学工接口笔记.md）：

1) CAS 统一身份认证
   GET  https://ca.csu.edu.cn/authserver/login?service=https://zhxg.csu.edu.cn/fdcwonsun/caslogin.jsp
       页面里有 pwdEncryptSalt / execution / lt 等隐藏字段
   - 密码加密（页面 encrypt.js）：AES-CBC-PKCS7
       key = pwdEncryptSalt(16 字符), iv = 随机 16 字符
       明文 = 随机 64 字符 + 密码, 输出 base64
   - 是否有图形验证码：GET https://ca.csu.edu.cn/authserver/checkNeedCaptcha.htl?username=<学号>
   POST 同一个 login URL（带 service 参数），表单字段：
       username, password(密文), captcha, lt, execution,
       _eventId=submit, cllt=userNameLogin, dllt=generalLogin, rmShown=1
   成功后 302 回 fdcwonsun/caslogin.jsp，再跳到
       https://zhxg.csu.edu.cn/znzhxgpt_web/#/myindex?uid=xxx&lzc=yyy

2) SSO 换 token
   POST https://zhxg.csu.edu.cn/znzhxgpt/basesys/rbac-yh/login-other
   JSON: {"yhzh": encodeURIComponent(uid), "tyrzpt": "1",
          "caasual": <随机 uuid>, "lzc": encodeURIComponent(lzc)}
   响应里带 token（顶层或 data 里）。之后所有接口请求头带 token。

3) 平安打卡业务接口（前缀 https://zhxg.csu.edu.cn/gw/qxj）
   请求体 = JSON 的 DES-ECB-PKCS7 密文（hex 字符串），key = casual 的前 8 个字节
   - POST /qxj-padkglxx/queryKqDkbc      {"paramsData":{"dklb":"PA"}}
        返回 {kdk 可打卡, bkyy 不可原因, sfydk 是否已打卡, dksj 打卡时间,
              dkbc 打卡班次, dkNonce 一次性校验串(约4分钟有效), fwqsj 服务器时间ms,
              sfmdk 是否免打卡 ...}
   - POST /qxj-padkglxx/jcqqwzsjsfndk    {"paramsData":{"jd":经度,"wd":纬度,"dklb":"PA"}}
        返回 {canDk 是否在范围, bxwz 不会在范围?, msg, pcMi, fwMi, yxMc}
   - POST /qxj-padkglxx/xspadk           扁平字段
        {jd, wd, dkbc, dkdz, dksf, dkcs, dkNonce, accuracy, dwsj, dwly, wxCode}

   dklb：平安打卡（校内住宿 / 校外租房）= "PA"；寒暑假留校打卡 = "LX"
   wxCode：小程序 webview 里由微信小程序侧给的 code；普通 H5 点打卡会提示
           “请在微信小程序中打卡”——不带（空串）服务器是否放行待实测。
"""
from __future__ import annotations

import json
import re
import secrets
import time
import uuid
from urllib.parse import quote, unquote

import httpx

from .crypto import aes_cbc_b64, des_hex_encrypt

CAS_HOST = "https://ca.csu.edu.cn"
CAS_LOGIN_URL = CAS_HOST + "/authserver/login"
CAS_SERVICE = "https://zhxg.csu.edu.cn/fdcwonsun/caslogin.jsp"
CAS_CHECK_CAPTCHA = CAS_HOST + "/authserver/checkNeedCaptcha.htl"

ZHXG_HOST = "https://zhxg.csu.edu.cn"
LOGIN_OTHER_URL = ZHXG_HOST + "/znzhxgpt/basesys/rbac-yh/login-other"
# 2026-12-31 实测：H5 前端写的 /gw/qxj/... 直接 POST 会被 nginx 挡（405），
# 能走通的是网关路径 /znzhxgpt/qxj/...（桌面端 axios baseURL 前缀 /znzhxgpt + 模块 /qxj）
QXJ_API = ZHXG_HOST + "/znzhxgpt/qxj"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 与 CAS 页面 encrypt.js 里 randomString 的字符集保持一致
_RAND_CHARS = "ABCDEFGHJKMNPQRSTWXYZabcdefhijkmnprstwxyz2345678"


class ZhxgError(Exception):
    """智慧学工交互失败，message 可直接展示给用户。"""


def _rand_chars(n: int) -> str:
    return "".join(secrets.choice(_RAND_CHARS) for _ in range(n))


def encrypt_cas_password(password: str, salt: str) -> str:
    """复刻 CAS 登录页 encrypt.js 的 encryptPassword(password, pwdEncryptSalt)。"""
    plain = _rand_chars(64) + password
    iv = _rand_chars(16)
    return aes_cbc_b64(plain, salt, iv)


def _scrape_input(html: str, input_id: str) -> str:
    """从 CAS 登录页 HTML 里抠出某个 input 的 value（不依赖 html 解析库）。"""
    for pat in (
        r'id=["\']%s["\'][^>]*?value=["\']([^"\']*)["\']' % re.escape(input_id),
        r'value=["\']([^"\']*)["\'][^>]*?id=["\']%s["\']' % re.escape(input_id),
    ):
        m = re.search(pat, html)
        if m:
            return m.group(1)
    return ""


class ZhxgClient:
    """一个实例对应一个学号的完整会话。用完记得 close()。"""

    def __init__(self, timeout: float = 20.0):
        self.http = httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": UA},
        )
        self.token = ""
        self.casual = ""

    def close(self) -> None:
        try:
            self.http.close()
        except Exception:
            pass

    # ------------------------------------------------------------------ CAS
    def cas_login(self, username: str, password: str) -> tuple[str, str]:
        """统一身份认证登录，返回 (uid, lzc)。"""
        r = self.http.get(CAS_LOGIN_URL, params={"service": CAS_SERVICE})
        html = r.text
        salt = _scrape_input(html, "pwdEncryptSalt")
        execution = _scrape_input(html, "execution")
        lt = _scrape_input(html, "lt")
        if not salt:
            raise ZhxgError("没拿到统一身份认证的登录页（pwdEncryptSalt 为空），可能页面结构有变")

        # 先问一下要不要图形验证码
        try:
            cap = self.http.get(
                CAS_CHECK_CAPTCHA,
                params={"username": username, "_": int(time.time() * 1000)},
                headers={"Referer": CAS_LOGIN_URL, "X-Requested-With": "XMLHttpRequest"},
            )
            cap_json = cap.json()
            if cap_json.get("isNeed"):
                raise ZhxgError("统一身份认证这次要图形验证码，自动登录暂时过不去（需要人工打一次卡）")
        except ZhxgError:
            raise
        except Exception:
            pass  # 这个检查接口失败不致命，继续尝试

        form = {
            "username": username,
            "password": encrypt_cas_password(password, salt),
            "captcha": "",
            "lt": lt,
            "execution": execution,
            "_eventId": "submit",
            "cllt": "userNameLogin",
            "dllt": "generalLogin",
            "rmShown": "1",
        }
        r2 = self.http.post(CAS_LOGIN_URL, params={"service": CAS_SERVICE}, data=form)

        uid = lzc = ""
        candidates = [str(x.url) for x in (list(r2.history) + [r2])] + [r2.text]
        for c in candidates:
            mu = re.search(r"[?&#]uid=([^&#\"'\s]+)", c)
            ml = re.search(r"[?&#]lzc=([^&#\"'\s]+)", c)
            if mu and ml:
                uid, lzc = unquote(mu.group(1)), unquote(ml.group(1))
                break
        if not uid or not lzc:
            # 实测 2026-12-31：CAS 成功 302 到 caslogin.jsp，uid/lzc 写在页面 <script> 的
            #   var uid= '...'; var lzc= '...';
            # 里（不是 URL 参数）。值本身带 + / =，后面 login_other 仍然按 myindex.js 做双重 encode。
            mu = re.search(r"var\s+uid\s*=\s*['\"]([^'\"]*)['\"]", r2.text)
            ml = re.search(r"var\s+lzc\s*=\s*['\"]([^'\"]*)['\"]", r2.text)
            if mu and ml and mu.group(1):
                uid, lzc = mu.group(1), ml.group(1)
        if not uid or not lzc:
            hint = ""
            if "密码错误" in r2.text or "pwdErrorTip" in r2.text and "display: none" not in r2.text:
                hint = "（账号或密码不对）"
            elif "验证码" in r2.text:
                hint = "（可能触发了验证码）"
            raise ZhxgError("统一身份认证登录失败，没拿到单点登录凭据" + hint)
        return uid, lzc

    # ------------------------------------------------------------------ SSO
    def login_other(self, uid: str, lzc: str) -> dict:
        """拿 uid / lzc 去智慧学工换 token + casual 会话密钥。"""
        casual = str(uuid.uuid4())

        # 复刻 myindex.js：它先 encodeURIComponent 一次存进请求体，发请求前又 encodeURIComponent 了一次
        # （即双重编码），这里照抄，避免 uid/lzc 里带特殊字符时对不上。
        uid_enc = quote(quote(uid, safe="-_.!~*'()"), safe="-_.!~*'()")
        lzc_enc = quote(quote(lzc, safe="-_.!~*'()"), safe="-_.!~*'()")
        payload = {
            "yhzh": uid_enc,
            "tyrzpt": "1",
            "caasual": casual,
            "lzc": lzc_enc,
        }
        r = self.http.post(
            LOGIN_OTHER_URL,
            json=payload,
            headers={
                "Content-Type": "application/json;charset=UTF-8",
                "Origin": ZHXG_HOST,
                "Referer": ZHXG_HOST + "/znzhxgpt_web/",
            },
        )
        try:
            body = r.json()
        except Exception as exc:  # noqa: BLE001
            raise ZhxgError(f"换取 token 接口返回异常（HTTP {r.status_code}）") from exc
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        token = body.get("token") or data.get("token") or ""
        if not token:
            msg = body.get("message") or body.get("msg") or str(body)[:150]
            raise ZhxgError(f"智慧学工登录失败：{msg}")
        self.token = token
        self.casual = casual
        return body

    def login(self, xh: str, password: str) -> None:
        uid, lzc = self.cas_login(xh, password)
        self.login_other(uid, lzc)

    # ------------------------------------------------------------- 业务接口
    def api_post(self, path: str, payload: dict) -> dict:
        if not self.token or not self.casual:
            raise ZhxgError("还没登录智慧学工")
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        body = des_hex_encrypt(raw, self.casual)
        r = self.http.post(
            QXJ_API + path,
            content=body,
            headers={
                "token": self.token,
                "Content-Type": "application/json;charset=UTF-8",
                "Origin": ZHXG_HOST,
                "Referer": ZHXG_HOST + "/znzhxgpt_h5/",
            },
        )
        if r.status_code != 200:
            raise ZhxgError(f"接口 HTTP {r.status_code}：{r.text[:120]}")
        try:
            j = r.json()
        except Exception as exc:  # noqa: BLE001
            raise ZhxgError(f"接口返回不是 JSON：{r.text[:120]}") from exc
        code = j.get("code")
        if code is not None and str(code) not in ("200", "0"):
            raise ZhxgError(str(j.get("message") or j.get("msg") or f"接口返回 code={code}"))
        return j

    def query_dk(self, dklb: str = "PA") -> dict:
        """查今日打卡状态：可不可打、是否已打、dkbc、dkNonce……"""
        j = self.api_post("/qxj-padkglxx/queryKqDkbc", {"paramsData": {"dklb": dklb}})
        return j.get("data") or {}

    def check_location(self, jd: float, wd: float, dklb: str = "PA") -> dict:
        """交经纬度，看是否在考勤范围内。返回 {canDk, bxwz, msg, ...}。"""
        j = self.api_post(
            "/qxj-padkglxx/jcqqwzsjsfndk",
            {"paramsData": {"jd": jd, "wd": wd, "dklb": dklb}},
        )
        d = j.get("data")
        if isinstance(d, dict):
            return d
        return {"canDk": bool(d), "bxwz": 0, "msg": ""}

    def submit_padk(
        self,
        *,
        jd: float,
        wd: float,
        dkbc,
        dk_nonce: str,
        accuracy: float = 30,
        dwsj: int | None = None,
        dwly: str = "h5",
        wx_code: str = "",
        dkdz: str = "",
        dksf: str = "",
        dkcs: str = "",
    ) -> dict:
        """提交平安打卡。成功时一般 code=200。"""
        payload = {
            "jd": jd,
            "wd": wd,
            "dkbc": dkbc,
            "dkdz": dkdz,
            "dksf": dksf,
            "dkcs": dkcs,
            "dkNonce": dk_nonce,
            "accuracy": accuracy,
            "dwsj": int(dwsj if dwsj is not None else time.time() * 1000),
            "dwly": dwly,
            "wxCode": wx_code,
        }
        return self.api_post("/qxj-padkglxx/xspadk", payload)
