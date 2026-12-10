# -*- coding: utf-8 -*-
"""调拨模块测试：草稿、审核事务、库存守恒与失败回滚。

测试使用内存假库，不连接或修改真实 MySQL 数据。
"""

from decimal import Decimal

import pytest

import blueprints.transfer_bp as tb


class FakeDB:
    def __init__(self):
        self.order = {"id": 1, "order_no": "DB-T001", "status": "draft",
                      "from_location_id": 1, "to_location_id": 2, "keeper_id": 2}
        self.items = [{"material_id": 1, "batch_id": 10, "qty": Decimal("30")}]
        self.source = {"id": 100, "qty": Decimal("100")}
        self.target = {"id": 200, "qty": Decimal("20")}
        self.stock_by_id = {"id": 100, "material_id": 1, "location_id": 1, "batch_id": 10}
        self.target_active = True
        self.writes = []
        self.committed = False
        self.rolled_back = False

    @staticmethod
    def _norm(sql):
        return " ".join(sql.split())

    def query_one(self, sql, args=None):
        s = self._norm(sql)
        if "FROM transfer_order" in s:
            return self.order
        if "FROM warehouse_location" in s:
            return {"id": args[0]} if self.target_active else None
        if "FROM inventory" in s:
            if "WHERE id = %s" in s:
                return self.stock_by_id
            location_id = args[1]
            return self.source if location_id == self.order["from_location_id"] else self.target
        return None

    def query_all(self, sql, args=None):
        s = self._norm(sql)
        if "FROM transfer_item" in s and "JOIN material" not in s:
            return list(self.items)
        if "FROM inventory v" in s:
            return [{"id": 100, "qty": Decimal("100"), "code": "Y001", "name": "精梳棉纱",
                     "unit": "kg", "loc_code": "A-01-01", "batch_no": "B001"}]
        if "FROM warehouse_location" in s:
            return [{"id": 2, "code": "B-01-01", "name": "B区1排1位"}]
        if "FROM transfer_order o" in s:
            return []
        return []

    def execute(self, sql, args=None):
        self.writes.append((self._norm(sql), args))
        return 1

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    @property
    def inventory_writes(self):
        return [(sql, args) for sql, args in self.writes
                if sql.startswith("UPDATE inventory") or sql.startswith("INSERT INTO inventory")]


@pytest.fixture
def fake_db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(tb, "db", fake)
    return fake


@pytest.fixture
def client(fake_db):
    from app import create_app

    app = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as c:
        with c.session_transaction() as s:
            s["user_id"] = 2
            s["role"] = "keeper"
            s["real_name"] = "仓管员"
        yield c


def test_approve_transfer_debits_and_credits_same_qty(client, fake_db):
    response = client.post("/transfer/approve/1")
    assert response.status_code == 302
    assert fake_db.committed and not fake_db.rolled_back
    debit = next(item for item in fake_db.inventory_writes if "qty - %s" in item[0])
    credit = next(item for item in fake_db.inventory_writes if "qty + %s" in item[0])
    assert debit[1] == (Decimal("30"), 100)
    assert credit[1] == (Decimal("30"), 200)
    assert debit[1][0] == credit[1][0]  # 调出与调入数量一致，总库存守恒
    assert any("UPDATE transfer_order" in sql for sql, _ in fake_db.writes)


def test_approve_transfer_inserts_missing_target_inventory(client, fake_db):
    fake_db.target = None
    client.post("/transfer/approve/1")
    assert fake_db.committed
    insert = next(item for item in fake_db.inventory_writes if "INSERT INTO inventory" in item[0])
    assert insert[1] == (1, 2, 10, Decimal("30"))


def test_approve_transfer_rolls_back_when_stock_insufficient(client, fake_db):
    fake_db.source["qty"] = Decimal("20")
    client.post("/transfer/approve/1")
    assert fake_db.rolled_back and not fake_db.committed
    assert not fake_db.inventory_writes
    assert not any("UPDATE transfer_order" in sql for sql, _ in fake_db.writes)


def test_approve_transfer_rejects_same_source_and_target(client, fake_db):
    fake_db.order["to_location_id"] = 1
    client.post("/transfer/approve/1")
    assert fake_db.rolled_back
    assert not fake_db.inventory_writes


def test_approve_transfer_rejects_inactive_target(client, fake_db):
    fake_db.target_active = False
    client.post("/transfer/approve/1")
    assert fake_db.rolled_back
    assert not fake_db.inventory_writes


def test_approve_transfer_rejects_repeated_approval(client, fake_db):
    fake_db.order["status"] = "approved"
    client.post("/transfer/approve/1")
    assert fake_db.rolled_back
    assert not fake_db.inventory_writes


@pytest.mark.parametrize("qty", ["0", "-1", "10001", "abc", "NaN", "Infinity"])
def test_approve_transfer_rejects_invalid_qty(client, fake_db, qty):
    fake_db.items[0]["qty"] = qty
    client.post("/transfer/approve/1")
    assert fake_db.rolled_back
    assert not fake_db.inventory_writes


def test_create_transfer_only_writes_draft(client, fake_db):
    response = client.post("/transfer/create", data={
        "inventory_id": "100", "to_location_id": "2", "qty": "25.5", "remark": "移库测试"
    })
    assert response.status_code == 302
    assert fake_db.committed and not fake_db.rolled_back
    assert not fake_db.inventory_writes
    assert any("INSERT INTO transfer_order" in sql for sql, _ in fake_db.writes)
    assert any("INSERT INTO transfer_item" in sql for sql, _ in fake_db.writes)


def test_create_transfer_rejects_same_location(client, fake_db):
    client.post("/transfer/create", data={"inventory_id": "100", "to_location_id": "1", "qty": "10"})
    assert not fake_db.committed
    assert not fake_db.writes


def test_create_transfer_rejects_inactive_location(client, fake_db):
    fake_db.target_active = False
    client.post("/transfer/create", data={"inventory_id": "100", "to_location_id": "2", "qty": "10"})
    assert not fake_db.committed
    assert not fake_db.writes


def test_create_page_renders_stock_and_locations(client):
    response = client.get("/transfer/create")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "新建调拨单" in html
    assert "精梳棉纱" in html
    assert "B-01-01" in html


def test_qc_cannot_approve_transfer(fake_db):
    from app import create_app

    app = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as c:
        with c.session_transaction() as s:
            s["user_id"] = 3
            s["role"] = "qc"
            s["real_name"] = "质检员"
        response = c.post("/transfer/approve/1")
    assert response.status_code == 302
    assert not fake_db.writes
