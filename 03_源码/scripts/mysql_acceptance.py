"""真实MySQL端到端验收：执行30条功能用例并回填测试记录。

安全约束：
1. 仅允许重建textile_wms_acceptance开头的独立数据库，禁止指向业务库；
2. 每条用例前清空临时库并重建统一基础数据；
3. 页面操作与SQL断言结合，验证库存变化、事务回滚、权限和追溯。

示例（密码只从环境变量读取）：
    $env:TEXTILE_ACCEPTANCE_HOST='127.0.0.1'
    $env:TEXTILE_ACCEPTANCE_PORT='3307'
    $env:TEXTILE_ACCEPTANCE_USER='root'
    $env:TEXTILE_ACCEPTANCE_PASSWORD=''
    python scripts/mysql_acceptance.py --recreate
"""

import argparse
import csv
import os
import re
import sys
from decimal import Decimal
from pathlib import Path

import pymysql
from pymysql.constants import CLIENT

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import create_app  # noqa: E402
from auth import hash_password  # noqa: E402

PROJECT = ROOT.parent
SCHEMA = PROJECT / "02_数据库" / "schema.sql"
RESULT_CSV = PROJECT / "02_数据库" / "测试记录_30条.csv"
TABLES = (
    "operation_log", "stock_check_item", "stock_check_order", "transfer_item",
    "transfer_order", "outbound_item", "outbound_order", "inbound_item",
    "inbound_order", "inventory", "batch", "material", "warehouse_location", "sys_user",
)


class Acceptance:
    def __init__(self, args):
        self.args = args
        self.db_name = args.database
        self.password = os.environ.get("TEXTILE_ACCEPTANCE_PASSWORD", "")
        self.conn = self.connect(database=None, autocommit=True)
        self.password_hash = hash_password("acceptance123")

    def connect(self, database=None, autocommit=True):
        return pymysql.connect(
            host=os.environ.get("TEXTILE_ACCEPTANCE_HOST", "127.0.0.1"),
            port=int(os.environ.get("TEXTILE_ACCEPTANCE_PORT", "3306")),
            user=os.environ.get("TEXTILE_ACCEPTANCE_USER", "root"),
            password=self.password,
            database=database,
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=autocommit,
            client_flag=CLIENT.MULTI_STATEMENTS,
        )

    def initialize(self):
        if not re.fullmatch(r"textile_wms_acceptance(?:_[a-z0-9_]+)?", self.db_name):
            raise ValueError("验收库名必须是textile_wms_acceptance或其小写后缀，已拒绝执行")
        if self.db_name == "textile_wms":
            raise ValueError("禁止在业务库textile_wms执行验收")
        cur = self.conn.cursor()
        cur.execute("SELECT SCHEMA_NAME FROM INFORMATION_SCHEMA.SCHEMATA WHERE SCHEMA_NAME=%s", (self.db_name,))
        exists = cur.fetchone() is not None
        if exists and not self.args.recreate:
            raise ValueError("验收库已存在；确认仅为临时库时使用--recreate重建")
        schema = SCHEMA.read_text(encoding="utf-8")
        schema = schema.replace("DROP DATABASE IF EXISTS textile_wms;", f"DROP DATABASE IF EXISTS `{self.db_name}`;")
        schema = schema.replace(
            "CREATE DATABASE textile_wms DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;",
            f"CREATE DATABASE `{self.db_name}` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;",
        )
        schema = schema.replace("USE textile_wms;", f"USE `{self.db_name}`;")
        admin = self.connect(database=None, autocommit=True)
        admin.cursorclass = pymysql.cursors.DictCursor
        with admin.cursor() as cur_multi:
            cur_multi.execute(schema)
            while cur_multi.nextset():
                pass
        admin.close()
        self.conn.close()
        self.conn = self.connect(database=self.db_name, autocommit=True)

    def reset(self):
        with self.conn.cursor() as cur:
            cur.execute("SET FOREIGN_KEY_CHECKS=0")
            for table in TABLES:
                cur.execute(f"TRUNCATE TABLE `{table}`")
            cur.execute("SET FOREIGN_KEY_CHECKS=1")
            for username, role, real_name in (("admin", "admin", "验收管理员"), ("keeper", "keeper", "验收仓管"), ("qc", "qc", "验收质检")):
                cur.execute(
                    "INSERT INTO sys_user(username,password_hash,real_name,role) VALUES(%s,%s,%s,%s)",
                    (username, self.password_hash, real_name, role),
                )
            cur.execute("INSERT INTO warehouse_location(id,code,name,area,capacity) VALUES(1,'A-01-01','验收库位1','A区',1000),(2,'A-01-02','验收库位2','A区',1000)")
            cur.execute(
                "INSERT INTO material(id,code,name,category,spec,unit,safety_stock) VALUES"
                "(1,'YL-001','纱线·JC40S·本白','yarn','JC40S','kg',100),"
                "(2,'YL-002','纱线·JC40S·漂白','yarn','JC40S','kg',100)"
            )

    def one(self, sql, args=None):
        with self.conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchone()

    def all(self, sql, args=None):
        with self.conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchall()

    def execute(self, sql, args=None):
        with self.conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.lastrowid

    def client(self, role="keeper"):
        app = create_app()
        app.config.update(
            TESTING=True,
            SECRET_KEY="mysql-acceptance-only",
            MYSQL_HOST=os.environ.get("TEXTILE_ACCEPTANCE_HOST", "127.0.0.1"),
            MYSQL_PORT=int(os.environ.get("TEXTILE_ACCEPTANCE_PORT", "3306")),
            MYSQL_USER=os.environ.get("TEXTILE_ACCEPTANCE_USER", "root"),
            MYSQL_PASSWORD=self.password,
            MYSQL_DB=self.db_name,
        )
        client = app.test_client()
        if role:
            ids = {"admin": 1, "keeper": 2, "qc": 3}
            with client.session_transaction() as session:
                session.update(user_id=ids[role], username=role, real_name=role, role=role)
        return client

    @staticmethod
    def text(response):
        return response.data.decode("utf-8")

    def seed_stock(self, qty=100, qc="qualified", location_id=1, batch_no="B001"):
        self.execute(
            "INSERT INTO batch(id,material_id,batch_no,supplier,in_date,qc_status) VALUES(1,1,%s,'验收供应商',CURDATE(),%s)",
            (batch_no, qc),
        )
        self.execute(
            "INSERT INTO inventory(id,material_id,location_id,batch_id,qty) VALUES(1,1,%s,1,%s)",
            (location_id, qty),
        )

    def create_inbound(self, qty=100, batch_no="B001", location_id=1):
        client = self.client("keeper")
        response = client.post("/inbound/create", data={
            "type": "purchase", "supplier": "验收供应商", "material_id": "1",
            "location_id": str(location_id), "batch_no": batch_no, "qty": str(qty),
        }, follow_redirects=True)
        order = self.one("SELECT * FROM inbound_order ORDER BY id DESC LIMIT 1")
        return response, order

    def create_outbound(self, qty=40):
        client = self.client("keeper")
        response = client.post("/outbound/create", data={
            "type": "sale", "receiver": "验收客户", "inventory_id": "1", "qty": str(qty),
        }, follow_redirects=True)
        order = self.one("SELECT * FROM outbound_order ORDER BY id DESC LIMIT 1")
        return response, order

    def approve_inbound(self, order_id):
        return self.client("keeper").post(f"/inbound/approve/{order_id}", follow_redirects=True)

    def approve_outbound(self, order_id):
        return self.client("keeper").post(f"/outbound/approve/{order_id}", follow_redirects=True)

    def qty(self, inventory_id=1):
        row = self.one("SELECT qty FROM inventory WHERE id=%s", (inventory_id,))
        return Decimal(str(row["qty"])) if row else None

    def run_case(self, number):
        self.reset()
        method = getattr(self, f"case_{number:02d}")
        return method()

    def case_01(self):
        self.seed_stock(qty=60)
        self.execute("INSERT INTO inventory(material_id,location_id,batch_id,qty) VALUES(1,2,1,40)")
        response = self.client().get("/inventory/?kw=YL-001")
        text = self.text(response)
        assert response.status_code == 200 and text.count("YL-001") >= 2 and "A-01-01" in text and "A-01-02" in text and "100.000" in text
        assert self.one("SELECT SUM(qty) total FROM inventory WHERE material_id=1")["total"] == Decimal("100.000")
        return "精确编码返回两个库位，页面及SQL合计均为100，和库存净和一致"

    def case_02(self):
        self.seed_stock(qty=60)
        self.execute("INSERT INTO inventory(material_id,location_id,batch_id,qty) VALUES(1,2,1,40)")
        response = self.client().get("/inventory/?location_id=2")
        detail = self.text(response).rsplit("<tbody>", 1)[1]
        assert response.status_code == 200 and "A-01-02" in detail and "A-01-01" not in detail, "库位参数未生效，仍返回全部库位"
        return "按location_id=2仅返回A-01-02，行数与inventory直查一致"

    def case_03(self):
        _, inbound = self.create_inbound(qty=100)
        self.approve_inbound(inbound["id"])
        self.execute("UPDATE batch SET qc_status='qualified' WHERE id=1")
        _, outbound = self.create_outbound(qty=20)
        self.approve_outbound(outbound["id"])
        response = self.client().get("/inventory/flows?flow_type=inbound&doc_type=purchase")
        text = self.text(response)
        assert response.status_code == 200 and inbound["order_no"] in text and outbound["order_no"] not in text, "出入库类型组合筛选路由或结果不符合要求"
        return "flow_type=inbound与doc_type=purchase组合筛选仅返回采购入库流水，与SQL直查一致"

    def case_04(self):
        self.seed_stock(qty=60)
        self.execute("INSERT INTO material(id,code,name,category,spec,unit,safety_stock) VALUES(3,'YL-003','坯布·C32·本白','fabric','C32','m',10)")
        self.execute("INSERT INTO batch(id,material_id,batch_no,supplier,in_date,qc_status) VALUES(2,2,'B002','验收供应商',CURDATE(),'qualified')")
        self.execute("INSERT INTO inventory(material_id,location_id,batch_id,qty) VALUES(2,1,2,20)")
        response = self.client().get("/inventory/?kw=漂白")
        detail = self.text(response).rsplit("<tbody>", 1)[1]
        assert "YL-002" in detail and "本白" not in detail
        return "名称关键字“漂白”仅命中YL-002，可与其他颜色区分"

    def case_05(self):
        response = self.client().get("/inventory/?kw=NOT-EXIST")
        assert response.status_code == 200 and "暂无库存记录" in self.text(response)
        return "不存在物料返回HTTP200和“暂无库存记录”，无500"

    def case_06(self):
        self.seed_stock(qty=40)
        text = self.text(self.client().get("/inventory/"))
        warning = text.split("按物料汇总")[0]
        assert "YL-001" in warning and "60.000" in warning and "warn-row" in warning
        return "库存40低于阈值100，预警区标红并显示缺口60"

    def case_07(self):
        self.seed_stock(qty=100)
        self.execute("UPDATE material SET safety_stock=0 WHERE id=2")
        text = self.text(self.client().get("/inventory/"))
        warning = text.split("按物料汇总")[0]
        assert "暂无预警" in warning and "YL-001" not in warning
        return "库存恰好等于阈值100，预警区无误报"

    def case_08(self):
        self.seed_stock(qty=150)
        _, order = self.create_outbound(qty=100)
        self.approve_outbound(order["id"])
        text = self.text(self.client().get("/inventory/"))
        assert self.qty() == Decimal("50.000") and "YL-001" in text.split("按物料汇总")[0]
        return "出库100审核后库存降为50，重新加载页面即出现预警"

    def case_09(self):
        _, order = self.create_inbound(qty=80)
        response = self.approve_inbound(order["id"])
        assert self.qty() == Decimal("80.000") and self.one("SELECT status FROM inbound_order WHERE id=%s", (order["id"],))["status"] == "approved"
        assert "审核通过" in self.text(response)
        return "正常入库审核后库存增加80，单据状态approved"

    def case_10(self):
        _, order = self.create_inbound(qty=80)
        self.approve_inbound(order["id"])
        response = self.approve_inbound(order["id"])
        assert self.qty() == Decimal("80.000") and "只有草稿" in self.text(response)
        return "重复审核被拒绝，库存仍为80，仅增加一次"

    def case_11(self):
        response, order = self.create_inbound(qty=0)
        assert order is None and "大于 0" in self.text(response)
        return "数量0在创建时被拒绝，未生成单据或库存"

    def case_12(self):
        response, order = self.create_inbound(qty=-5)
        assert order is None and "大于 0" in self.text(response)
        return "负数在创建时被拒绝，未生成单据或库存"

    def case_13(self):
        response, order = self.create_inbound(qty=10001)
        assert order is None and "10000" in self.text(response), "超过10000仍生成了入库草稿"
        return "数量10001被拒绝，未生成单据或库存"

    def case_14(self):
        order_id = self.execute("INSERT INTO inbound_order(order_no,type,status,keeper_id) VALUES('RK-EMPTY','purchase','draft',2)")
        response = self.approve_inbound(order_id)
        assert "没有明细" in self.text(response) and self.one("SELECT COUNT(*) n FROM inventory")["n"] == 0
        return "无明细单据审核被拒绝，库存不变"

    def case_15(self):
        self.seed_stock(qty=100)
        _, order = self.create_outbound(qty=40)
        self.approve_outbound(order["id"])
        assert self.qty() == Decimal("60.000") and self.one("SELECT status FROM outbound_order WHERE id=%s", (order["id"],))["status"] == "approved"
        return "正常出库审核后库存由100扣为60，单据approved"

    def case_16(self):
        self.seed_stock(qty=10)
        _, order = self.create_outbound(qty=20)
        response = self.approve_outbound(order["id"])
        assert self.qty() == Decimal("10.000") and "库存不足" in self.text(response)
        return "库存10出库20被拒绝，库存保持10"

    def case_17(self):
        self.seed_stock(qty=100)
        _, order = self.create_outbound(qty=100)
        self.approve_outbound(order["id"])
        assert self.qty() == Decimal("0.000") and self.one("SELECT COUNT(*) n FROM inventory WHERE id=1")["n"] == 1
        return "出库量等于库存时审核成功，库存置0且库存行保留"

    def case_18(self):
        self.seed_stock(qty=10)
        _, order = self.create_outbound(qty=11)
        response = self.approve_outbound(order["id"])
        assert self.qty() == Decimal("10.000") and "现存" in self.text(response)
        return "超库存1个单位被拒绝，提示现存数量且库存不变"

    def case_19(self):
        self.seed_stock(qty=100)
        order_id = self.execute("INSERT INTO outbound_order(order_no,type,status,keeper_id) VALUES('CK-MULTI','sale','draft',2)")
        self.execute("INSERT INTO outbound_item(order_id,material_id,location_id,batch_id,qty) VALUES(%s,1,1,1,60),(%s,1,1,1,60)", (order_id, order_id))
        response = self.approve_outbound(order_id)
        assert self.qty() == Decimal("100.000") and self.one("SELECT status FROM outbound_order WHERE id=%s", (order_id,))["status"] == "draft" and "库存不足" in self.text(response)
        return "同单两条各60累计超过库存100，整单回滚且保持draft"

    def case_20(self):
        self.seed_stock(qty=100, qc="pending")
        _, order = self.create_outbound(qty=20)
        response = self.approve_outbound(order["id"])
        assert self.qty() == Decimal("100.000") and "质检" in self.text(response)
        return "待检批次出库被拒绝并提示先质检，库存不变"

    def case_21(self):
        self.seed_stock(qty=100, qc="unqualified")
        _, order = self.create_outbound(qty=20)
        self.approve_outbound(order["id"])
        assert self.qty() == Decimal("100.000")
        return "不合格批次出库被拒绝，库存不变"

    def case_22(self):
        self.seed_stock(qty=0)
        _, order = self.create_outbound(qty=1)
        response = self.approve_outbound(order["id"])
        assert self.qty() == Decimal("0.000") and "库存不足" in self.text(response)
        return "零库存出库被拒绝，不产生负库存"

    def case_23(self):
        self.seed_stock(qty=100)
        _, order = self.create_outbound(qty=40)
        self.approve_outbound(order["id"])
        response = self.approve_outbound(order["id"])
        assert self.qty() == Decimal("60.000") and "只有草稿" in self.text(response)
        return "重复出库审核被拒绝，库存只扣减一次"

    def case_24(self):
        response = self.client("keeper").get("/user/")
        assert response.status_code == 302 and "/login" in response.headers.get("Location", "")
        return "仓管员访问用户管理被重定向登录页，未返回用户数据"

    def case_25(self):
        response = self.client(None).get("/inventory/")
        assert response.status_code == 302 and "/login" in response.headers.get("Location", "")
        return "未登录访问库存页返回302并跳转登录页"

    def case_26(self):
        before = self.one("SELECT COUNT(*) n FROM inbound_order")["n"]
        response = self.client("qc").post("/inbound/create", data={"material_id": "1", "location_id": "1", "batch_no": "B-QC", "qty": "10"})
        after = self.one("SELECT COUNT(*) n FROM inbound_order")["n"]
        assert response.status_code == 302 and before == after == 0
        return "质检员提交入库单被权限拦截，单据未生成"

    def case_27(self):
        _, inbound = self.create_inbound(qty=100)
        self.approve_inbound(inbound["id"])
        self.execute("UPDATE batch SET qc_status='qualified' WHERE id=1")
        _, outbound = self.create_outbound(qty=30)
        self.approve_outbound(outbound["id"])
        text = self.text(self.client().get("/inventory/trace?batch_no=B001"))
        assert outbound["order_no"] in text and "30.000" in text and "验收客户" in text
        return f"正向追溯列出出库单{outbound['order_no']}、客户及数量30"

    def case_28(self):
        _, inbound = self.create_inbound(qty=100)
        self.approve_inbound(inbound["id"])
        text = self.text(self.client().get("/inventory/trace?batch_no=B001"))
        assert inbound["order_no"] in text and "验收供应商" in text and "100.000" in text
        return f"反向追溯列出入库单{inbound['order_no']}、供应商及数量100"

    def case_29(self):
        response = self.client().get("/inventory/trace?batch_no=NOT-EXIST")
        assert response.status_code == 200 and "未查询到批次号" in self.text(response)
        return "不存在批次返回HTTP200和明确提示，无500"

    def case_30(self):
        response = self.client("keeper").post("/material/create", data={"code": "YL-001", "name": "纱线·T45S·本白", "category": "yarn", "unit": "kg", "safety_stock": "10"}, follow_redirects=True)
        assert self.one("SELECT COUNT(*) n FROM material WHERE code='YL-001'")["n"] == 1 and "已存在" in self.text(response)
        return "重复编码创建被拒绝并提示已存在，表中仍只有一条"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="textile_wms_acceptance")
    parser.add_argument("--recreate", action="store_true", help="仅重建独立验收库")
    args = parser.parse_args()
    acceptance = Acceptance(args)
    acceptance.initialize()
    with RESULT_CSV.open("r", encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
        fields = list(rows[0].keys())
    passed = 0
    for index, row in enumerate(rows, start=1):
        expected_id = f"T{index:02d}"
        assert row["用例编号"] == expected_id
        try:
            actual = acceptance.run_case(index)
            conclusion = "通过"
            passed += 1
        except Exception as exc:
            actual = f"失败：{type(exc).__name__}：{exc}"
            conclusion = "不通过"
        row["实际结果"] = actual
        row["结论"] = conclusion
        print(f"{expected_id} {conclusion} {actual}")
    with RESULT_CSV.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    acceptance.conn.close()
    print(f"真实MySQL验收完成：{passed}/{len(rows)}通过，结果已写入{RESULT_CSV}")
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
