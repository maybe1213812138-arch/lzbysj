"""
认证模块：登录、退出、修改密码。
对应论文第 5 章"用户登录与权限控制模块实现"。
"""

from flask import Blueprint, render_template, request, redirect, url_for, session, flash

import db
from auth import verify_password, hash_password, login_required

bp = Blueprint("auth", __name__)


@bp.route("/", methods=["GET"])
def index():
    """根路径：已登录进物料页，未登录进登录页。"""
    if session.get("user_id"):
        return redirect(url_for("material.list_material"))
    return redirect(url_for("auth.login"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return render_template("login.html")

    username = (request.form.get("username") or "").strip()
    password = request.form.get("password") or ""

    user = db.query_one(
        "SELECT id, username, password_hash, real_name, role, status "
        "FROM sys_user WHERE username = %s",
        (username,),
    )

    if not user or not verify_password(password, user["password_hash"]):
        flash("账号或密码错误", "danger")
        return redirect(url_for("auth.login"))

    if user["status"] != 1:
        flash("账号已停用，请联系管理员", "danger")
        return redirect(url_for("auth.login"))

    session["user_id"] = user["id"]
    session["username"] = user["username"]
    session["real_name"] = user["real_name"]
    session["role"] = user["role"]

    # 记录登录日志
    db.execute(
        "INSERT INTO operation_log (user_id, module, action, target, ip) "
        "VALUES (%s, 'auth', 'login', %s, %s)",
        (user["id"], username, request.remote_addr),
    )
    db.commit()

    return redirect(url_for("material.list_material"))


@bp.route("/logout")
def logout():
    session.clear()
    flash("已退出登录", "info")
    return redirect(url_for("auth.login"))


@bp.route("/password", methods=["POST"])
@login_required
def change_password():
    old = request.form.get("old_password") or ""
    new = request.form.get("new_password") or ""

    if len(new) < 6:
        flash("新密码不能少于 6 位", "warning")
        return redirect(request.referrer or url_for("material.list_material"))

    user = db.query_one(
        "SELECT password_hash FROM sys_user WHERE id = %s", (session["user_id"],)
    )
    if not verify_password(old, user["password_hash"]):
        flash("原密码不正确", "danger")
        return redirect(request.referrer or url_for("material.list_material"))

    db.execute(
        "UPDATE sys_user SET password_hash = %s WHERE id = %s",
        (hash_password(new), session["user_id"]),
    )
    db.commit()
    flash("密码修改成功", "success")
    return redirect(url_for("auth.logout"))
