"""
盘点管理模块：按库位生成账面快照、录入实盘数量、审核盘盈盘亏。

审核时逐行锁定库存并复核账面快照；快照过期或实盘数小于锁定量时，
整个事务回滚，避免覆盖盘点期间发生的新出入库。
"""

from datetime import datetime
from decimal import Decimal, InvalidOperation

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

import db
from auth import login_required, role_required

bp = Blueprint("stocktake", __name__, url_prefix="/stocktake")
MAX_ACTUAL_QTY = Decimal("10000")


class StocktakeCheckError(Exception):
    """盘点业务校验失败。"""


def parse_actual_qty(raw):
    """实盘数量必须为0至10000的有限数字。"""
    try:
        qty = Decimal((raw or "").strip())
    except (InvalidOperation, AttributeError):
        raise StocktakeCheckError("实盘数量必须是0至10000的数字")
    if not qty.is_finite() or qty < 0 or qty > MAX_ACTUAL_QTY:
        raise StocktakeCheckError("实盘数量必须是0至10000的数字")
    return qty


def _write_log(action, target, detail=None):
    db.execute(
        "INSERT INTO operation_log (user_id, module, action, target, detail, ip) "
        "VALUES (%s,'stocktake',%s,%s,%s,%s)",
        (session["user_id"], action, str(target), detail, request.remote_addr),
    )


def _get_order(order_id):
    return db.query_one("SELECT * FROM stock_check_order WHERE id = %s", (order_id,))


def _get_items(order_id, with_names=False):
    if with_names:
        return db.query_all(
            "SELECT i.id, i.material_id, i.batch_id, i.book_qty, i.actual_qty, "
            "m.code AS material_code, m.name AS material_name, m.unit, b.batch_no "
            "FROM stock_check_item i JOIN material m ON m.id = i.material_id "
            "LEFT JOIN batch b ON b.id = i.batch_id WHERE i.order_id = %s ORDER BY i.id",
            (order_id,),
        )
    return db.query_all(
        "SELECT id, material_id, batch_id, book_qty, actual_qty "
        "FROM stock_check_item WHERE order_id = %s ORDER BY id",
        (order_id,),
    )


@bp.route("/")
@login_required
def list_stocktake():
    """盘点单列表，显示库位、明细及盘盈盘亏合计。"""
    status = (request.args.get("status") or "").strip()
    sql = (
        "SELECT o.id, o.order_no, o.status, o.created_at, l.code AS location_code, "
        "u.real_name AS keeper_name, COUNT(i.id) AS item_count, "
        "COALESCE(SUM(i.diff_qty), 0) AS total_diff "
        "FROM stock_check_order o JOIN warehouse_location l ON l.id = o.location_id "
        "LEFT JOIN sys_user u ON u.id = o.keeper_id "
        "LEFT JOIN stock_check_item i ON i.order_id = o.id "
    )
    args = []
    if status:
        sql += "WHERE o.status = %s "
        args.append(status)
    sql += "GROUP BY o.id ORDER BY o.id DESC"
    rows = db.query_all(sql, tuple(args))
    return render_template("stocktake_list.html", rows=rows, status=status)


@bp.route("/create", methods=["GET", "POST"])
@login_required
@role_required("admin", "keeper")
def create_stocktake():
    """按库位创建盘点草稿，并将当前库存复制为账面/实盘初始值。"""
    if request.method == "GET":
        locations = db.query_all(
            "SELECT id, code, name FROM warehouse_location WHERE status = 1 ORDER BY code"
        )
        return render_template("stocktake_create.html", locations=locations)

    try:
        location_id = int(request.form.get("location_id"))
    except (TypeError, ValueError):
        flash("请选择有效的盘点库位", "warning")
        return redirect(url_for("stocktake.create_stocktake"))
    remark = (request.form.get("remark") or "").strip()
    if not db.query_one(
        "SELECT id FROM warehouse_location WHERE id = %s AND status = 1", (location_id,)
    ):
        flash("盘点库位不存在或已停用", "warning")
        return redirect(url_for("stocktake.create_stocktake"))

    stocks = db.query_all(
        "SELECT material_id, batch_id, qty FROM inventory "
        "WHERE location_id = %s ORDER BY material_id, batch_id",
        (location_id,),
    )
    if not stocks:
        flash("该库位暂无库存记录，无需生成盘点单", "warning")
        return redirect(url_for("stocktake.create_stocktake"))

    order_no = "PD" + datetime.now().strftime("%Y%m%d%H%M%S")
    try:
        order_id = db.execute(
            "INSERT INTO stock_check_order (order_no, location_id, status, keeper_id, remark) "
            "VALUES (%s,%s,'draft',%s,%s)",
            (order_no, location_id, session["user_id"], remark or None),
        )
        for stock in stocks:
            db.execute(
                "INSERT INTO stock_check_item "
                "(order_id, material_id, batch_id, book_qty, actual_qty) "
                "VALUES (%s,%s,%s,%s,%s)",
                (order_id, stock["material_id"], stock["batch_id"], stock["qty"], stock["qty"]),
            )
        _write_log("create", order_no)
        db.commit()
    except Exception:
        db.rollback()
        flash("盘点单创建失败，请稍后重试", "danger")
        return redirect(url_for("stocktake.create_stocktake"))

    flash(f"盘点单 {order_no} 已创建，请录入实盘数量", "success")
    return redirect(url_for("stocktake.count_stocktake", order_id=order_id))


@bp.route("/<int:order_id>/count", methods=["GET", "POST"])
@login_required
@role_required("admin", "keeper")
def count_stocktake(order_id: int):
    """录入实盘数量，仅更新盘点草稿，不提前修改库存。"""
    order = _get_order(order_id)
    if not order:
        flash("盘点单不存在", "danger")
        return redirect(url_for("stocktake.list_stocktake"))
    if order["status"] != "draft":
        flash("仅草稿状态的盘点单可录入实盘数量", "warning")
        return redirect(url_for("stocktake.list_stocktake"))

    items = _get_items(order_id, with_names=True)
    if request.method == "GET":
        return render_template("stocktake_count.html", order=order, items=items)

    try:
        actual_values = []
        for item in items:
            qty = parse_actual_qty(request.form.get(f"actual_{item['id']}"))
            actual_values.append((item["id"], qty))
    except StocktakeCheckError as exc:
        flash(str(exc), "warning")
        return render_template("stocktake_count.html", order=order, items=items), 400

    try:
        for item_id, qty in actual_values:
            db.execute(
                "UPDATE stock_check_item SET actual_qty = %s WHERE id = %s AND order_id = %s",
                (qty, item_id, order_id),
            )
        _write_log("count", order["order_no"])
        db.commit()
        flash("实盘数量已保存，请核对后审核", "success")
    except Exception:
        db.rollback()
        flash("实盘数量保存失败，请稍后重试", "danger")
    return redirect(url_for("stocktake.count_stocktake", order_id=order_id))


@bp.route("/approve/<int:order_id>", methods=["POST"])
@login_required
@role_required("admin", "keeper")
def approve_stocktake(order_id: int):
    """审核盘点单：复核快照后按实盘量调整库存，并记录总差异。"""
    try:
        order = _get_order(order_id)
        if not order:
            raise StocktakeCheckError("盘点单不存在")
        if order["status"] != "draft":
            raise StocktakeCheckError("仅草稿状态的盘点单可审核")
        items = _get_items(order_id)
        if not items:
            raise StocktakeCheckError("盘点单没有明细，不能审核")

        total_diff = Decimal("0")
        for item in items:
            actual = parse_actual_qty(str(item["actual_qty"]))
            book = Decimal(str(item["book_qty"]))
            current = db.query_one(
                "SELECT id, qty, locked_qty FROM inventory "
                "WHERE material_id = %s AND location_id = %s AND batch_id <=> %s FOR UPDATE",
                (item["material_id"], order["location_id"], item["batch_id"]),
            )
            if not current:
                raise StocktakeCheckError("库存记录不存在，账面快照已失效，请重新盘点")
            if Decimal(str(current["qty"])) != book:
                raise StocktakeCheckError("盘点期间账面库存已变化，请重新创建盘点单")
            if actual < Decimal(str(current["locked_qty"])):
                raise StocktakeCheckError("实盘数量小于库存锁定量，不能审核")

            db.execute("UPDATE inventory SET qty = %s WHERE id = %s", (actual, current["id"]))
            total_diff += actual - book

        db.execute(
            "UPDATE stock_check_order SET status = 'approved', approver_id = %s, "
            "approve_time = NOW() WHERE id = %s",
            (session["user_id"], order_id),
        )
        _write_log("approve", order["order_no"], f"盘盈盘亏合计：{total_diff}")
        db.commit()
        flash(f"盘点单 {order['order_no']} 审核完成，差异合计 {total_diff}", "success")
    except StocktakeCheckError as exc:
        db.rollback()
        flash(str(exc), "warning")
    except Exception:
        db.rollback()
        flash("盘点审核失败，事务已回滚", "danger")
    return redirect(url_for("stocktake.list_stocktake"))
