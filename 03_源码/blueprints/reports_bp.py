"""
统计报表模块：收发存汇总、库位分布、库存周转率。

对应任务书第 8—11 周"报表展示"，也是论文第 5 章数据来源。
口径说明：
- 入库量/出库量只统计状态为 approved 的单据，按审核时间落在查询区间内；
- 期末结存取 inventory 实时合计，不按区间截断（库存是状态量，不是流水量）；
- 期初结存 = 期末结存 - 区间入库量 + 区间出库量；
- 周转率 = 区间出库量 / 平均库存，平均库存 = (期初 + 期末) / 2。
"""

import csv
import io
from datetime import date, timedelta

from flask import Blueprint, Response, render_template, request

import db
from auth import login_required

bp = Blueprint("reports", __name__, url_prefix="/reports")

DEFAULT_DAYS = 180


def _range():
    """解析查询区间，默认最近 180 天。"""
    end = (request.args.get("end") or "").strip() or date.today().isoformat()
    start = (request.args.get("start") or "").strip() or (
        date.today() - timedelta(days=DEFAULT_DAYS)
    ).isoformat()
    return start, end


def _stock_rows(start, end):
    """收发存汇总：每个物料一行，附期初、入库、出库、期末。"""
    sql = (
        "SELECT m.code, m.name, m.unit, m.safety_stock, "
        "IFNULL(inb.q, 0) AS in_qty, "
        "IFNULL(outb.q, 0) AS out_qty, "
        "IFNULL(cur.q, 0) AS end_qty "
        "FROM material m "
        "LEFT JOIN (SELECT i.material_id, SUM(i.qty) q FROM inbound_item i "
        "           JOIN inbound_order o ON o.id = i.order_id "
        "           WHERE o.status = 'approved' AND o.approve_time >= %s "
        "             AND o.approve_time < DATE_ADD(%s, INTERVAL 1 DAY) "
        "           GROUP BY i.material_id) inb ON inb.material_id = m.id "
        "LEFT JOIN (SELECT i.material_id, SUM(i.qty) q FROM outbound_item i "
        "           JOIN outbound_order o ON o.id = i.order_id "
        "           WHERE o.status = 'approved' AND o.approve_time >= %s "
        "             AND o.approve_time < DATE_ADD(%s, INTERVAL 1 DAY) "
        "           GROUP BY i.material_id) outb ON outb.material_id = m.id "
        "LEFT JOIN (SELECT material_id, SUM(qty) q FROM inventory "
        "           GROUP BY material_id) cur ON cur.material_id = m.id "
        "WHERE m.status = 1 "
        "ORDER BY m.code"
    )
    rows = db.query_all(sql, (start, end, start, end))

    for r in rows:
        end_qty = float(r["end_qty"] or 0)
        in_qty = float(r["in_qty"] or 0)
        out_qty = float(r["out_qty"] or 0)
        begin_qty = end_qty - in_qty + out_qty
        if abs(begin_qty) < 1e-9:      # 避免出现 "-0.00"
            begin_qty = 0.0
        avg_qty = (begin_qty + end_qty) / 2
        r["begin_qty"] = round(begin_qty, 3)
        r["avg_qty"] = round(avg_qty, 3)
        r["turnover"] = round(out_qty / avg_qty, 2) if avg_qty > 0 else None
        r["is_warning"] = 1 if end_qty < float(r["safety_stock"] or 0) else 0
    return rows


def _location_rows():
    """库位分布：每个库位的结存量、物料种类数与容量占用率。"""
    sql = (
        "SELECT l.code, l.name, l.area, l.capacity, "
        "IFNULL(SUM(inv.qty), 0) AS qty, "
        "COUNT(DISTINCT inv.material_id) AS kinds "
        "FROM warehouse_location l "
        "LEFT JOIN inventory inv ON inv.location_id = l.id AND inv.qty > 0 "
        "GROUP BY l.id, l.code, l.name, l.area, l.capacity "
        "ORDER BY l.code"
    )
    rows = db.query_all(sql)
    for r in rows:
        cap = float(r["capacity"] or 0)
        r["usage"] = round(float(r["qty"] or 0) / cap * 100, 1) if cap else None
    return rows


def _trend_rows():
    """近7日出入库趋势：无流水的日期也保留为0，便于连续展示。"""
    rows = db.query_all(
        "WITH RECURSIVE dates AS ("
        "SELECT DATE_SUB(CURDATE(), INTERVAL 6 DAY) AS stat_date "
        "UNION ALL SELECT DATE_ADD(stat_date, INTERVAL 1 DAY) FROM dates "
        "WHERE stat_date < CURDATE()) "
        "SELECT d.stat_date, IFNULL(inb.q, 0) AS in_qty, IFNULL(outb.q, 0) AS out_qty "
        "FROM dates d "
        "LEFT JOIN (SELECT DATE(o.approve_time) AS day, SUM(i.qty) AS q "
        "FROM inbound_item i JOIN inbound_order o ON o.id = i.order_id "
        "WHERE o.status = 'approved' GROUP BY DATE(o.approve_time)) inb "
        "ON inb.day = d.stat_date "
        "LEFT JOIN (SELECT DATE(o.approve_time) AS day, SUM(i.qty) AS q "
        "FROM outbound_item i JOIN outbound_order o ON o.id = i.order_id "
        "WHERE o.status = 'approved' GROUP BY DATE(o.approve_time)) outb "
        "ON outb.day = d.stat_date ORDER BY d.stat_date"
    )
    for row in rows:
        row["in_qty"] = float(row["in_qty"] or 0)
        row["out_qty"] = float(row["out_qty"] or 0)
        row["date_label"] = row["stat_date"].strftime("%m-%d")
    max_qty = max([1.0] + [max(r["in_qty"], r["out_qty"]) for r in rows])
    for row in rows:
        row["in_pct"] = round(row["in_qty"] / max_qty * 100, 1)
        row["out_pct"] = round(row["out_qty"] / max_qty * 100, 1)
    return rows


def _totals(rows, loc_rows):
    """顶部概览：物料数、库存总量、区间出入库合计、预警数、平均周转率。"""
    total_in = sum(float(r["in_qty"] or 0) for r in rows)
    total_out = sum(float(r["out_qty"] or 0) for r in rows)
    turnover_vals = [r["turnover"] for r in rows if r["turnover"] is not None]
    return {
        "materials": len(rows),
        "stock_qty": round(sum(float(r["end_qty"] or 0) for r in rows), 2),
        "in_qty": round(total_in, 2),
        "out_qty": round(total_out, 2),
        "warnings": sum(1 for r in rows if r["is_warning"] == 1),
        "avg_turnover": round(sum(turnover_vals) / len(turnover_vals), 2)
        if turnover_vals else None,
        "locations": len(loc_rows),
    }


@bp.route("/")
@login_required
def index():
    start, end = _range()
    stock = _stock_rows(start, end)
    locs = _location_rows()
    turnover_rows = sorted(
        [r for r in stock if r["turnover"] is not None],
        key=lambda x: x["turnover"], reverse=True,
    )
    return render_template(
        "reports.html", stock=stock, locs=locs, turnover_rows=turnover_rows,
        totals=_totals(stock, locs), start=start, end=end,
        trend=_trend_rows(),
    )


@bp.route("/export.csv")
@login_required
def export_csv():
    """收发存汇总导出为 CSV，Excel 可直接打开（带 BOM）。"""
    start, end = _range()
    stock = _stock_rows(start, end)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["物料编码", "物料名称", "单位", "期初结存", "区间入库",
                     "区间出库", "期末结存", "安全库存", "周转率", "是否预警"])
    for r in stock:
        writer.writerow([
            r["code"], r["name"], r["unit"], r["begin_qty"], r["in_qty"],
            r["out_qty"], r["end_qty"], r["safety_stock"],
            "" if r["turnover"] is None else r["turnover"],
            "是" if r["is_warning"] else "否",
        ])
    filename = f"收发存汇总_{start}_{end}.csv"
    return Response(
        "\ufeff" + buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
