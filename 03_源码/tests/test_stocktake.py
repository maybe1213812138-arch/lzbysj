# -*- coding: utf-8 -*-
"""盘点模块测试：账面快照、实盘录入、盘盈盘亏与过期快照回滚。"""

from decimal import Decimal

import pytest

import blueprints.stocktake_bp as sb


class FakeDB:
    def __init__(self):
        self.order = {"id": 1, "order_no": "PD-T001", "status": "draft", "location_id": 1}
        self.items = [
            {"id": 11, "material_id": 1, "batch_id": 10, "book_qty": Decimal("100"),
             "actual_qty": Decimal("110")},
            {"id": 12, "material_id": 2, "batch_id": 20, "book_qty": Decimal("50"),
             "actual_qty": Decimal("45")},
        ]
        self.current = {
            1: {"id": 101, "qty": Decimal("100"), "locked_qty": Decimal("0")},
            2: {"id": 102, "qty": Decimal("50"), "locked_qty": Decimal("0")},
        }
        self.stocks = [
            {"material_id": 1, "batch_id": 10, "qty": Decimal("100")},
            {"material_id": 2, "batch_id": 20, "qty": Decimal("50")},
        ]
        self.location_active = True
        self.writes = []
        self.committed = False
        self.rolled_back = False

    @staticmethod
    def _norm(sql):
        return " ".join(sql.split())

    def query_one(self, sql, args=None):
        s = self._norm(sql)
        if "FROM stock_check_order" in s:
            return self.order
        if "FROM warehouse_location" in s:
            return {"id": args[0]} if self.location_active else None
        if "FROM inventory" in s:
            return self.current.get(args[0])
        return None

    def query_all(self, sql, args=None):
        s = self._norm(sql)
        if "FROM inventory" in s:
            return list(self.stocks)
        if "FROM stock_check_item" in s:
            if "JOIN material" in s:
                named = []
                for item in self.items:
                    named.append({**item, "material_code": f"Y{item['material_id']:03d}",
                                  "material_name": "测试纱线", "unit": "kg",
                                  "batch_no": f"B{item['batch_id']}"})
                return named
            return list(self.items)
        if "FROM warehouse_location" in s:
            return [{"id": 1, "code": "A-01-01", "name": "A区1排1位"}]
        if "FROM stock_check_order o" in s:
            return []
        return []

    def execute(self, sql, args=None):
        s = self._norm(sql)
        self.writes.append((s, args))
        return 99 if "INSERT INTO stock_check_order" in s else 1

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    @property
    def inventory_writes(self):
        return [(sql, args) for sql, args in self.writes if "UPDATE inventory" in sql]


@pytest.fixture
def fake_db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(sb, "db", fake)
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


def test_create_stocktake_snapshots_all_location_stock(client, fake_db):
    response = client.post("/stocktake/create", data={"location_id": "1", "remark": "月末盘点"})
    assert response.status_code == 302
    assert "/stocktake/99/count" in response.headers["Location"]
    assert fake_db.committed
    item_inserts = [args for sql, args in fake_db.writes if "INSERT INTO stock_check_item" in sql]
    assert len(item_inserts) == 2
    assert item_inserts[0] == (99, 1, 10, Decimal("100"), Decimal("100"))
    assert not fake_db.inventory_writes


def test_create_stocktake_rejects_empty_location(client, fake_db):
    fake_db.stocks = []
    client.post("/stocktake/create", data={"location_id": "1"})
    assert not fake_db.committed
    assert not fake_db.writes


def test_count_stocktake_updates_draft_only(client, fake_db):
    response = client.post("/stocktake/1/count", data={"actual_11": "111", "actual_12": "46"})
    assert response.status_code == 302
    assert fake_db.committed
    assert not fake_db.inventory_writes
    updates = [args for sql, args in fake_db.writes if "UPDATE stock_check_item" in sql]
    assert updates == [(Decimal("111"), 11, 1), (Decimal("46"), 12, 1)]


def test_count_stocktake_rejects_invalid_actual(client, fake_db):
    response = client.post("/stocktake/1/count", data={"actual_11": "-1", "actual_12": "46"})
    assert response.status_code == 400
    assert not fake_db.committed
    assert not fake_db.writes


def test_approve_stocktake_applies_surplus_and_shortage(client, fake_db):
    client.post("/stocktake/approve/1")
    assert fake_db.committed and not fake_db.rolled_back
    updates = [args for _, args in fake_db.inventory_writes]
    assert updates == [(Decimal("110"), 101), (Decimal("45"), 102)]
    # 账面总量150，实盘总量155，净盘盈5。
    assert sum((args[0] for args in updates), Decimal("0")) == Decimal("155")
    assert any("盘盈盘亏合计：5" in str(args) for sql, args in fake_db.writes if "operation_log" in sql)


def test_approve_stocktake_rolls_back_stale_snapshot(client, fake_db):
    fake_db.current[1]["qty"] = Decimal("101")
    client.post("/stocktake/approve/1")
    assert fake_db.rolled_back and not fake_db.committed
    assert not fake_db.inventory_writes


def test_approve_stocktake_rejects_actual_below_locked_qty(client, fake_db):
    fake_db.current[1]["locked_qty"] = Decimal("120")
    client.post("/stocktake/approve/1")
    assert fake_db.rolled_back
    assert not fake_db.inventory_writes


def test_approve_stocktake_rejects_missing_inventory(client, fake_db):
    fake_db.current[1] = None
    client.post("/stocktake/approve/1")
    assert fake_db.rolled_back
    assert not fake_db.inventory_writes


def test_approve_stocktake_rejects_negative_actual(client, fake_db):
    fake_db.items[0]["actual_qty"] = Decimal("-1")
    client.post("/stocktake/approve/1")
    assert fake_db.rolled_back
    assert not fake_db.inventory_writes


def test_approve_stocktake_rejects_repeated_approval(client, fake_db):
    fake_db.order["status"] = "approved"
    client.post("/stocktake/approve/1")
    assert fake_db.rolled_back
    assert not fake_db.inventory_writes


def test_approve_stocktake_rejects_empty_items(client, fake_db):
    fake_db.items = []
    client.post("/stocktake/approve/1")
    assert fake_db.rolled_back
    assert not fake_db.inventory_writes


def test_count_page_renders_items(client):
    response = client.get("/stocktake/1/count")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "PD-T001" in html
    assert "actual_11" in html
    assert "测试纱线" in html


def test_qc_cannot_approve_stocktake(fake_db):
    from app import create_app

    app = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as c:
        with c.session_transaction() as s:
            s["user_id"] = 3
            s["role"] = "qc"
            s["real_name"] = "质检员"
        response = c.post("/stocktake/approve/1")
    assert response.status_code == 302
    assert not fake_db.writes
