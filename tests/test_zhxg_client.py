"""离线测试 ZhxgClient 的提交请求：URL、请求头、DES 加密后的字段名/值是否和 H5 一致。

运行：.venv\\Scripts\\python.exe -m unittest tests.test_zhxg_client -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="axdk_test_zhxg_")
os.environ["DATA_DIR"] = _TMP
os.environ.setdefault("SECRET_KEY", "test-secret")
# 离线测试不走真实 SMTP（即使项目根目录 .env 里配了发信邮箱）
os.environ["SMTP_HOST"] = ""
os.environ["SMTP_USER"] = ""
os.environ["SMTP_PASSWORD"] = ""

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import httpx  # noqa: E402
from Crypto.Cipher import DES  # noqa: E402
from Crypto.Util.Padding import unpad  # noqa: E402

from app.zhxg import ZhxgClient, ZhxgError  # noqa: E402

H5_SUBMIT_FIELDS = {"jd", "wd", "dkbc", "dkdz", "dksf", "dkcs", "dkNonce", "accuracy", "dwsj", "dwly", "wxCode"}


def _decrypt(body_hex: str, casual: str) -> dict:
    key = casual.encode("utf-8")[:8]
    raw = DES.new(key, DES.MODE_ECB).decrypt(bytes.fromhex(body_hex))
    return json.loads(unpad(raw, 8).decode("utf-8"))


class ZhxgSubmitTest(unittest.TestCase):
    def _client(self, handler):
        c = ZhxgClient()
        c.token = "TKN"
        c.casual = "abcd1234-5678-90ab-cdef-1234567890ab"
        c.http = httpx.Client(transport=httpx.MockTransport(handler))
        return c

    def test_submit_padk_payload_matches_h5(self):
        got = {}

        def handler(req: httpx.Request) -> httpx.Response:
            got["url"] = str(req.url)
            got["token"] = req.headers.get("token")
            got["ct"] = req.headers.get("content-type")
            got["body"] = req.content.decode()
            return httpx.Response(200, json={"code": 200, "message": "打卡成功"})

        c = self._client(handler)
        res = c.submit_padk(
            jd=112.935192, wd=28.158716, dkbc="2026-12-31 20:00-23:30", dk_nonce="NONCE-1",
            accuracy=30, dwsj=1798704000000, dwly="navigator", wx_code="",
            dkdz="中南大学升华学生公寓", dksf="湖南省", dkcs="长沙市岳麓区",
        )
        self.assertEqual(res["code"], 200)
        self.assertEqual(got["url"], "https://zhxg.csu.edu.cn/znzhxgpt/qxj/qxj-padkglxx/xspadk")
        self.assertEqual(got["token"], "TKN")
        self.assertTrue(got["ct"].startswith("application/json"))
        data = _decrypt(got["body"], c.casual)
        self.assertEqual(set(data.keys()), H5_SUBMIT_FIELDS)
        self.assertEqual(data["jd"], 112.935192)
        self.assertEqual(data["wd"], 28.158716)
        self.assertEqual(data["dkbc"], "2026-12-31 20:00-23:30")
        self.assertEqual(data["dkNonce"], "NONCE-1")
        self.assertEqual(data["accuracy"], 30)
        self.assertEqual(data["dwsj"], 1798704000000)
        self.assertEqual(data["dwly"], "navigator")
        self.assertEqual(data["wxCode"], "")
        self.assertEqual(data["dkdz"], "中南大学升华学生公寓")
        self.assertEqual(data["dksf"], "湖南省")
        self.assertEqual(data["dkcs"], "长沙市岳麓区")

    def test_submit_padk_surfaces_server_message(self):
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"code": 500, "message": "请在微信小程序中打卡"})

        c = self._client(handler)
        with self.assertRaises(ZhxgError) as ctx:
            c.submit_padk(jd=112.9, wd=28.1, dkbc="B", dk_nonce="N")
        self.assertEqual(str(ctx.exception), "请在微信小程序中打卡")

    def test_submit_padk_http_error(self):
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(502, text="bad gateway")

        c = self._client(handler)
        with self.assertRaises(ZhxgError) as ctx:
            c.submit_padk(jd=112.9, wd=28.1, dkbc="B", dk_nonce="N")
        self.assertIn("HTTP 502", str(ctx.exception))

    def test_query_dk_parses_data(self):
        def handler(req: httpx.Request) -> httpx.Response:
            self.assertTrue(str(req.url).endswith("/qxj-padkglxx/queryKqDkbc"))
            body = _decrypt(req.content.decode(), "abcd1234-5678-90ab-cdef-1234567890ab")
            self.assertEqual(body, {"paramsData": {"dklb": "PA"}})
            return httpx.Response(200, json={"code": 200, "data": {"kdk": True, "dkNonce": "N9", "dkbc": "B9"}})

        c = self._client(handler)
        st = c.query_dk("PA")
        self.assertEqual(st["kdk"], True)
        self.assertEqual(st["dkNonce"], "N9")


if __name__ == "__main__":
    unittest.main(verbosity=2)
