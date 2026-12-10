"""
物料管理模块：列表、新增、编辑、启停。
对应论文第 5 章"物料基础数据管理模块实现"，其余基础数据
（库位 warehouse_location）按同一模式复制即可。
"""

from flask import Blueprint, current_app, render_template, request, redirect, url_for, session, flash
from decimal import Decimal, InvalidOperation
import re

import db
from auth import login_required, role_required

bp = Blueprint("material", __name__, url_prefix="/material")


def validate_material_name(name, pattern):
    """按可配置正则校验“品类·规格·颜色”等物料命名规范。"""
    return bool(name and len(name) <= 100 and re.fullmatch(pattern, name))


@bp.route("/")
@login_required
def list_material():
    """物料列表：支持按名称/编码模糊查询、按类别过滤。"""
    keyword = (request.args.get("kw") or "").strip()
    category = (request.args.get("category") or "").strip()

    sql = (
        "SELECT id, code, name, category, spec, unit, safety_stock, "
        "batch_managed, status, remark FROM material WHERE 1=1"
    )
    args = []
    if keyword:
        sql += " AND (code LIKE %s OR name LIKE %s)"
        args += [f"%{keyword}%", f"%{keyword}%"]
    if category:
        sql += " AND category = %s"
        args.append(category)
    sql += " ORDER BY id DESC"

    rows = db.query_all(sql, tuple(args))
    return render_template(
        "material_list.html", rows=rows, kw=keyword, category=category,
        name_pattern=current_app.config["MATERIAL_NAME_PATTERN"],
        name_hint=current_app.config["MATERIAL_NAME_HINT"],
    )


@bp.route("/create", methods=["POST"])
@login_required
@role_required("admin", "keeper")
def create_material():
    """新增物料。编码唯一，重复时给提示而不是抛数据库异常。"""
    code = (request.form.get("code") or "").strip()
    name = (request.form.get("name") or "").strip()
    category = request.form.get("category") or "yarn"
    spec = (request.form.get("spec") or "").strip()
    unit = (request.form.get("unit") or "kg").strip()
    safety_stock = request.form.get("safety_stock") or 0

    if not code or not name:
        flash("物料编码和名称不能为空", "warning")
        return redirect(url_for("material.list_material"))

    if not validate_material_name(name, current_app.config["MATERIAL_NAME_PATTERN"]):
        flash(f"物料名称须符合：{current_app.config['MATERIAL_NAME_HINT']}", "warning")
        return redirect(url_for("material.list_material"))

    if db.query_one("SELECT id FROM material WHERE code = %s", (code,)):
        flash(f"物料编码 {code} 已存在", "warning")
        return redirect(url_for("material.list_material"))

    db.execute(
        "INSERT INTO material (code, name, category, spec, unit, safety_stock) "
        "VALUES (%s,%s,%s,%s,%s,%s)",
        (code, name, category, spec, unit, safety_stock),
    )
    db.execute(
        "INSERT INTO operation_log (user_id, module, action, target, ip) "
        "VALUES (%s,'material','create',%s,%s)",
        (session["user_id"], code, request.remote_addr),
    )
    db.commit()
    flash("物料新增成功", "success")
    return redirect(url_for("material.list_material"))


@bp.route("/<int:mid>/edit", methods=["GET", "POST"])
@login_required
@role_required("admin", "keeper")
def edit_material(mid: int):
    """编辑物料基础资料；启停仍由独立操作完成，保留历史单据关联。"""
    row = db.query_one(
        "SELECT id, code, name, category, spec, unit, safety_stock, "
        "batch_managed, status, remark FROM material WHERE id = %s",
        (mid,),
    )
    if not row:
        flash("物料不存在", "danger")
        return redirect(url_for("material.list_material"))

    if request.method == "GET":
        return render_template(
            "material_edit.html", row=row,
            name_pattern=current_app.config["MATERIAL_NAME_PATTERN"],
            name_hint=current_app.config["MATERIAL_NAME_HINT"],
        )

    code = (request.form.get("code") or "").strip()
    name = (request.form.get("name") or "").strip()
    category = request.form.get("category") or "yarn"
    spec = (request.form.get("spec") or "").strip()
    unit = (request.form.get("unit") or "kg").strip()
    safety_stock = (request.form.get("safety_stock") or "0").strip()
    remark = (request.form.get("remark") or "").strip()

    error = None
    if not code or not name:
        error = "物料编码和名称不能为空"
    elif not validate_material_name(name, current_app.config["MATERIAL_NAME_PATTERN"]):
        error = f"物料名称须符合：{current_app.config['MATERIAL_NAME_HINT']}"
    elif category not in {"yarn", "fabric", "finished"}:
        error = "物料类别不合法"
    try:
        safety_value = Decimal(safety_stock)
        if not safety_value.is_finite() or safety_value < 0:
            error = "安全库存必须是非负数字"
    except InvalidOperation:
        error = "安全库存必须是非负数字"

    if error:
        flash(error, "warning")
        return render_template(
            "material_edit.html", row={**row, **request.form},
            name_pattern=current_app.config["MATERIAL_NAME_PATTERN"],
            name_hint=current_app.config["MATERIAL_NAME_HINT"],
        ), 400

    duplicate = db.query_one(
        "SELECT id FROM material WHERE code = %s AND id <> %s", (code, mid)
    )
    if duplicate:
        flash(f"物料编码 {code} 已存在", "warning")
        return render_template(
            "material_edit.html", row={**row, **request.form},
            name_pattern=current_app.config["MATERIAL_NAME_PATTERN"],
            name_hint=current_app.config["MATERIAL_NAME_HINT"],
        ), 400

    db.execute(
        "UPDATE material SET code = %s, name = %s, category = %s, spec = %s, "
        "unit = %s, safety_stock = %s, remark = %s WHERE id = %s",
        (code, name, category, spec, unit, format(safety_value.normalize(), "f"),
         remark or None, mid),
    )
    db.execute(
        "INSERT INTO operation_log (user_id, module, action, target, ip) "
        "VALUES (%s,'material','update',%s,%s)",
        (session["user_id"], str(mid), request.remote_addr),
    )
    db.commit()
    flash("物料资料已更新", "success")
    return redirect(url_for("material.list_material"))


@bp.route("/<int:mid>/toggle", methods=["POST"])
@login_required
@role_required("admin", "keeper")
def toggle_material(mid: int):
    """启用/停用物料（软删除思路：停用而非物理删除，保留历史单据关联）。"""
    row = db.query_one("SELECT status FROM material WHERE id = %s", (mid,))
    if not row:
        flash("物料不存在", "danger")
        return redirect(url_for("material.list_material"))

    new_status = 0 if row["status"] == 1 else 1
    db.execute("UPDATE material SET status = %s WHERE id = %s", (new_status, mid))
    db.execute(
        "INSERT INTO operation_log (user_id, module, action, target, ip) "
        "VALUES (%s,'material','toggle',%s,%s)",
        (session["user_id"], str(mid), request.remote_addr),
    )
    db.commit()
    flash("状态已更新", "success")
    return redirect(url_for("material.list_material"))
