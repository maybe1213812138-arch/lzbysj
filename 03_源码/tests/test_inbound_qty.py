# -*- coding: utf-8 -*-
"""入库数量校验测试：负数不得倒扣库存，单笔不得超过 10000。

运行：python -m pytest tests/test_inbound_qty.py -q
"""

import pytest

import blueprints.inbound_bp as ib


class FakeDB:
    def __init__(self, order, items, inventory):
        self.order = order
        self.items = items
        self.inventory = inventory
        self.writes = []
        self.committed = False
        self.rolled_back = False

    @staticmethod
    def _norm(sql):
        return " ".join(sql.split())

    def query_one(self, sql, args=None):
        s = self._norm(sql)
        if "FROM inbound_order" in s:
            return self.order
        if "FROM batch" in s:
            return None
        if "FROM inventory" in s:
            return self.inventory.get(tuple(args[:3]))
        return None

    def query_all(self, sql, args=None):
        if "FROM inbound_item" in self._norm(sql):
            return list(self.items)
        return []

    def execute(self, sql, args=None):
        self.writes.append(self._norm(sql))
        return 1

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    @property
    def touched_inventory(self):
        return [w for w in self.writes if "inventory" in w or "batch" in w.lower()]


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
        fake = FakeDB(
            order=kwargs.get("order", {"id": 1, "order_no": "RK-T", "status": "draft"}),
            items=kwargs["items"],
            inventory=kwargs.get("inventory", {}),
        )
        monkeypatch.setattr(ib, "db", fake)
        return fake

    return _install


def test_inbound_rejects_negative_qty(client, install):
    """入库数量为负：拒绝，不写库存。"""
    fake = install(items=[{"material_id": 1, "location_id": 1, "batch_no": "B001",
                           "qty": -50}])
    client.post("/inbound/approve/1")
    assert fake.rolled_back and not fake.committed
    assert not fake.touched_inventory


def test_inbound_rejects_qty_over_limit(client, install):
    """入库数量 20000 > 10000：拒绝，不写库存。"""
    fake = install(items=[{"material_id": 1, "location_id": 1, "batch_no": "B002",
                           "qty": 20000}])
    client.post("/inbound/approve/1")
    assert fake.rolled_back
    assert not fake.touched_inventory


def test_create_rejects_qty_over_limit_before_draft(client, install):
    """创建草稿即拦截超限数量，不写入单头或明细。"""
    fake = install(items=[])
    response = client.post("/inbound/create", data={
        "material_id": "1", "location_id": "1", "batch_no": "B003", "qty": "10001",
    }, follow_redirects=True)
    assert response.status_code == 200
    assert "10000" in response.get_data(as_text=True)
    assert not any("INSERT INTO inbound_order" in sql for sql in fake.writes)
    assert not any("INSERT INTO inbound_item" in sql for sql in fake.writes)
