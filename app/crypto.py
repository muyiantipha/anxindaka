"""站点用到的加解密工具：

- Fernet：加密保存到数据库里的学校账号密码
- DES-ECB（PKCS7，输出 hex）：智慧学工 H5 接口的 postDes 请求体（key = casual 的前 8 字节）
- AES-CBC（PKCS7，输出 base64）：中南统一身份认证（CAS）的密码加密
"""
from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet
from Crypto.Cipher import AES, DES
from Crypto.Util.Padding import pad

from . import config

_fernet: Fernet | None = None


def _get_fernet() -> Fernet:
    global _fernet
    if _fernet is None:
        key = base64.urlsafe_b64encode(hashlib.sha256(config.secret_key()).digest())
        _fernet = Fernet(key)
    return _fernet


def encrypt_str(s: str) -> str:
    """把学工账号密码加密成可入库的字符串。"""
    return _get_fernet().encrypt(s.encode("utf-8")).decode("ascii")


def decrypt_str(s: str) -> str:
    return _get_fernet().decrypt(s.encode("ascii")).decode("utf-8")


def des_hex_encrypt(data: bytes, key_str: str) -> str:
    """对应前端 CryptoJS.DES.encrypt(JSON, Utf8.parse(casual), ECB/Pkcs7).ciphertext.toString()。

    CryptoJS 的 DES keySize 是 64 位，Key 长于 8 字节时只用前 8 字节。
    """
    key = key_str.encode("utf-8")[:8]
    cipher = DES.new(key, DES.MODE_ECB)
    return cipher.encrypt(pad(data, 8)).hex()


def aes_cbc_b64(plaintext: str, key: str, iv: str) -> str:
    """CAS 页面 encrypt.js 的 getAesString：AES-CBC-PKCS7，key/iv 都按 UTF-8 字节。"""
    cipher = AES.new(key.encode("utf-8"), AES.MODE_CBC, iv.encode("utf-8"))
    return base64.b64encode(cipher.encrypt(pad(plaintext.encode("utf-8"), 16))).decode("ascii")
