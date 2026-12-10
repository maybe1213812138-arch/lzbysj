"""
出库管理模块 —— 与入库相对的第二条业务闭环。
对应论文第 5 章"出库单据流转与库存扣减实现"。

与入库的三个关键差别：
1. 出库要先校验库存够不够，同一「物料+库位+批次」行在审核时加行锁(FOR UPDATE)，
   防止两个仓管员同时出库把库存扣成负数（并发超卖）；
2. 批次质检未合格(pending/unqualified)一律不许出库，这是纺织行业的质量红线；
3. 库存扣到 0 时保留库存行而不物理删除，保证批次追溯链路不断。

单据状态机同入库：draft(草稿) → approved(已审核，此时才真正扣库存) / cancelled(作废)
"""

from datetime import datetime

from flask import Blueprint, render_template, request, redirect, url_for, session, flash

import db
from auth import login_required, role_required

bp = Blueprint("outbound", __name__, url_prefix="/outbound")

# 任务书第 5 条校验规则：单笔数量上限 10000（与入库共用同一口径）
MAX_ITEM_QTY = 10000.0


class OutboundCheckError(Exception):
    """出库前的业务校验失败（批次未质检合格 / 库存不足）。

    单独定义异常类型，便于在审核事务里区分"业务校验不通过"和"数据库报错"，
    两者都要回滚，但提示语不同。
    """


def _gen_order_no(prefix: str) -> str:
    """生成单据号：前缀 + 年月日时分秒。"""
    return prefix + datetime.now().strftime("%Y%m%d%H%M%S")


@bp.route("/")
@login_required
def list_outbound():
    """出库单列表：按状态过滤，倒序展示，明细展开。"""
    status = (request.args.get("status") or "").strip()
    sql = (
        "SELECT o.id, o.order_no, o.type, o.receiver, o.status, o.created_at, "
        "u.real_name AS keeper_name, COUNT(i.id) AS item_count "
        "FROM outbound_order o "
        "LEFT JOIN sys_user u ON u.id = o.keeper_id "
        "LEFT JOIN outbound_item i ON i.order_id = o.id "
    )
    args = []
    if status:
        sql += "WHERE o.status = %s "
        args.append(status)
    sql += "GROUP BY o.id ORDER BY o.id DESC"

    rows = db.query_all(sql, tuple(args))

    # 明细：带出物料名、库位编码、批次号，供页面展开显示
    items = db.query_all(
        "SELECT i.order_id, m.code, m.name, m.unit, l.code AS loc_code, "
        "b.batch_no, i.qty "
        "FROM outbound_item i "
        "JOIN material m ON m.id = i.material_id "
        "JOIN warehouse_location l ON l.id = i.location_id "
        "LEFT JOIN batch b ON b.id = i.batch_id "
        "ORDER BY i.id"
    )
    item_map = {}
    for it in items:
        item_map.setdefault(it["order_id"], []).append(it)

    return render_template(
        "outbound_list.html", rows=rows, item_map=item_map, status=status
    )


@bp.route("/create", methods=["GET", "POST"])
@login_required
@role_required("admin", "keeper")
def create_outbound():
    """新建出库单（草稿态，不动库存）。

    GET  : 列出可用库存行（现存量 > 0），让仓管员直接从库存里挑，
           避免手工填物料+库位+批次对不上。
    POST : 只写单据，不校验库存余量——余量在审核那一刻再校验，
           因为草稿可能放几天，期间库存会变。
    """
    if request.method == "GET":
        stocks = db.query_all(
            "SELECT v.id, v.qty, m.code, m.name, m.unit, "
            "l.code AS loc_code, b.batch_no, b.qc_status "
            "FROM inventory v "
            "JOIN material m ON m.id = v.material_id "
            "JOIN warehouse_location l ON l.id = v.location_id "
            "LEFT JOIN batch b ON b.id = v.batch_id "
            "WHERE v.qty > 0 ORDER BY m.code, l.code"
        )
        return render_template("outbound_create.html", stocks=stocks)

    order_no = _gen_order_no("CK")
    order_type = request.form.get("type") or "issue"
    receiver = (request.form.get("receiver") or "").strip()

    inventory_id = request.form.get("inventory_id")
    qty = request.form.get("qty")

    if not (inventory_id and qty):
        flash("库存条目与出库数量均为必填", "warning")
        return redirect(url_for("outbound.create_outbound"))

    try:
        qty_val = float(qty)
        if qty_val <= 0:
            raise ValueError
    except ValueError:
        flash("出库数量必须是大于 0 的数字", "warning")
        return redirect(url_for("outbound.create_outbound"))
    if qty_val > MAX_ITEM_QTY:
        flash(f"单笔出库数量不得超过 {MAX_ITEM_QTY:g}", "warning")
        return redirect(url_for("outbound.create_outbound"))

    # 把库存行反解成 物料+库位+批次 三元组，明细表按三元组存
    try:
        inv_id = int(inventory_id)
    except (TypeError, ValueError):
        flash("库存条目参数无效", "warning")
        return redirect(url_for("outbound.create_outbound"))

    stock = db.query_one(
        "SELECT id, material_id, location_id, batch_id FROM inventory WHERE id = %s",
        (inv_id,),
    )
    if not stock:
        flash("所选库存条目不存在（可能已被删除）", "warning")
        return redirect(url_for("outbound.create_outbound"))

    try:
        order_id = db.execute(
            "INSERT INTO outbound_order (order_no, type, receiver, status, keeper_id) "
            "VALUES (%s,%s,%s,'draft',%s)",
            (order_no, order_type, receiver, session["user_id"]),
        )
        db.execute(
            "INSERT INTO outbound_item (order_id, material_id, location_id, batch_id, qty) "
            "VALUES (%s,%s,%s,%s,%s)",
            (
                order_id,
                stock["material_id"],
                stock["location_id"],
                stock["batch_id"],
                qty_val,
            ),
        )
        db.commit()
    except Exception as e:
        db.rollback()
        flash(f"创建失败：{e}", "danger")
        return redirect(url_for("outbound.create_outbound"))

    flash(f"出库单 {order_no} 已创建（草稿）", "success")
    return redirect(url_for("outbound.list_outbound"))


@bp.route("/approve/<int:order_id>", methods=["POST"])
@login_required
@role_required("admin", "keeper")
def approve_outbound(order_id: int):
    """
    审核出库单 —— 核心事务。

    一个事务内完成：
      1. 校验单据为 draft 且明细非空
      2. 逐条明细：批次必须已质检合格
      3. 对「物料+库位+批次」库存行加 FOR UPDATE 行锁，校验余量
      4. 扣减库存（qty - 出库量）
      5. 单据置 approved、写审核人/时间，写操作日志
    任一步失败整体回滚：不会出现"扣了一半"或负数库存。
    """
    order = db.query_one(
        "SELECT id, order_no, status FROM outbound_order WHERE id = %s", (order_id,)
    )
    if not order:
        flash("出库单不存在", "danger")
        return redirect(url_for("outbound.list_outbound"))

    if order["status"] != "draft":
        flash("只有草稿状态的单据可以审核", "warning")
        return redirect(url_for("outbound.list_outbound"))

    items = db.query_all(
        "SELECT material_id, location_id, batch_id, qty "
        "FROM outbound_item WHERE order_id = %s",
        (order_id,),
    )
    if not items:
        flash("单据没有明细，无法审核", "warning")
        return redirect(url_for("outbound.list_outbound"))

    try:
        for it in items:
            # 0) 数量本身先校验：负数会被 qty - (-x) 变成"反向加库存"，
            #    超过 1 万则违反任务书的单笔数量上限，两者都必须在扣减前拦下
            qty = float(it["qty"])
            if qty <= 0:
                raise OutboundCheckError(f"出库数量必须大于 0，当前为 {qty:g}")
            if qty > MAX_ITEM_QTY:
                raise OutboundCheckError(
                    f"单笔出库数量不得超过 {MAX_ITEM_QTY:g}，当前为 {qty:g}"
                )

            # 1) 批次质量校验：质检未完成或不合格，禁止出库
            if it["batch_id"]:
                b = db.query_one(
                    "SELECT qc_status FROM batch WHERE id = %s", (it["batch_id"],)
                )
                if (not b) or b["qc_status"] != "qualified":
                    raise OutboundCheckError(
                        "批次未质检合格，不允许出库（请先完成质检）"
                    )

            # 2) 加行锁后再读余量，避免并发超卖
            inv = db.query_one(
                "SELECT id, qty FROM inventory "
                "WHERE material_id = %s AND location_id = %s AND batch_id <=> %s "
                "FOR UPDATE",
                (it["material_id"], it["location_id"], it["batch_id"]),
            )
            if (not inv) or float(inv["qty"]) < float(it["qty"]):
                book = 0 if not inv else float(inv["qty"])
                raise OutboundCheckError(
                    f"库存不足：现存 {book:g}，本次需 {float(it['qty']):g}"
                )

            # 3) 扣减库存（不物理删除，扣到 0 也保留行）
            db.execute(
                "UPDATE inventory SET qty = qty - %s WHERE id = %s",
                (it["qty"], inv["id"]),
            )

        # 4) 单据状态流转
        db.execute(
            "UPDATE outbound_order SET status = 'approved', approver_id = %s, "
            "approve_time = NOW() WHERE id = %s",
            (session["user_id"], order_id),
        )

        # 5) 操作日志
        db.execute(
            "INSERT INTO operation_log (user_id, module, action, target, ip) "
            "VALUES (%s,'outbound','approve',%s,%s)",
            (session["user_id"], order["order_no"], request.remote_addr),
        )

        db.commit()
    except OutboundCheckError as e:
        db.rollback()
        flash(f"审核未通过，已回滚：{e}", "warning")
        return redirect(url_for("outbound.list_outbound"))
    except Exception as e:
        db.rollback()
        flash(f"审核失败，已回滚：{e}", "danger")
        return redirect(url_for("outbound.list_outbound"))

    flash(f"出库单 {order['order_no']} 审核通过，库存已扣减", "success")
    return redirect(url_for("outbound.list_outbound"))
