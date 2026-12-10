"""
库存查询与预警模块 + 批次追溯。
对应论文第 5 章"库存实时查询、安全库存预警与批次追溯实现"。
"""

from flask import Blueprint, render_template, request

import db
from auth import login_required

bp = Blueprint("inventory", __name__, url_prefix="/inventory")


@bp.route("/")
@login_required
def list_inventory():
    """
    库存明细：物料 + 库位 + 批次 三维展示。
    同时给出"按物料汇总"与"安全库存预警"两块数据。
    """
    keyword = (request.args.get("kw") or "").strip()
    location_id = request.args.get("location_id", type=int)

    sql = (
        "SELECT m.code, m.name, m.unit, l.code AS loc_code, l.area, "
        "b.batch_no, b.qc_status, inv.qty, inv.updated_at "
        "FROM inventory inv "
        "JOIN material m ON m.id = inv.material_id "
        "JOIN warehouse_location l ON l.id = inv.location_id "
        "LEFT JOIN batch b ON b.id = inv.batch_id "
    )
    conditions = []
    args = []
    if keyword:
        conditions.append("(m.code LIKE %s OR m.name LIKE %s)")
        args += [f"%{keyword}%", f"%{keyword}%"]
    if location_id is not None:
        conditions.append("inv.location_id = %s")
        args.append(location_id)
    if conditions:
        sql += "WHERE " + " AND ".join(conditions) + " "
    sql += "ORDER BY m.code, l.code, b.batch_no"

    rows = db.query_all(sql, tuple(args))
    locations = db.query_all(
        "SELECT id, code, name FROM warehouse_location WHERE status = 1 ORDER BY code"
    )

    # 按物料汇总 + 安全库存预警：低于安全库存的物料标红
    summary = db.query_all(
        "SELECT m.code, m.name, m.unit, m.safety_stock, "
        "IFNULL(SUM(inv.qty),0) AS total_qty, "
        "CASE WHEN IFNULL(SUM(inv.qty),0) < m.safety_stock THEN 1 ELSE 0 END AS is_warning "
        "FROM material m "
        "LEFT JOIN inventory inv ON inv.material_id = m.id "
        "WHERE m.status = 1 "
        "GROUP BY m.id, m.code, m.name, m.unit, m.safety_stock "
        "ORDER BY is_warning DESC, m.code"
    )

    warnings = [s for s in summary if s["is_warning"] == 1]

    return render_template(
        "inventory_list.html",
        rows=rows, summary=summary, warnings=warnings, kw=keyword,
        locations=locations, location_id=location_id,
    )


@bp.route("/trace")
@login_required
def trace():
    """
    批次追溯：输入批次号，返回该批次的正向（去向）与反向（来源）链路。
    这是答辩演示的重点功能，体现"批次贯穿全流程"。
    """
    batch_no = (request.args.get("batch_no") or "").strip()
    from_rows, to_rows, batch_info = [], [], None

    if batch_no:
        batch_info = db.query_one(
            "SELECT b.id, b.batch_no, m.name, b.supplier, b.in_date, b.qc_status, b.qc_time "
            "FROM batch b JOIN material m ON m.id = b.material_id "
            "WHERE b.batch_no = %s",
            (batch_no,),
        )
        if batch_info:
            # 来源：入库明细 → 入库单
            from_rows = db.query_all(
                "SELECT o.order_no, o.type, o.supplier, o.approve_time, i.qty "
                "FROM inbound_item i "
                "JOIN inbound_order o ON o.id = i.order_id AND o.status = 'approved' "
                "WHERE i.batch_no = %s",
                (batch_no,),
            )
            # 去向：出库明细 → 出库单
            to_rows = db.query_all(
                "SELECT o.order_no, o.type, o.receiver, o.approve_time, i.qty "
                "FROM outbound_item i "
                "JOIN outbound_order o ON o.id = i.order_id AND o.status = 'approved' "
                "WHERE i.batch_id = %s",
                (batch_info["id"],),
            )

    return render_template(
        "trace.html", batch_no=batch_no, batch_info=batch_info,
        from_rows=from_rows, to_rows=to_rows,
    )
