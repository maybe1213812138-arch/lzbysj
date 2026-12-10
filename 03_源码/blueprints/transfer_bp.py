"""
调拨管理模块：草稿创建、列表查询与审核移库。

审核在同一数据库事务内完成“调出扣减、调入增加”，企业总库存不变。
源库存行使用 FOR UPDATE 行锁，防止并发审核造成负库存。
"""

from datetime import datetime
from decimal import Decimal, InvalidOperation

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

import db
from auth import login_required, role_required

bp = Blueprint("transfer", __name__, url_prefix="/transfer")
MAX_ITEM_QTY = Decimal("10000")


class TransferCheckError(Exception):
    """调拨业务校验失败，审核事务必须整体回滚。"""


def parse_transfer_qty(raw):
    """校验单笔调拨数量：大于0且不超过10000。"""
    try:
        qty = Decimal((raw or "").strip())
    except (InvalidOperation, AttributeError):
        raise TransferCheckError("调拨数量必须是大于0且不超过10000的数字")
    if not qty.is_finite() or qty <= 0 or qty > MAX_ITEM_QTY:
        raise TransferCheckError("调拨数量必须是大于0且不超过10000的数字")
    return qty


def _gen_order_no():
    return "DB" + datetime.now().strftime("%Y%m%d%H%M%S")


def _write_log(action, target):
    db.execute(
        "INSERT INTO operation_log (user_id, module, action, target, ip) "
        "VALUES (%s,'transfer',%s,%s,%s)",
        (session["user_id"], action, str(target), request.remote_addr),
    )


@bp.route("/")
@login_required
def list_transfer():
    """调拨单列表，支持按状态筛选并展开明细。"""
    status = (request.args.get("status") or "").strip()
    sql = (
        "SELECT o.id, o.order_no, o.status, o.remark, o.created_at, "
        "u.real_name AS keeper_name, fl.code AS from_code, tl.code AS to_code, "
        "COUNT(i.id) AS item_count "
        "FROM transfer_order o "
        "LEFT JOIN sys_user u ON u.id = o.keeper_id "
        "JOIN warehouse_location fl ON fl.id = o.from_location_id "
        "JOIN warehouse_location tl ON tl.id = o.to_location_id "
        "LEFT JOIN transfer_item i ON i.order_id = o.id "
    )
    args = []
    if status:
        sql += "WHERE o.status = %s "
        args.append(status)
    sql += "GROUP BY o.id ORDER BY o.id DESC"
    rows = db.query_all(sql, tuple(args))

    items = db.query_all(
        "SELECT i.order_id, m.code, m.name, m.unit, b.batch_no, i.qty "
        "FROM transfer_item i "
        "JOIN material m ON m.id = i.material_id "
        "LEFT JOIN batch b ON b.id = i.batch_id ORDER BY i.id"
    )
    item_map = {}
    for item in items:
        item_map.setdefault(item["order_id"], []).append(item)
    return render_template(
        "transfer_list.html", rows=rows, item_map=item_map, status=status
    )


@bp.route("/create", methods=["GET", "POST"])
@login_required
@role_required("admin", "keeper")
def create_transfer():
    """创建调拨草稿，仅写单据；库存余量在审核时重新加锁校验。"""
    if request.method == "GET":
        stocks = db.query_all(
            "SELECT v.id, v.qty, m.code, m.name, m.unit, "
            "l.code AS loc_code, b.batch_no "
            "FROM inventory v "
            "JOIN material m ON m.id = v.material_id "
            "JOIN warehouse_location l ON l.id = v.location_id "
            "LEFT JOIN batch b ON b.id = v.batch_id "
            "WHERE v.qty > 0 ORDER BY m.code, l.code"
        )
        locations = db.query_all(
            "SELECT id, code, name FROM warehouse_location WHERE status = 1 ORDER BY code"
        )
        return render_template("transfer_create.html", stocks=stocks, locations=locations)

    inventory_id = request.form.get("inventory_id")
    to_location_id = request.form.get("to_location_id")
    remark = (request.form.get("remark") or "").strip()

    try:
        inv_id = int(inventory_id)
        target_id = int(to_location_id)
        qty = parse_transfer_qty(request.form.get("qty"))
    except (TypeError, ValueError):
        flash("库存条目或调入库位参数无效", "warning")
        return redirect(url_for("transfer.create_transfer"))
    except TransferCheckError as exc:
        flash(str(exc), "warning")
        return redirect(url_for("transfer.create_transfer"))

    stock = db.query_one(
        "SELECT id, material_id, location_id, batch_id FROM inventory WHERE id = %s",
        (inv_id,),
    )
    if not stock:
        flash("所选库存条目不存在", "warning")
        return redirect(url_for("transfer.create_transfer"))
    if stock["location_id"] == target_id:
        flash("调出库位与调入库位不能相同", "warning")
        return redirect(url_for("transfer.create_transfer"))
    if not db.query_one(
        "SELECT id FROM warehouse_location WHERE id = %s AND status = 1", (target_id,)
    ):
        flash("调入库位不存在或已停用", "warning")
        return redirect(url_for("transfer.create_transfer"))

    order_no = _gen_order_no()
    try:
        order_id = db.execute(
            "INSERT INTO transfer_order "
            "(order_no, from_location_id, to_location_id, status, keeper_id, remark) "
            "VALUES (%s,%s,%s,'draft',%s,%s)",
            (order_no, stock["location_id"], target_id, session["user_id"], remark or None),
        )
        db.execute(
            "INSERT INTO transfer_item (order_id, material_id, batch_id, qty) "
            "VALUES (%s,%s,%s,%s)",
            (order_id, stock["material_id"], stock["batch_id"], qty),
        )
        _write_log("create", order_no)
        db.commit()
    except Exception:
        db.rollback()
        flash("调拨单创建失败，请稍后重试", "danger")
        return redirect(url_for("transfer.create_transfer"))

    flash(f"调拨单 {order_no} 已创建（草稿）", "success")
    return redirect(url_for("transfer.list_transfer"))


@bp.route("/approve/<int:order_id>", methods=["POST"])
@login_required
@role_required("admin", "keeper")
def approve_transfer(order_id: int):
    """审核调拨单：锁定源库存，在同一事务内扣减源库位并增加目标库位。"""
    try:
        order = db.query_one("SELECT * FROM transfer_order WHERE id = %s", (order_id,))
        if not order:
            raise TransferCheckError("调拨单不存在")
        if order["status"] != "draft":
            raise TransferCheckError("仅草稿状态的调拨单可审核")
        if order["from_location_id"] == order["to_location_id"]:
            raise TransferCheckError("调出库位与调入库位不能相同")
        if not db.query_one(
            "SELECT id FROM warehouse_location WHERE id = %s AND status = 1",
            (order["to_location_id"],),
        ):
            raise TransferCheckError("调入库位不存在或已停用")

        items = db.query_all(
            "SELECT material_id, batch_id, qty FROM transfer_item WHERE order_id = %s",
            (order_id,),
        )
        if not items:
            raise TransferCheckError("调拨单没有明细，不能审核")

        for item in items:
            qty = parse_transfer_qty(str(item["qty"]))
            key_args = (item["material_id"], order["from_location_id"], item["batch_id"])
            source = db.query_one(
                "SELECT id, qty FROM inventory "
                "WHERE material_id = %s AND location_id = %s AND batch_id <=> %s FOR UPDATE",
                key_args,
            )
            if not source or Decimal(str(source["qty"])) < qty:
                available = Decimal("0") if not source else Decimal(str(source["qty"]))
                raise TransferCheckError(f"调出库位库存不足，现存{available}，需要{qty}")

            db.execute("UPDATE inventory SET qty = qty - %s WHERE id = %s", (qty, source["id"]))

            target = db.query_one(
                "SELECT id, qty FROM inventory "
                "WHERE material_id = %s AND location_id = %s AND batch_id <=> %s FOR UPDATE",
                (item["material_id"], order["to_location_id"], item["batch_id"]),
            )
            if target:
                db.execute(
                    "UPDATE inventory SET qty = qty + %s WHERE id = %s", (qty, target["id"])
                )
            else:
                db.execute(
                    "INSERT INTO inventory (material_id, location_id, batch_id, qty) "
                    "VALUES (%s,%s,%s,%s)",
                    (item["material_id"], order["to_location_id"], item["batch_id"], qty),
                )

        db.execute(
            "UPDATE transfer_order SET status = 'approved', approver_id = %s, "
            "approve_time = NOW() WHERE id = %s",
            (session["user_id"], order_id),
        )
        _write_log("approve", order["order_no"])
        db.commit()
        flash(f"调拨单 {order['order_no']} 审核完成，库存已移库", "success")
    except TransferCheckError as exc:
        db.rollback()
        flash(str(exc), "warning")
    except Exception:
        db.rollback()
        flash("调拨审核失败，事务已回滚", "danger")
    return redirect(url_for("transfer.list_transfer"))
