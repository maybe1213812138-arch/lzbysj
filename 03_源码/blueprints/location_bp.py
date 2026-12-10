"""
库位管理模块：列表查询、新增、编辑、启停。

库位编码统一采用“区域-排-位”三段式，例如 A-01-01。
停用采用软删除方式，保留历史单据关联；仍有库存的库位禁止停用。
"""

from decimal import Decimal, InvalidOperation
import re

from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for

import db
from auth import login_required, role_required

bp = Blueprint("location", __name__, url_prefix="/location")

DEFAULT_LOCATION_CODE_PATTERN = r"^(?:[A-Z]-\d{2}-\d{2}|WH\d{2}-[A-Z]\d{2}-\d{2})$"
DEFAULT_LOCATION_CODE_HINT = "A-01-01或WH01-A01-01"


def parse_location_form(form, pattern=DEFAULT_LOCATION_CODE_PATTERN,
                        hint=DEFAULT_LOCATION_CODE_HINT):
    """读取并校验库位表单，返回（规范化字段，错误信息）。"""
    data = {
        "code": (form.get("code") or "").strip().upper(),
        "name": (form.get("name") or "").strip(),
        "area": (form.get("area") or "").strip(),
        "capacity": (form.get("capacity") or "").strip(),
        "remark": (form.get("remark") or "").strip(),
    }

    if not data["code"] or not data["name"]:
        return None, "库位编码和名称不能为空"
    if not re.fullmatch(pattern, data["code"]):
        return None, f"库位编码须符合三段式规则：{hint}"
    if len(data["name"]) > 50 or len(data["area"]) > 50 or len(data["remark"]) > 255:
        return None, "库位名称、区域或备注超出长度限制"

    if data["capacity"]:
        try:
            capacity = Decimal(data["capacity"])
        except InvalidOperation:
            return None, "容量必须是非负数字"
        if not capacity.is_finite() or capacity < 0:
            return None, "容量必须是非负数字"
        # 以字符串传给 PyMySQL，避免浮点数造成精度损失。
        data["capacity"] = format(capacity.normalize(), "f")
    else:
        data["capacity"] = None

    return data, None


def _write_log(action, target):
    """记录库位操作日志，与库位写操作在同一事务中提交。"""
    db.execute(
        "INSERT INTO operation_log (user_id, module, action, target, ip) "
        "VALUES (%s,'location',%s,%s,%s)",
        (session["user_id"], action, str(target), request.remote_addr),
    )


@bp.route("/")
@login_required
def list_location():
    """库位列表：按编码/名称模糊查询，并可按所属区域过滤。"""
    keyword = (request.args.get("kw") or "").strip()
    area = (request.args.get("area") or "").strip()

    sql = (
        "SELECT id, code, name, area, capacity, status, remark "
        "FROM warehouse_location WHERE 1=1"
    )
    args = []
    if keyword:
        sql += " AND (code LIKE %s OR name LIKE %s)"
        args += [f"%{keyword}%", f"%{keyword}%"]
    if area:
        sql += " AND area = %s"
        args.append(area)
    sql += " ORDER BY code"

    rows = db.query_all(sql, tuple(args))
    areas = db.query_all(
        "SELECT DISTINCT area FROM warehouse_location "
        "WHERE area IS NOT NULL AND area <> '' ORDER BY area"
    )
    return render_template(
        "location_list.html", rows=rows, areas=areas, kw=keyword, area=area,
        code_pattern=current_app.config["LOCATION_CODE_PATTERN"],
        code_hint=current_app.config["LOCATION_CODE_HINT"],
    )


@bp.route("/create", methods=["POST"])
@login_required
@role_required("admin", "keeper")
def create_location():
    """新增库位，编码唯一且必须符合三段式规则。"""
    data, error = parse_location_form(
        request.form,
        current_app.config["LOCATION_CODE_PATTERN"],
        current_app.config["LOCATION_CODE_HINT"],
    )
    if error:
        flash(error, "warning")
        return redirect(url_for("location.list_location"))

    if db.query_one("SELECT id FROM warehouse_location WHERE code = %s", (data["code"],)):
        flash(f"库位编码 {data['code']} 已存在", "warning")
        return redirect(url_for("location.list_location"))

    db.execute(
        "INSERT INTO warehouse_location (code, name, area, capacity, remark) "
        "VALUES (%s,%s,%s,%s,%s)",
        (data["code"], data["name"], data["area"] or None,
         data["capacity"], data["remark"] or None),
    )
    _write_log("create", data["code"])
    db.commit()
    flash("库位新增成功", "success")
    return redirect(url_for("location.list_location"))


@bp.route("/<int:lid>/edit", methods=["GET", "POST"])
@login_required
@role_required("admin", "keeper")
def edit_location(lid: int):
    """编辑库位基础资料；状态通过独立的启停操作修改。"""
    row = db.query_one(
        "SELECT id, code, name, area, capacity, status, remark "
        "FROM warehouse_location WHERE id = %s",
        (lid,),
    )
    if not row:
        flash("库位不存在", "danger")
        return redirect(url_for("location.list_location"))

    if request.method == "GET":
        return render_template(
            "location_edit.html", row=row,
            code_pattern=current_app.config["LOCATION_CODE_PATTERN"],
            code_hint=current_app.config["LOCATION_CODE_HINT"],
        )

    data, error = parse_location_form(
        request.form,
        current_app.config["LOCATION_CODE_PATTERN"],
        current_app.config["LOCATION_CODE_HINT"],
    )
    if error:
        flash(error, "warning")
        return render_template(
            "location_edit.html", row={**row, **request.form},
            code_pattern=current_app.config["LOCATION_CODE_PATTERN"],
            code_hint=current_app.config["LOCATION_CODE_HINT"],
        ), 400

    duplicate = db.query_one(
        "SELECT id FROM warehouse_location WHERE code = %s AND id <> %s",
        (data["code"], lid),
    )
    if duplicate:
        flash(f"库位编码 {data['code']} 已存在", "warning")
        return render_template(
            "location_edit.html", row={**row, **request.form},
            code_pattern=current_app.config["LOCATION_CODE_PATTERN"],
            code_hint=current_app.config["LOCATION_CODE_HINT"],
        ), 400

    db.execute(
        "UPDATE warehouse_location "
        "SET code = %s, name = %s, area = %s, capacity = %s, remark = %s "
        "WHERE id = %s",
        (data["code"], data["name"], data["area"] or None,
         data["capacity"], data["remark"] or None, lid),
    )
    _write_log("update", lid)
    db.commit()
    flash("库位资料已更新", "success")
    return redirect(url_for("location.list_location"))


@bp.route("/<int:lid>/toggle", methods=["POST"])
@login_required
@role_required("admin", "keeper")
def toggle_location(lid: int):
    """启停库位；停用前检查现存量，防止有货库位被误停用。"""
    row = db.query_one("SELECT status FROM warehouse_location WHERE id = %s", (lid,))
    if not row:
        flash("库位不存在", "danger")
        return redirect(url_for("location.list_location"))

    if row["status"] == 1:
        stock = db.query_one(
            "SELECT COALESCE(SUM(qty), 0) AS qty FROM inventory WHERE location_id = %s",
            (lid,),
        )
        if stock and Decimal(str(stock["qty"])) > 0:
            flash("该库位仍有库存，请先完成调拨或出库后再停用", "warning")
            return redirect(url_for("location.list_location"))

    new_status = 0 if row["status"] == 1 else 1
    db.execute("UPDATE warehouse_location SET status = %s WHERE id = %s", (new_status, lid))
    _write_log("toggle", lid)
    db.commit()
    flash("库位状态已更新", "success")
    return redirect(url_for("location.list_location"))
