"""
入库管理模块 —— 本系统的核心事务示例。
对应论文第 5 章"入库单据流转与库存更新实现"。

单据状态机：draft(草稿) → approved(已审核，此时才真正加库存) / cancelled(作废)
"""

from datetime import datetime

from flask import Blueprint, render_template, request, redirect, url_for, session, flash

import db
from auth import login_required, role_required

bp = Blueprint("inbound", __name__, url_prefix="/inbound")

# 与出库共用同一口径：单笔数量上限 10000
MAX_ITEM_QTY = 10000.0


class InboundCheckError(Exception):
    """入库前的业务校验失败（数量非法 / 缺批次号等），与数据库报错区分提示。"""




def _gen_order_no(prefix: str) -> str:
    """生成单据号：前缀 + 年月日时分秒，够用且不易重复。"""
    return prefix + datetime.now().strftime("%Y%m%d%H%M%S")


@bp.route("/")
@login_required
def list_inbound():
    """入库单列表：按状态过滤，倒序展示。"""
    status = (request.args.get("status") or "").strip()
    sql = (
        "SELECT o.id, o.order_no, o.type, o.supplier, o.status, o.created_at, "
        "u.real_name AS keeper_name, COUNT(i.id) AS item_count "
        "FROM inbound_order o "
        "LEFT JOIN sys_user u ON u.id = o.keeper_id "
        "LEFT JOIN inbound_item i ON i.order_id = o.id "
    )
    args = []
    if status:
        sql += "WHERE o.status = %s "
        args.append(status)
    sql += "GROUP BY o.id ORDER BY o.id DESC"

    rows = db.query_all(sql, tuple(args))

    # 单据明细，用于页面展开显示
    items = db.query_all(
        "SELECT i.order_id, m.code, m.name, m.unit, l.code AS loc_code, i.batch_no, i.qty "
        "FROM inbound_item i "
        "JOIN material m ON m.id = i.material_id "
        "JOIN warehouse_location l ON l.id = i.location_id "
        "ORDER BY i.id"
    )
    item_map = {}
    for it in items:
        item_map.setdefault(it["order_id"], []).append(it)

    return render_template(
        "inbound_list.html", rows=rows, item_map=item_map, status=status
    )


@bp.route("/create", methods=["GET", "POST"])
@login_required
@role_required("admin", "keeper")
def create_inbound():
    """新建入库单（草稿态，不动库存）。"""
    if request.method == "GET":
        materials = db.query_all(
            "SELECT id, code, name, unit FROM material WHERE status = 1 ORDER BY code"
        )
        locations = db.query_all(
            "SELECT id, code, name FROM warehouse_location WHERE status = 1 ORDER BY code"
        )
        return render_template(
            "inbound_create.html", materials=materials, locations=locations
        )

    order_no = _gen_order_no("RK")
    order_type = request.form.get("type") or "purchase"
    supplier = (request.form.get("supplier") or "").strip()

    material_id = request.form.get("material_id")
    location_id = request.form.get("location_id")
    batch_no = (request.form.get("batch_no") or "").strip()
    qty = request.form.get("qty")

    if not (material_id and location_id and qty):
        flash("物料、库位、数量均为必填", "warning")
        return redirect(url_for("inbound.create_inbound"))

    try:
        qty_val = float(qty)
        if qty_val <= 0:
            raise ValueError
    except ValueError:
        flash("数量必须是大于 0 的数字", "warning")
        return redirect(url_for("inbound.create_inbound"))
    if qty_val > MAX_ITEM_QTY:
        flash(f"单笔入库数量不得超过 {MAX_ITEM_QTY:g}", "warning")
        return redirect(url_for("inbound.create_inbound"))

    try:
        order_id = db.execute(
            "INSERT INTO inbound_order (order_no, type, supplier, status, keeper_id) "
            "VALUES (%s,%s,%s,'draft',%s)",
            (order_no, order_type, supplier, session["user_id"]),
        )
        db.execute(
            "INSERT INTO inbound_item (order_id, material_id, location_id, batch_no, qty) "
            "VALUES (%s,%s,%s,%s,%s)",
            (order_id, material_id, location_id, batch_no or None, qty_val),
        )
        db.commit()
    except Exception as e:
        db.rollback()
        flash(f"创建失败：{e}", "danger")
        return redirect(url_for("inbound.create_inbound"))

    flash(f"入库单 {order_no} 已创建（草稿）", "success")
    return redirect(url_for("inbound.list_inbound"))


@bp.route("/approve/<int:order_id>", methods=["POST"])
@login_required
@role_required("admin", "keeper")
def approve_inbound(order_id: int):
    """
    审核入库单 —— 核心事务。

    一个事务内完成：
      1. 校验单据状态为 draft
      2. 每条明细：批次不存在则创建（质检状态 pending）
      3. 库存表按 "物料+库位+批次" 增或改
      4. 单据置为 approved，写审核人/时间
      5. 写操作日志
    任意一步失败，整体回滚，库存不会出现"加了一半"的情况。
    """
    order = db.query_one(
        "SELECT id, order_no, status FROM inbound_order WHERE id = %s", (order_id,)
    )
    if not order:
        flash("入库单不存在", "danger")
        return redirect(url_for("inbound.list_inbound"))

    if order["status"] != "draft":
        flash("只有草稿状态的单据可以审核", "warning")
        return redirect(url_for("inbound.list_inbound"))

    items = db.query_all(
        "SELECT material_id, location_id, batch_no, qty FROM inbound_item WHERE order_id = %s",
        (order_id,),
    )
    if not items:
        flash("单据没有明细，无法审核", "warning")
        return redirect(url_for("inbound.list_inbound"))

    try:
        for it in items:
            # 0) 数量校验：负数入库会把库存"倒扣"，超过 1 万违反任务书上限
            qty = float(it["qty"])
            if qty <= 0:
                raise InboundCheckError(f"入库数量必须大于 0，当前为 {qty:g}")
            if qty > MAX_ITEM_QTY:
                raise InboundCheckError(
                    f"单笔入库数量不得超过 {MAX_ITEM_QTY:g}，当前为 {qty:g}"
                )

            batch_id = None

            # 1) 批次处理：按批次管理的物料必须有批次号
            if it["batch_no"]:
                b = db.query_one(
                    "SELECT id FROM batch WHERE material_id = %s AND batch_no = %s",
                    (it["material_id"], it["batch_no"]),
                )
                if b:
                    batch_id = b["id"]
                else:
                    batch_id = db.execute(
                        "INSERT INTO batch (material_id, batch_no, supplier, in_date, qc_status) "
                        "VALUES (%s,%s,%s,CURDATE(),'pending')",
                        (it["material_id"], it["batch_no"], None),
                    )

            # 2) 库存处理：存在则加，不存在则插入
            inv = db.query_one(
                "SELECT id, qty FROM inventory "
                "WHERE material_id = %s AND location_id = %s AND batch_id <=> %s",
                (it["material_id"], it["location_id"], batch_id),
            )
            if inv:
                db.execute(
                    "UPDATE inventory SET qty = qty + %s WHERE id = %s",
                    (it["qty"], inv["id"]),
                )
            else:
                db.execute(
                    "INSERT INTO inventory (material_id, location_id, batch_id, qty) "
                    "VALUES (%s,%s,%s,%s)",
                    (it["material_id"], it["location_id"], batch_id, it["qty"]),
                )

        # 3) 单据状态流转
        db.execute(
            "UPDATE inbound_order SET status = 'approved', approver_id = %s, "
            "approve_time = NOW() WHERE id = %s",
            (session["user_id"], order_id),
        )

        # 4) 操作日志
        db.execute(
            "INSERT INTO operation_log (user_id, module, action, target, ip) "
            "VALUES (%s,'inbound','approve',%s,%s)",
            (session["user_id"], order["order_no"], request.remote_addr),
        )

        db.commit()
    except InboundCheckError as e:
        db.rollback()
        flash(f"审核未通过，已回滚：{e}", "warning")
        return redirect(url_for("inbound.list_inbound"))
    except Exception as e:
        db.rollback()
        flash(f"审核失败，已回滚：{e}", "danger")
        return redirect(url_for("inbound.list_inbound"))

    flash(f"入库单 {order['order_no']} 审核通过，库存已更新", "success")
    return redirect(url_for("inbound.list_inbound"))
