"""用户管理模块：管理员新增账号、分配角色、重置临时密码与启停账号。"""

import re
import secrets

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

import db
from auth import hash_password, login_required, role_required

bp = Blueprint("user", __name__, url_prefix="/user")
USERNAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]{2,19}$")
PHONE_PATTERN = re.compile(r"^[0-9+\-]{5,20}$")
ROLES = {"admin": "管理员", "keeper": "仓管员", "qc": "质检员"}


def _write_log(action, target):
    """用户日志只记录账号，不记录密码或密码哈希。"""
    db.execute(
        "INSERT INTO operation_log (user_id, module, action, target, ip) "
        "VALUES (%s,'user',%s,%s,%s)",
        (session["user_id"], action, str(target), request.remote_addr),
    )


@bp.route("/")
@login_required
@role_required("admin")
def list_users():
    rows = db.query_all(
        "SELECT id, username, real_name, role, phone, status, created_at "
        "FROM sys_user ORDER BY id"
    )
    return render_template("user_list.html", rows=rows)


@bp.route("/create", methods=["POST"])
@login_required
@role_required("admin")
def create_user():
    username = (request.form.get("username") or "").strip()
    real_name = (request.form.get("real_name") or "").strip()
    role = (request.form.get("role") or "").strip()
    phone = (request.form.get("phone") or "").strip()

    if not USERNAME_PATTERN.fullmatch(username):
        flash("登录账号须为3至20位字母、数字或下划线，且以字母开头", "warning")
        return redirect(url_for("user.list_users"))
    if not real_name or len(real_name) > 50:
        flash("真实姓名不能为空且不能超过50个字符", "warning")
        return redirect(url_for("user.list_users"))
    if role not in ROLES:
        flash("用户角色不合法", "warning")
        return redirect(url_for("user.list_users"))
    if phone and not PHONE_PATTERN.fullmatch(phone):
        flash("联系电话格式不正确", "warning")
        return redirect(url_for("user.list_users"))
    if db.query_one("SELECT id FROM sys_user WHERE username = %s", (username,)):
        flash(f"登录账号 {username} 已存在", "warning")
        return redirect(url_for("user.list_users"))

    temporary_password = secrets.token_urlsafe(9)
    try:
        db.execute(
            "INSERT INTO sys_user (username, password_hash, real_name, role, phone) "
            "VALUES (%s,%s,%s,%s,%s)",
            (username, hash_password(temporary_password), real_name, role, phone or None),
        )
        _write_log("create", username)
        db.commit()
        flash(f"账号 {username} 已创建，临时密码：{temporary_password}，请仅通过安全渠道告知用户", "success")
    except Exception:
        db.rollback()
        flash("用户创建失败，请稍后重试", "danger")
    return redirect(url_for("user.list_users"))


@bp.route("/<int:user_id>/reset", methods=["POST"])
@login_required
@role_required("admin")
def reset_user_password(user_id: int):
    user = db.query_one("SELECT id, username FROM sys_user WHERE id = %s", (user_id,))
    if not user:
        flash("用户不存在", "danger")
        return redirect(url_for("user.list_users"))

    temporary_password = secrets.token_urlsafe(9)
    try:
        db.execute(
            "UPDATE sys_user SET password_hash = %s WHERE id = %s",
            (hash_password(temporary_password), user_id),
        )
        _write_log("reset_password", user["username"])
        db.commit()
        flash(f"账号 {user['username']} 的临时密码：{temporary_password}，原密码已失效", "success")
    except Exception:
        db.rollback()
        flash("密码重置失败，请稍后重试", "danger")
    return redirect(url_for("user.list_users"))


@bp.route("/<int:user_id>/toggle", methods=["POST"])
@login_required
@role_required("admin")
def toggle_user(user_id: int):
    if user_id == session["user_id"]:
        flash("不能停用当前登录的管理员账号", "warning")
        return redirect(url_for("user.list_users"))

    user = db.query_one("SELECT id, username, role, status FROM sys_user WHERE id = %s", (user_id,))
    if not user:
        flash("用户不存在", "danger")
        return redirect(url_for("user.list_users"))

    if user["status"] == 1 and user["role"] == "admin":
        other_admin = db.query_one(
            "SELECT COUNT(*) AS n FROM sys_user "
            "WHERE role = 'admin' AND status = 1 AND id <> %s",
            (user_id,),
        )
        if not other_admin or int(other_admin["n"]) < 1:
            flash("系统至少需要保留一个可用管理员账号", "warning")
            return redirect(url_for("user.list_users"))

    new_status = 0 if user["status"] == 1 else 1
    try:
        db.execute("UPDATE sys_user SET status = %s WHERE id = %s", (new_status, user_id))
        _write_log("toggle", user["username"])
        db.commit()
        flash("用户状态已更新", "success")
    except Exception:
        db.rollback()
        flash("用户状态更新失败，请稍后重试", "danger")
    return redirect(url_for("user.list_users"))
