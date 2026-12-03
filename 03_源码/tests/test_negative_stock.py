# -*- coding: utf-8 -*-
"""负库存拦截专项测试（任务书要求的 10 条用例）。

与 tests/test_outbound.py 的区别：
- 那个文件验证"正常路径 + 四类拒绝"，本文件只针对"库存会不会被扣成负数"这一条红线；
- 本文件的 FakeDB 会记录库存快照，rollback 时恢复，因此可以断言"整单回滚后库存一分没动"。

运行：python -m pytest tests/test_negative_stock.py -q
"""

import pytest

import blueprints.outbound_bp as ob


class TxFakeDB:
    """带事务语义的假库：rollback 会把库存恢复到进入事务前的状态。"""

    def __init__(self, order=None, items=None, inventory=None, batch_qc="qualified"):
        self.order = order
        self.items = items or []
        self.inventory = inventory if inventory is not None else {}
        self.batch_qc = batch_qc
        self.committed = False
        self.rolled_back = False
        self.writes = []
        self._snapshot = {k: dict(v) for k, v in self.inventory.items()}

    @staticmethod
    def _norm(sql):
        return " ".join(sql.split())

    def query_one(self, sql, args=None):
        s = self._norm(sql)
        if "FROM outbound_order" in s:
            return self.order
        if "FROM batch" in s:
            return {"qc_status": self.batch_qc}
        if "FROM inventory" in s:
            if "WHERE id = %s" in s:
                for row in self.inventory.values():
                    if row["id"] == args[0]:
                        return row
                return None
            return self.inventory.get(tuple(args[:3]))
        return None

    def query_all(self, sql, args=None):
        if "FROM outbound_item" in self._norm(sql):
            return list(self.items)
        return []

    def execute(self, sql, args=None):
        s = self._norm(sql)
        self.writes.append(s)
        if s.startswith("UPDATE inventory SET qty = qty -"):
            qty, inv_id = args
            for row in self.inventory.values():
                if row["id"] == inv_id:
                    row["qty"] = round(row["qty"] - qty, 6)
        return 1

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True
        for k, v in self._snapshot.items():
            self.inventory[k] = dict(v)

    @property
    def deducted(self):
        return [w for w in self.writes if w.startswith("UPDATE inventory")]


@pytest.fixture
def client():
    from app import create_app

    app = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as c:
        with c.session_transaction() as s:
            s["user_id"] = 2
            s["role"] = "keeper"
            s["real_name"] = "张仓管"
        yield c


@pytest.fixture
def install(monkeypatch):
    def _install(**kwargs):
        fake = TxFakeDB(**kwargs)
        monkeypatch.setattr(ob, "db", fake)
        return fake

    return _install


def flashes(client):
    with client.session_transaction() as s:
        return [m for _, m in s.get("_flashes", [])]


def item(qty, mid=1, lid=1, bid=5):
    return {"material_id": mid, "location_id": lid, "batch_id": bid, "qty": qty}


# ---------------- 1—4：余量不足的四种形态 ----------------
def test_n01_qty_greater_than_stock(client, install):
    """N01 出库 150，现存 100：拒绝，库存不动。"""
    inv = {(1, 1, 5): {"id": 11, "qty": 100.0}}
    fake = install(order={"id": 1, "order_no": "CK-N01", "status": "draft"},
                   items=[item(150)], inventory=inv)
    client.post("/outbound/approve/1")
    assert fake.rolled_back and not fake.committed
    assert not fake.deducted
    assert inv[(1, 1, 5)]["qty"] == 100.0
    assert any("库存不足" in m for m in flashes(client))


def test_n02_qty_equals_stock_plus_one(client, install):
    """N02 出库量 = 现存 + 1：边界不接受，拒绝。"""
    inv = {(1, 1, 5): {"id": 11, "qty": 100.0}}
    fake = install(order={"id": 2, "order_no": "CK-N02", "status": "draft"},
                   items=[item(101)], inventory=inv)
    client.post("/outbound/approve/2")
    assert fake.rolled_back
    assert inv[(1, 1, 5)]["qty"] == 100.0


def test_n03_zero_stock(client, install):
    """N03 现存为 0，出库 1：拒绝，且不产生负库存行。"""
    inv = {(1, 1, 5): {"id": 11, "qty": 0.0}}
    fake = install(order={"id": 3, "order_no": "CK-N03", "status": "draft"},
                   items=[item(1)], inventory=inv)
    client.post("/outbound/approve/3")
    assert fake.rolled_back
    assert inv[(1, 1, 5)]["qty"] == 0.0


def test_n04_inventory_row_missing(client, install):
    """N04 库存行不存在（物料+库位+批次组合查不到）：按现存 0 处理并拒绝。"""
    inv = {}
    fake = install(order={"id": 4, "order_no": "CK-N04", "status": "draft"},
                   items=[item(5)], inventory=inv)
    client.post("/outbound/approve/4")
    assert fake.rolled_back
    assert not fake.deducted
    assert any("库存不足" in m for m in flashes(client))


# ---------------- 5—6：一单多明细，整单回滚 ----------------
def test_n05_second_line_overdraw_rolls_back_first(client, install):
    """N05 两条明细，第 2 条超量：第 1 条已扣的也要回滚。"""
    inv = {(1, 1, 5): {"id": 11, "qty": 100.0},
           (2, 1, 6): {"id": 12, "qty": 30.0}}
    fake = install(order={"id": 5, "order_no": "CK-N05", "status": "draft"},
                   items=[item(40, mid=1, bid=5), item(50, mid=2, bid=6)],
                   inventory=inv)
    client.post("/outbound/approve/5")
    assert fake.rolled_back and not fake.committed
    assert inv[(1, 1, 5)]["qty"] == 100.0
    assert inv[(2, 1, 6)]["qty"] == 30.0


def test_n06_sum_overdraw_across_lines(client, install):
    """N06 两条明细各自不超，但合计超过同一库存行余量：第 2 条被拦，整单回滚。"""
    inv = {(1, 1, 5): {"id": 11, "qty": 60.0}}
    fake = install(order={"id": 6, "order_no": "CK-N06", "status": "draft"},
                   items=[item(40), item(40)], inventory=inv)
    client.post("/outbound/approve/6")
    assert fake.rolled_back
    assert inv[(1, 1, 5)]["qty"] == 60.0


# ---------------- 7—8：精度与并发 ----------------
def test_n07_decimal_boundary(client, install):
    """N07 现存 0.200，出库 0.250：小数位不允许被四舍五入放过。"""
    inv = {(1, 1, 5): {"id": 11, "qty": 0.2}}
    fake = install(order={"id": 7, "order_no": "CK-N07", "status": "draft"},
                   items=[item(0.25)], inventory=inv)
    client.post("/outbound/approve/7")
    assert fake.rolled_back
    assert inv[(1, 1, 5)]["qty"] == 0.2


def test_n08_concurrent_two_orders(client, install):
    """N08 两单先后审核同一库存行：第一单通过，第二单因余量不足被拒。"""
    inv = {(1, 1, 5): {"id": 11, "qty": 100.0}}
    first = install(order={"id": 81, "order_no": "CK-N08A", "status": "draft"},
                    items=[item(80)], inventory=inv)
    client.post("/outbound/approve/81")
    assert first.committed
    assert inv[(1, 1, 5)]["qty"] == 20.0

    second = install(order={"id": 82, "order_no": "CK-N08B", "status": "draft"},
                     items=[item(80)], inventory=inv)
    client.post("/outbound/approve/82")
    assert second.rolled_back
    assert inv[(1, 1, 5)]["qty"] == 20.0


# ---------------- 9—10：脏数据兜底 ----------------
def test_n09_negative_qty_on_approve(client, install):
    """N09 明细数量为负（绕过创建校验的脏数据）：审核必须拦截，不能反向加库存。"""
    inv = {(1, 1, 5): {"id": 11, "qty": 100.0}}
    fake = install(order={"id": 9, "order_no": "CK-N09", "status": "draft"},
                   items=[item(-30)], inventory=inv)
    client.post("/outbound/approve/9")
    assert fake.rolled_back
    assert inv[(1, 1, 5)]["qty"] == 100.0


def test_n10_qty_over_upper_limit(client, install):
    """N10 单笔数量超过 10000：审核必须拦截。"""
    inv = {(1, 1, 5): {"id": 11, "qty": 50000.0}}
    fake = install(order={"id": 10, "order_no": "CK-N10", "status": "draft"},
                   items=[item(20000)], inventory=inv)
    client.post("/outbound/approve/10")
    assert fake.rolled_back
    assert inv[(1, 1, 5)]["qty"] == 50000.0
