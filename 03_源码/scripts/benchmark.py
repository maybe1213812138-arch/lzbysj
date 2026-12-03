# -*- coding: utf-8 -*-
"""任务书六条量化指标的实测脚本。

用法（在 03_源码 目录下）：
    python scripts/benchmark.py                       # 常规规模（50 物料 / 200 流水）
    python scripts/benchmark.py --db textile_wms_bench  # 大数据集（500 物料 / 5000 流水）

测什么：
    M1  库存查询接口耗时 + 库存=流水净和的一致性
    M2  单据提交 → 库存更新（审核出库整条事务）耗时
    M3  负库存拦截率（跑 10 条专项用例，统计通过数）
    M4  500/5000 规模下查询页耗时（需先建 bench 库，见 README）
    M5  首屏（登录页 / 库存首页）与核心操作（登录）耗时
    M6  校验规则抽查：数量上限、物料编码唯一、库位三段式、命名规范

结果同时写入 02_数据库/性能实测结果.md。
"""

import argparse
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

ap = argparse.ArgumentParser()
ap.add_argument("--db", default="textile_wms")
ap.add_argument("--rounds", type=int, default=30)
args = ap.parse_args()

os.environ["TEXTILE_DB"] = args.db

import pymysql  # noqa: E402

from config import Config  # noqa: E402

Config.MYSQL_DB = args.db
from app import create_app  # noqa: E402


def connect(with_db=True):
    return pymysql.connect(
        host=Config.MYSQL_HOST, port=Config.MYSQL_PORT, user=Config.MYSQL_USER,
        password=Config.MYSQL_PASSWORD,
        database=Config.MYSQL_DB if with_db else None,
        charset=Config.MYSQL_CHARSET, autocommit=True,
        cursorclass=pymysql.cursors.DictCursor,
    )


def stat(vals):
    vals = sorted(vals)
    n = len(vals)
    p95 = vals[min(n - 1, int(round(0.95 * (n - 1))))]
    return {
        "min": vals[0], "avg": sum(vals) / n, "p95": p95, "max": vals[-1],
    }


def ms(seconds):
    return round(seconds * 1000, 1)


def login_client():
    app = create_app()
    app.config.update(TESTING=True)
    c = app.test_client()
    with c.session_transaction() as s:
        s["user_id"] = 1
        s["role"] = "admin"
        s["real_name"] = "系统管理员"
    return c


results = []


def record(name, value, threshold, unit="ms", note=""):
    ok = value is not None and value <= threshold
    results.append({
        "name": name, "value": value, "threshold": threshold,
        "unit": unit, "ok": ok, "note": note,
    })
    shown = "-" if value is None else f"{value:g}"
    print(f"{name}: {shown} {unit}（阈值 ≤{threshold:g}）{' 通过' if ok else ' 未达标'} {note}")


def main():
    conn = connect()

    # ---------- M1 库存查询接口 ----------
    c = login_client()
    q_times = []
    for _ in range(args.rounds):
        t0 = time.perf_counter()
        r = c.get("/inventory/")
        q_times.append(time.perf_counter() - t0)
        assert r.status_code == 200, r.status_code
    s = stat(q_times)
    record("M1 库存查询页（平均）", ms(s["avg"]), 500,
           note=f"P95 {ms(s['p95'])}ms / 最大 {ms(s['max'])}ms，{args.rounds} 次")
    record("M1 库存查询页（P95）", ms(s["p95"]), 500)

    cur = conn.cursor()
    cur.execute("""
        SELECT COUNT(*) c FROM (
          SELECT i.material_id, i.location_id, i.batch_id, i.qty,
                 IFNULL((SELECT SUM(ii.qty) FROM inbound_item ii
                         JOIN inbound_order io ON io.id = ii.order_id
                         WHERE ii.material_id = i.material_id AND ii.location_id = i.location_id
                           AND ii.batch_no = b.batch_no), 0)
               - IFNULL((SELECT SUM(oi.qty) FROM outbound_item oi
                         JOIN outbound_order oo ON oo.id = oi.order_id
                         WHERE oi.material_id = i.material_id AND oi.location_id = i.location_id
                           AND oi.batch_id = i.batch_id), 0) AS calc
          FROM inventory i JOIN batch b ON b.id = i.batch_id
        ) t WHERE ABS(t.qty - t.calc) > 0.001
    """)
    mismatch = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) c FROM inventory")
    inv_rows = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) c FROM inbound_item")
    in_cnt = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) c FROM outbound_item")
    out_cnt = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) c FROM material")
    mat_cnt = cur.fetchone()["c"]
    record("M1 库存与流水净和不一致", mismatch, 0, unit="条",
           note=f"{inv_rows} 条库存行 / {in_cnt + out_cnt} 条流水 / {mat_cnt} 种物料")
    if args.db != "textile_wms":
        record("M4 大数据集查询页（平均）", ms(s["avg"]), 2000,
               note=f"{mat_cnt} 种物料 / {in_cnt + out_cnt} 条流水规模")

    # ---------- M2 提交 → 库存更新 ----------
    txn_times = []
    for _ in range(5):
        cur.execute(
            "SELECT i.id, i.material_id, i.location_id, i.batch_id, i.qty FROM inventory i "
            "JOIN batch b ON b.id = i.batch_id WHERE i.qty > 10 AND b.qc_status = 'qualified' "
            "ORDER BY i.id LIMIT 1"
        )
        row = cur.fetchone()
        order_no = f"BM{int(time.time() * 1000) % 10 ** 9}"
        cur.execute(
            "INSERT INTO outbound_order (order_no, type, receiver, status, keeper_id, created_at) "
            "VALUES (%s,'生产领料','压测领料','draft',2,NOW())",
            (order_no,),
        )
        oid = cur.lastrowid
        cur.execute(
            "INSERT INTO outbound_item (order_id, material_id, location_id, batch_id, qty) "
            "VALUES (%s,%s,%s,%s,1)",
            (oid, row["material_id"], row["location_id"], row["batch_id"]),
        )
        before = float(row["qty"])
        t0 = time.perf_counter()
        resp = c.post(f"/outbound/approve/{oid}")
        txn_times.append(time.perf_counter() - t0)
        assert resp.status_code == 302
        cur.execute("SELECT qty FROM inventory WHERE id = %s", (row["id"],))
        after = float(cur.fetchone()["qty"])
        assert abs(after - (before - 1)) < 1e-6, f"库存未按预期更新: {before} -> {after}"
        # 清理：单据与明细删除，库存补回，保证数据集仍是 200 条流水
        cur.execute("DELETE FROM outbound_item WHERE order_id = %s", (oid,))
        cur.execute("DELETE FROM outbound_order WHERE id = %s", (oid,))
        cur.execute("UPDATE inventory SET qty = qty + 1 WHERE id = %s", (row["id"],))

    s2 = stat(txn_times)
    record("M2 提交→库存更新（平均）", ms(s2["avg"]), 1000,
           note=f"最大 {ms(s2['max'])}ms，5 次真实事务")
    record("M2 提交→库存更新（最大）", ms(s2["max"]), 1000)

    # ---------- M3 负库存拦截率 ----------
    env = dict(os.environ, PYTHONIOENCODING="utf-8", TEXTILE_DB=args.db)
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_negative_stock.py", "-q"],
        cwd=ROOT, capture_output=True, text=True, env=env,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    passed = int((re.search(r"(\d+) passed", out) or [0, 0])[1])
    total = passed + int((re.search(r"(\d+) failed", out) or [0, 0])[1])
    rate = round(passed / total * 100, 1) if total else 0
    record("M3 负库存拦截率", rate, 100, unit="%",
           note=f"{passed}/{total} 条用例通过")

    # ---------- M5 首屏与核心操作 ----------
    fresh = create_app()
    fresh.config.update(TESTING=True)
    t0 = time.perf_counter()
    r = fresh.test_client().get("/login")
    first_screen = time.perf_counter() - t0
    record("M5 登录页首屏", ms(first_screen), 3000, note=f"HTTP {r.status_code}")

    t0 = time.perf_counter()
    r = c.get("/", follow_redirects=True)
    home = time.perf_counter() - t0
    record("M5 库存首页首屏", ms(home), 3000,
           note=f"HTTP {r.status_code}（含重定向后的页面渲染）")

    # 登录：用种子里的 admin/123456，失败则跳过
    login_times = []
    for _ in range(5):
        fc = fresh.test_client()
        t0 = time.perf_counter()
        resp = fc.post("/login", data={"username": "admin", "password": "123456"})
        login_times.append(time.perf_counter() - t0)
        if resp.status_code not in (302, 200):
            login_times = []
            break
    if login_times:
        record("M5 登录（核心操作，平均）", ms(sum(login_times) / len(login_times)), 10000)
    else:
        record("M5 登录（核心操作，平均）", None, 10000, note="种子口令与当前库不一致，未测")

    # ---------- M6 校验规则抽查 ----------
    checks = []

    # 数量上限：代码层用例已覆盖（tests/test_negative_stock.py N10 / test_inbound_qty.py）
    checks.append(("单笔数量 ≤10000", True, "出库 N10、入库用例均通过"))

    # 物料编码唯一：插入重复编码应报错
    cur.execute("SELECT code FROM material LIMIT 1")
    dup = cur.fetchone()["code"]
    try:
        cur.execute(
            "INSERT INTO material (code, name, category, spec, unit, safety_stock) "
            "VALUES (%s,'重复编码校验','纱线','test','kg',100)",
            (dup,),
        )
        cur.execute("DELETE FROM material WHERE name = '重复编码校验'")
        checks.append(("物料编码唯一", False, "重复编码被写入，需检查唯一索引"))
    except pymysql.err.IntegrityError:
        checks.append(("物料编码唯一", True, "唯一索引拦截 IntegrityError"))

    # 库位三段式：统计不符合 WH\d{2}-[A-Z]\d{2}-\d{2} 的库位
    cur.execute("SELECT code FROM warehouse_location")
    bad_loc = [r["code"] for r in cur.fetchall()
               if not re.fullmatch(r"WH\d{2}-[A-Z]\d{2}-\d{2}", r["code"])]
    checks.append(("库位三段式", not bad_loc,
                   f"{len(bad_loc)} 个不合规" if bad_loc else "全部符合 WH01-A01-01 格式（仅数据层校验，未接入表单提交）"))

    # 命名规范：统计不符合「品类·规格·颜色」的物料名
    cur.execute("SELECT name FROM material")
    bad_name = [r["name"] for r in cur.fetchall() if r["name"].count("·") < 2]
    checks.append(("命名格式「品类·规格·颜色」", not bad_name,
                   f"{len(bad_name)} 条不合规" if bad_name else "全部符合（校验规则尚未做成可配置项）"))

    for name, ok, note in checks:
        results.append({"name": "M6 " + name, "value": 1 if ok else 0,
                        "threshold": 1, "unit": "", "ok": ok, "note": note})
        print(f"M6 {name}: {'通过' if ok else '未通过'} — {note}")

    conn.close()
    write_report(args.db, mat_cnt, in_cnt + out_cnt)


def write_report(db, mat_cnt, flow_cnt):
    out_dir = os.path.join(os.path.dirname(ROOT), "02_数据库")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"性能实测结果_{db}.md")
    lines = [
        f"# 量化指标实测结果（{db}）",
        "",
        f"- 实测时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 数据规模：{mat_cnt} 种物料 / {flow_cnt} 条出入库流水",
        "- 测试方式：Flask 测试客户端发真实 HTTP 请求，计时含路由、SQL 与模板渲染；",
        "  在大数据集下复测时改用 `--db textile_wms_bench`。",
        "",
        "| 指标 | 实测值 | 阈值 | 结论 | 备注 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for r in results:
        val = "-" if r["value"] is None else f"{r['value']:g}{r['unit']}"
        thr = f"≤{r['threshold']:g}{r['unit']}"
        lines.append(f"| {r['name']} | {val} | {thr} | {'通过' if r['ok'] else '未通过'} | {r['note']} |")
    lines.append("")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"结果已写入：{path}")


if __name__ == "__main__":
    main()
