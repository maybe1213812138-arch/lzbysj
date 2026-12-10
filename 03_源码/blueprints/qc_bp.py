"""质检管理模块：批次查询、合格/不合格判定与质检留痕。"""

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

import db
from auth import login_required, role_required

bp = Blueprint("qc", __name__, url_prefix="/qc")
ALLOWED_RESULTS = {"qualified": "合格", "unqualified": "不合格"}


@bp.route("/")
@login_required
def list_batches():
    """批次质检列表，支持按物料关键字和质检状态过滤。"""
    keyword = (request.args.get("kw") or "").strip()
    status = (request.args.get("status") or "").strip()
    sql = (
        "SELECT b.id, b.batch_no, b.qc_status, b.qc_time, b.in_date, b.remark, "
        "m.code AS material_code, m.name AS material_name, m.spec, m.unit, "
        "u.real_name AS qc_user_name, "
        "COALESCE((SELECT SUM(v.qty) FROM inventory v WHERE v.batch_id = b.id), 0) AS stock_qty "
        "FROM batch b JOIN material m ON m.id = b.material_id "
        "LEFT JOIN sys_user u ON u.id = b.qc_user_id WHERE 1=1"
    )
    args = []
    if keyword:
        sql += " AND (m.code LIKE %s OR m.name LIKE %s OR b.batch_no LIKE %s)"
        args += [f"%{keyword}%"] * 3
    if status:
        sql += " AND b.qc_status = %s"
        args.append(status)
    sql += " ORDER BY b.id DESC"
    rows = db.query_all(sql, tuple(args))
    return render_template("qc_list.html", rows=rows, kw=keyword, status=status)


@bp.route("/<int:batch_id>/inspect", methods=["POST"])
@login_required
@role_required("admin", "qc")
def inspect_batch(batch_id: int):
    """登记质检结论，同时记录质检人、质检时间和操作日志。"""
    result = (request.form.get("result") or "").strip()
    remark = (request.form.get("remark") or "").strip()
    if result not in ALLOWED_RESULTS:
        flash("质检结论必须为合格或不合格", "warning")
        return redirect(url_for("qc.list_batches"))
    if len(remark) > 255:
        flash("质检备注不能超过255个字符", "warning")
        return redirect(url_for("qc.list_batches"))

    batch = db.query_one("SELECT id, batch_no FROM batch WHERE id = %s", (batch_id,))
    if not batch:
        flash("批次不存在", "danger")
        return redirect(url_for("qc.list_batches"))

    try:
        db.execute(
            "UPDATE batch SET qc_status = %s, qc_user_id = %s, qc_time = NOW(), "
            "remark = %s WHERE id = %s",
            (result, session["user_id"], remark or None, batch_id),
        )
        db.execute(
            "INSERT INTO operation_log (user_id, module, action, target, detail, ip) "
            "VALUES (%s,'qc','inspect',%s,%s,%s)",
            (session["user_id"], batch["batch_no"], ALLOWED_RESULTS[result], request.remote_addr),
        )
        db.commit()
        flash(f"批次 {batch['batch_no']} 已判定为{ALLOWED_RESULTS[result]}", "success")
    except Exception:
        db.rollback()
        flash("质检结果保存失败，请稍后重试", "danger")
    return redirect(url_for("qc.list_batches"))
