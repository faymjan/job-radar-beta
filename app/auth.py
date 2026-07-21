# -*- coding: utf-8 -*-
"""job-radar-beta v4 · 认证原语: 密码哈希 / 会话令牌签名 / CSRF。

- 密码: PBKDF2-HMAC-SHA256(200k 迭代) + 随机盐, 存储哈希与盐(不存明文)。
- 会话: 服务端生成随机 session_id 存库; Cookie 仅存 sid=<session_id>.<HMAC(SESSION_SECRET, session_id)>。
  前端无法伪造/篡改 session_id(签名校验失败即视为无效)。
- CSRF: 每次登录/创建会话生成随机会话绑定 token, 经响应体下发给前端(非 Cookie),
  前端写操作须带 X-CSRF-Token 头; 服务端比对会话中存储值。
"""
import hashlib, hmac, secrets

import config

def hash_password(pwd):
    salt = secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", pwd.encode("utf-8"), salt, 200000)
    return h.hex(), salt.hex()

def sign_session(session_id):
    s = config.SECRETS["SESSION_SECRET"]
    sig = hmac.new(s.encode(), session_id.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{session_id}.{sig}"

def verify_session(cookie_val):
    if not cookie_val or "." not in cookie_val:
        return False
    sid, sig = cookie_val.split(".", 1)
    exp = hmac.new(config.SECRETS["SESSION_SECRET"].encode(), sid.encode(), hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(exp, sig)

def new_csrf():
    return secrets.token_hex(24)

def verify_csrf(provided, stored):
    return bool(provided) and bool(stored) and hmac.compare_digest(provided, stored)
