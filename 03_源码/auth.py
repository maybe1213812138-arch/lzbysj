"""
认证与权限工具：密码哈希 + 登录校验装饰器 + 角色校验装饰器。

密码存储格式：pbkdf2$迭代次数$盐(hex)$摘要(hex)
用标准库 hashlib 实现 PBKDF2-HMAC-SHA256，不额外依赖第三方加密库。
"""

import hashlib
import hmac
import os
from functools import wraps

from flask import session, redirect, url_for, flash

ITERATIONS = 120000


def hash_password(plain: str, salt: str | None = None) -> str:
    """生成密码哈希串。"""
    salt = salt or os.urandom(16).hex()
    dk = hashlib.pbkdf2_hmac(
        "sha256", plain.encode("utf-8"), bytes.fromhex(salt), ITERATIONS
    ).hex()
    return f"pbkdf2${ITERATIONS}${salt}${dk}"


def verify_password(plain: str, stored: str) -> bool:
    """校验密码，使用 hmac.compare_digest 防时序攻击。"""
    try:
        _, iters, salt, digest = stored.split("$")
        calc = hashlib.pbkdf2_hmac(
            "sha256", plain.encode("utf-8"), bytes.fromhex(salt), int(iters)
        ).hex()
        return hmac.compare_digest(calc, digest)
    except Exception:
        return False


def login_required(view):
    """未登录则跳转登录页。"""

    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            flash("请先登录", "warning")
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)

    return wrapper


def role_required(*allowed_roles):
    """限制指定角色可访问，例如 @role_required('admin', 'keeper')。"""

    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if session.get("role") not in allowed_roles:
                flash("当前角色无权执行该操作", "danger")
                return redirect(url_for("auth.login"))
            return view(*args, **kwargs)

        return wrapper

    return decorator
