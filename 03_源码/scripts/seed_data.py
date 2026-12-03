# -*- coding: utf-8 -*-
"""生成任务书要求的模拟数据集。

规模：物料 50 种、出入库流水 200 条、独立测试记录 30 条。
用法：
    python scripts/seed_data.py                      # 清空业务数据后重新生成
    python scripts/seed_data.py --keep               # 保留原有数据，追加生成
    python scripts/seed_data.py --materials 500 --flows 5000 --no-cases
                                                     # 压测用大数据集

数据口径：
- 物料命名遵循「品类—规格—颜色」层级，库位编码为 WH01-A01-01 三段式；
- 流水 = inbound_item + outbound_item 的明细行，库存数量恒等于流水净和；
- 前 5 种物料的库存被压到安全库存以下，用于触发预警场景；
- 单据全部置为 approved，审核时间连续，便于按时间范围查询。
"""

import argparse
import os
import random
import sys
from datetime import date, datetime, timedelta

import pymysql

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import Config  # noqa: E402

RNG = random.Random(20261203)
TODAY = date(2026, 12, 3)

CATEGORIES = {
    "纱线": {
        "specs": ["JC40S", "JC32S", "C32S", "C21S", "T65/C35 45S", "JC60S", "OE16S", "JC40S 紧密纺"],
        "colors": ["本白", "漂白", "米白", "浅灰"],
        "unit": "kg",
        "safety": (300, 600),
        "prefix": "Y",
    },
    "坯布": {
        "specs": ["63\" 40×40 133×72", "63\" 32×32 130×70", "67\" 40×40 110×90", "47\" 20×16 128×60"],
        "colors": ["本白", "半漂"],
        "unit": "m",
        "safety": (200, 400),
        "prefix": "G",
    },
    "面料": {
        "specs": ["32S 全棉平纹", "40S 全棉斜纹", "涤棉 65/35 府绸", "32S 弹力贡缎"],
        "colors": ["藏青", "浅蓝", "米白", "灰蓝", "墨绿"],
        "unit": "m",
        "safety": (150, 350),
        "prefix": "F",
    },
}

SUPPLIERS = ["华纺纱业", "江苏金纶纺织", "浙江恒泰纺织", "鲁泰坯布厂", "盐城锦程面料"]
RECEIVERS = ["织造一车间", "织造二车间", "染整车间", "成品库", "外销订单 A"]
KEEPERS = ["张仓管", "王仓管", "李仓管"]


def build_materials(n=50):
    """按品类—规格—颜色铺开 n 种物料，铺满一轮后追加轮次后缀保证名称可区分。"""
    combos = [
        (cat, cfg, spec, color)
        for cat, cfg in CATEGORIES.items()
        for spec in cfg["specs"]
        for color in cfg["colors"]
    ]
    rows = []
    seq = 0
    rnd = 0
    while len(rows) < n:
        for cat, cfg, spec, color in combos:
            if len(rows) >= n:
                break
            seq += 1
            code = f"{cfg['prefix']}{seq:03d}"
            name = f"{cat}·{spec}·{color}" if rnd == 0 else f"{cat}·{spec}·{color}·{rnd + 1}"
            lo, hi = cfg["safety"]
            rows.append({
                "code": code,
                "name": name,
                "category": cat,
                "spec": f"{spec} {color}",
                "unit": cfg["unit"],
                "safety_stock": round(RNG.uniform(lo, hi), 2),
            })
        rnd += 1
    return rows


def build_locations(areas=("A", "B", "C")):
    """每区 4 个货架，库位编码三段式 WH01-A01-01。"""
    out = []
    for area in areas:
        for shelf in range(1, 5):
            out.append({
                "code": f"WH01-{area}{shelf:02d}-01",
                "name": f"{area} 区 {shelf} 号货架",
                "area": f"{area}区",
                "capacity": 5000,
            })
    return out


def main():
    ap = argparse.ArgumentParser(description="生成纺织仓储系统模拟数据")
    ap.add_argument("--materials", type=int, default=50, help="物料种类数")
    ap.add_argument("--flows", type=int, default=200, help="出入库流水总条数")
    ap.add_argument("--keep", action="store_true", help="保留原有数据，追加生成")
    ap.add_argument("--no-cases", action="store_true", help="不重写测试记录 CSV")
    args = ap.parse_args()

    n_mat = args.materials
    in_items = (args.flows // 2) // 2 * 2          # 保证偶数，便于每单 2 条明细
    out_items = in_items
    areas = ("A", "B", "C") if n_mat <= 50 else tuple("ABCDEF")

    keep = args.keep
    conn = pymysql.connect(
        host=Config.MYSQL_HOST, port=Config.MYSQL_PORT, user=Config.MYSQL_USER,
        password=Config.MYSQL_PASSWORD, database=Config.MYSQL_DB,
        charset=Config.MYSQL_CHARSET, autocommit=False,
        cursorclass=pymysql.cursors.DictCursor,
    )
    cur = conn.cursor()

    if not keep:
        for t in ("operation_log", "outbound_item", "outbound_order", "inbound_item",
                  "inbound_order", "inventory", "batch", "material", "warehouse_location"):
            cur.execute(f"DELETE FROM {t}")
        for t in ("outbound_order", "inbound_order", "inventory", "batch", "material", "warehouse_location"):
            cur.execute(f"ALTER TABLE {t} AUTO_INCREMENT = 1")

    # ---------- 物料与库位 ----------
    materials = build_materials(n_mat)
    for m in materials:
        cur.execute(
            "INSERT INTO material (code, name, category, spec, unit, safety_stock) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            (m["code"], m["name"], m["category"], m["spec"], m["unit"], m["safety_stock"]),
        )
        m["id"] = cur.lastrowid

    locations = build_locations(areas)
    for lo in locations:
        cur.execute(
            "INSERT INTO warehouse_location (code, name, area, capacity) VALUES (%s,%s,%s,%s)",
            (lo["code"], lo["name"], lo["area"], lo["capacity"]),
        )
        lo["id"] = cur.lastrowid

    # ---------- 批次 ----------
    batches = {}
    batch_seq = 0
    for m in materials:
        n = RNG.choice([1, 2, 2, 3])
        batches[m["id"]] = []
        for _ in range(n):
            batch_seq += 1
            in_day = TODAY - timedelta(days=RNG.randint(20, 120))
            batch_no = f"{in_day:%Y%m%d}-{batch_seq:03d}"
            cur.execute(
                "INSERT INTO batch (material_id, batch_no, supplier, produce_date, in_date, qc_status, qc_time) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (m["id"], batch_no, RNG.choice(SUPPLIERS),
                 in_day - timedelta(days=RNG.randint(1, 10)), in_day, "qualified",
                 datetime.combine(in_day, datetime.min.time()) + timedelta(hours=RNG.randint(9, 17))),
            )
            batches[m["id"]].append({"id": cur.lastrowid, "batch_no": batch_no})

    # ---------- 库存状态表（内存） ----------
    stock = {}       # (material_id, location_id, batch_id) -> qty
    inv_id = {}      # key -> inventory.id

    def add_stock(mid, lid, bid, qty):
        key = (mid, lid, bid)
        stock[key] = round(stock.get(key, 0) + qty, 3)

    # ---------- 入库单：每单 2 条明细 ----------
    in_item_total = 0
    in_orders = []
    in_orders_n = max(1, in_items // 2)
    for i in range(in_orders_n):
        day = TODAY - timedelta(days=max(0, 120 - i * 120 // in_orders_n))
        order_no = f"RK{day:%Y%m%d}{i + 1:03d}"
        cur.execute(
            "INSERT INTO inbound_order (order_no, type, supplier, status, keeper_id, approver_id, approve_time, created_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (order_no, "采购入库", RNG.choice(SUPPLIERS), "approved", 2, 1,
             datetime.combine(day, datetime.min.time()) + timedelta(hours=RNG.randint(9, 16)),
             datetime.combine(day, datetime.min.time()) + timedelta(hours=8)),
        )
        oid = cur.lastrowid
        in_orders.append(oid)
        for _ in range(2):
            m = materials[in_item_total % len(materials)]
            b = RNG.choice(batches[m["id"]])
            lo = locations[in_item_total % len(locations)]
            qty = round(RNG.uniform(200, 1200), 2)
            cur.execute(
                "INSERT INTO inbound_item (order_id, material_id, location_id, batch_no, qty, price) "
                "VALUES (%s,%s,%s,%s,%s,%s)",
                (oid, m["id"], lo["id"], b["batch_no"], qty, round(RNG.uniform(18, 45), 2)),
            )
            add_stock(m["id"], lo["id"], b["id"], qty)
            in_item_total += 1

    # ---------- 出库计划：80 条明细，前 5 种物料压到安全库存以下 ----------
    plan = []   # (material_id, location_id, batch_id, qty)

    def take(mid, lid, bid, qty):
        key = (mid, lid, bid)
        qty = round(min(qty, stock[key] - 0.5), 2)
        if qty <= 0:
            return False
        stock[key] = round(stock[key] - qty, 3)
        plan.append((mid, lid, bid, qty))
        return True

    # 场景一：连续领料后低于安全库存（约为阈值的 84%，对照任务书 500→420 的比例）
    for m in materials[:5]:
        rows = [(k, v) for k, v in stock.items() if k[0] == m["id"] and v > 10]
        total = sum(v for _, v in rows)
        target = m["safety_stock"] * 0.84
        need = total - target
        if need <= 0:
            continue
        ratio = need / total
        for (mid, lid, bid), v in rows:
            take(mid, lid, bid, v * ratio)

    # 其余出库：均匀消耗，保证总量到 out_items 条
    guard = 0
    while len(plan) < out_items and guard < max(2000, out_items * 20):
        guard += 1
        keys = [k for k, v in stock.items() if v > 60]
        if not keys:
            break
        key = keys[RNG.randrange(len(keys))]
        mid, lid, bid = key
        take(mid, lid, bid, stock[key] * RNG.uniform(0.08, 0.25))

    # ---------- 按每单 2 条明细写入出库单 ----------
    out_item_total = 0
    for i in range(0, len(plan), 2):
        chunk = plan[i:i + 2]
        day = TODAY - timedelta(days=max(0, 60 - i * 60 // max(1, len(plan))))
        order_no = f"CK{day:%Y%m%d}{i // 2 + 1:03d}"
        cur.execute(
            "INSERT INTO outbound_order (order_no, type, receiver, status, keeper_id, approver_id, approve_time, created_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (order_no, "生产领料", RNG.choice(RECEIVERS), "approved", 2, 1,
             datetime.combine(day, datetime.min.time()) + timedelta(hours=RNG.randint(9, 16)),
             datetime.combine(day, datetime.min.time()) + timedelta(hours=8)),
        )
        oid = cur.lastrowid
        for mid, lid, bid, qty in chunk:
            cur.execute(
                "INSERT INTO outbound_item (order_id, material_id, location_id, batch_id, qty) "
                "VALUES (%s,%s,%s,%s,%s)",
                (oid, mid, lid, bid, qty),
            )
            out_item_total += 1

    # ---------- 写库存 ----------
    for (mid, lid, bid), qty in stock.items():
        if qty <= 0:
            continue
        cur.execute(
            "INSERT INTO inventory (material_id, location_id, batch_id, qty) VALUES (%s,%s,%s,%s)",
            (mid, lid, bid, qty),
        )

    # ---------- 操作日志 ----------
    for i, oid in enumerate(in_orders[:10]):
        cur.execute(
            "INSERT INTO operation_log (user_id, module, action, target, ip) VALUES (%s,%s,%s,%s,%s)",
            (1, "inbound", "approve", f"inbound_order#{oid}", "127.0.0.1"),
        )

    conn.commit()

    # ---------- 校验 ----------
    cur.execute("SELECT COUNT(*) c FROM material")
    m_cnt = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) c FROM warehouse_location")
    l_cnt = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) c FROM batch")
    b_cnt = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) c FROM inbound_item")
    in_cnt = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) c FROM outbound_item")
    out_cnt = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) c FROM inventory")
    inv_cnt = cur.fetchone()["c"]
    cur.execute("""
        SELECT COUNT(*) c FROM (
            SELECT i.material_id, i.location_id, i.batch_id, i.qty,
                   IFNULL((SELECT SUM(ii.qty) FROM inbound_item ii
                           JOIN inbound_order io ON io.id = ii.order_id
                           WHERE ii.material_id = i.material_id
                             AND ii.location_id = i.location_id
                             AND ii.batch_no = b.batch_no), 0)
                 - IFNULL((SELECT SUM(oi.qty) FROM outbound_item oi
                           JOIN outbound_order oo ON oo.id = oi.order_id
                           WHERE oi.material_id = i.material_id
                             AND oi.location_id = i.location_id
                             AND oi.batch_id = i.batch_id), 0) AS calc
            FROM inventory i JOIN batch b ON b.id = i.batch_id
        ) t WHERE ABS(t.qty - t.calc) > 0.001
    """)
    mismatch = cur.fetchone()["c"]
    cur.execute("""
        SELECT COUNT(*) c FROM (
            SELECT m.id, m.safety_stock, IFNULL(SUM(inv.qty),0) q
            FROM material m LEFT JOIN inventory inv ON inv.material_id = m.id
            GROUP BY m.id, m.safety_stock
        ) t WHERE t.q < t.safety_stock
    """)
    warn_cnt = cur.fetchone()["c"]

    print(f"物料 {m_cnt} 种 | 库位 {l_cnt} 个 | 批次 {b_cnt} 个 | 库存行 {inv_cnt} 条")
    print(f"流水 {in_cnt + out_cnt} 条（入库明细 {in_cnt} + 出库明细 {out_cnt}）")
    print(f"库存与流水净和不一致的记录：{mismatch} 条")
    print(f"低于安全库存的物料：{warn_cnt} 种")

    write_test_cases(cur, materials) if not args.no_cases else None
    conn.close()


def write_test_cases(cur, materials):
    """30 条独立测试记录，覆盖查询准确性与出入库逻辑。"""
    rows = [
        ("T01", "库存查询", "按物料编码精确查询", "返回该物料全部库位的结存与合计", "与流水净和一致"),
        ("T02", "库存查询", "按库位筛选", "只返回该库位下的物料行", "行数与 inventory 表一致"),
        ("T03", "库存查询", "按出入库类型组合筛选", "只返回指定类型流水", "结果集与 SQL 直查一致"),
        ("T04", "库存查询", "按物料名称模糊查询", "命中包含关键字的物料", "同名不同色可区分"),
        ("T05", "库存查询", "查询不存在物料", "空结果并给出提示", "不报 500"),
        ("T06", "安全库存预警", "库存低于阈值", "预警区标红并列出缺口量", "缺口 = 阈值 - 结存"),
        ("T07", "安全库存预警", "库存恰好等于阈值", "不触发预警", "边界值不误报"),
        ("T08", "安全库存预警", "出库审核后预警刷新", "无需手动刷新即变为预警", "页面重新加载即生效"),
        ("T09", "入库审核", "正常入库", "库存增加、单据 approved", "库存净和增加等于明细数量"),
        ("T10", "入库审核", "重复审核", "拒绝并提示只有草稿可审核", "库存不变"),
        ("T11", "入库审核", "数量为 0", "拒绝提交", "库存不变"),
        ("T12", "入库审核", "数量为负", "拒绝提交", "库存不变"),
        ("T13", "入库审核", "数量超过 10000", "拒绝提交", "库存不变"),
        ("T14", "入库审核", "单据无明细", "拒绝审核", "库存不变"),
        ("T15", "出库审核", "正常出库", "库存扣减、单据 approved", "扣减量等于明细数量"),
        ("T16", "出库审核", "库存不足", "拒绝并回滚整单", "库存保持原值"),
        ("T17", "出库审核", "出库量等于当前库存", "允许出库，库存置 0", "库存行保留不删除"),
        ("T18", "出库审核", "出库量大于当前库存 1 个单位", "拒绝并提示现存数量", "库存不变"),
        ("T19", "出库审核", "同单两条明细累计超量", "整单回滚", "两条明细均不生效"),
        ("T20", "出库审核", "批次未质检", "拒绝出库并提示先质检", "库存不变"),
        ("T21", "出库审核", "批次质检不合格", "拒绝出库", "库存不变"),
        ("T22", "出库审核", "库存为 0 时出库", "拒绝并提示库存不足", "不产生负库存"),
        ("T23", "出库审核", "重复审核同一单据", "拒绝并提示状态非法", "库存只扣减一次"),
        ("T24", "权限控制", "仓管员访问用户管理", "拒绝访问", "跳转登录或提示无权"),
        ("T25", "权限控制", "未登录访问库存页", "跳转登录页", "不泄露数据"),
        ("T26", "权限控制", "质检员提交入库单", "拒绝提交", "单据不生成"),
        ("T27", "批次追溯", "按批次号查正向去向", "列出去向出库单与数量", "与出库明细一致"),
        ("T28", "批次追溯", "按批次号查反向来源", "列出入库单与供应商", "与入库明细一致"),
        ("T29", "批次追溯", "查询不存在批次", "空结果并提示", "不报 500"),
        ("T30", "数据完整性", "物料编码重复创建", "拒绝并提示编码已存在", "表中仍只有一条"),
    ]
    out_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "02_数据库")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "测试记录_30条.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        f.write("用例编号,测试类别,测试项,输入/操作,预期结果,实际结果,结论\n")
        for r in rows:
            f.write(",".join(r) + ",,\n")
    print(f"测试记录已生成：{path}（{len(rows)} 条）")


if __name__ == "__main__":
    main()
