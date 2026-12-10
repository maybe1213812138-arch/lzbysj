"""
出库模块单元测试（不依赖真实 MySQL）。

做法：把出库蓝图里的 db 模块替换成一个假的对象(FakeDB)，让它按 SQL 关键字
返回预置的单据/库存/批次数据，这样就能直接验证"审核出库"这条事务的四种关键
分支，而不动真库：

  1. 正常出库：库存扣减、单据置 approved、事务提交
  2. 库存不足：整体回滚，库存不变
  3. 批次未质检合格：整体回滚
  4. 非草稿单据：直接拦下，不产生任何写操作

运行方式（在 03_源码 目录下）：python -m pytest tests -q
"""

import pytest

import blueprints.outbound_bp as ob


class FakeDB:
    """假数据库：按 SQL 关键字返回预置数据，并记录所有调用。"""

    def __init__(self, order=None, items=None, inventory=None, inv_by_id=None,
                 batch_qc="qualified"):
        self.order = order
        self.items = items or []
        self.inventory = inventory or {}      # (material_id, location_id, batch_id) -> row
        self.inv_by_id = inv_by_id or {}      # inventory.id -> row（新建草稿时用）
        self.batch_qc = batch_qc
        self.calls = []
        self.committed = False
        self.rolled_back = False

    def _norm(self, sql):
        return " ".join(sql.split())

    def query_one(self, sql, args=None):
        s = self._norm(sql)
        self.calls.append(("q1", s, args))
        if "FROM outbound_order" in s:
            return self.order
        if "FROM batch" in s:
            return {"qc_status": self.batch_qc}
        if "FROM inventory" in s:
            if "WHERE id = %s" in s:
                return self.inv_by_id.get(args[0])
            return self.inventory.get(tuple(args[:3]))
        return None

    def query_all(self, sql, args=None):
        s = self._norm(sql)
        self.calls.append(("qa", s, args))
        if "FROM outbound_item" in s:
            return list(self.items)
        return []

    def execute(self, sql, args=None):
        s = self._norm(sql)
        self.calls.append(("ex", s, args))
        if s.startswith("UPDATE inventory SET qty = qty -"):
            qty, inv_id = args
            for row in self.inventory.values():
                if row["id"] == inv_id:
                    row["qty"] -= qty
        return 1

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    # 断言辅助
    def executed(self, keyword):
        return [c for c in self.calls if c[0] == "ex" and keyword in c[1]]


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
def patch_db(monkeypatch):
    """把出库蓝图用的 db 换成 FakeDB，返回装配函数。"""

    def _install(**kwargs):
        fake = FakeDB(**kwargs)
        monkeypatch.setattr(ob, "db", fake)
        return fake

    return _install


def _flashes(client):
    with client.session_transaction() as s:
        return s.get("_flashes", [])


def test_approve_deducts_inventory_on_success(client, patch_db):
    """正常出库：100 扣 20 → 80，单据 approved，提交事务。"""
    inv = {(1, 1, 5): {"id": 11, "qty": 100.0}}
    fake = patch_db(
        order={"id": 7, "order_no": "CK001", "status": "draft"},
        items=[{"material_id": 1, "location_id": 1, "batch_id": 5, "qty": 20.0}],
        inventory=inv,
    )
    r = client.post("/outbound/approve/7")
    assert r.status_code == 302
    assert fake.committed is True
    assert inv[(1, 1, 5)]["qty"] == 80.0
    assert fake.executed("UPDATE outbound_order SET status = 'approved'")
    assert fake.executed("INSERT INTO operation_log")


def test_approve_rejects_insufficient_stock(client, patch_db):
    """库存不足：不扣库存，回滚，提示里带"库存不足"。"""
    inv = {(1, 1, 5): {"id": 11, "qty": 10.0}}
    fake = patch_db(
        order={"id": 8, "order_no": "CK002", "status": "draft"},
        items=[{"material_id": 1, "location_id": 1, "batch_id": 5, "qty": 20.0}],
        inventory=inv,
    )
    r = client.post("/outbound/approve/8")
    assert r.status_code == 302
    assert fake.rolled_back is True
    assert fake.committed is False
    assert inv[(1, 1, 5)]["qty"] == 10.0
    assert not fake.executed("UPDATE inventory")
    msgs = [m for _, m in _flashes(client)]
    assert any("库存不足" in m for m in msgs)


def test_approve_rejects_unqualified_batch(client, patch_db):
    """批次待质检：拒绝出库，回滚。"""
    inv = {(1, 1, 5): {"id": 11, "qty": 100.0}}
    fake = patch_db(
        order={"id": 9, "order_no": "CK003", "status": "draft"},
        items=[{"material_id": 1, "location_id": 1, "batch_id": 5, "qty": 20.0}],
        inventory=inv,
        batch_qc="pending",
    )
    r = client.post("/outbound/approve/9")
    assert r.status_code == 302
    assert fake.rolled_back is True
    assert inv[(1, 1, 5)]["qty"] == 100.0
    msgs = [m for _, m in _flashes(client)]
    assert any("质检" in m for m in msgs)


def test_approve_ignores_non_draft_order(client, patch_db):
    """已审核的单据再点一次：直接拦下，不产生写操作。"""
    fake = patch_db(
        order={"id": 10, "order_no": "CK004", "status": "approved"},
        items=[{"material_id": 1, "location_id": 1, "batch_id": 5, "qty": 20.0}],
        inventory={(1, 1, 5): {"id": 11, "qty": 100.0}},
    )
    r = client.post("/outbound/approve/10")
    assert r.status_code == 302
    assert fake.committed is False
    assert fake.rolled_back is False
    assert not fake.executed("UPDATE inventory")


def test_create_rejects_non_positive_qty(client, patch_db):
    """新建草稿时数量填 0 或负数：不写库，直接退回。"""
    fake = patch_db(inv_by_id={1: {"id": 1, "material_id": 1, "location_id": 1,
                                   "batch_id": 5}})
    r = client.post("/outbound/create", data={"inventory_id": "1", "qty": "-5"})
    assert r.status_code == 302
    assert not fake.executed("INSERT INTO outbound_order")
    msgs = [m for _, m in _flashes(client)]
    assert any("大于 0" in m for m in msgs)


def test_create_writes_draft_order(client, patch_db):
    """新建草稿成功：写入单头和明细，且状态为 draft（不动库存）。"""
    fake = patch_db(inv_by_id={1: {"id": 1, "material_id": 1, "location_id": 1,
                                   "batch_id": 5}})
    r = client.post(
        "/outbound/create",
        data={"inventory_id": "1", "qty": "12", "type": "sale", "receiver": "某客户"},
    )
    assert r.status_code == 302
    assert fake.committed is True
    assert fake.executed("INSERT INTO outbound_order")
    assert fake.executed("INSERT INTO outbound_item")
    assert not fake.executed("UPDATE inventory")


def test_create_rejects_qty_over_limit_before_draft(client, patch_db):
    """出库草稿创建时即拦截超过10000的数量。"""
    fake = patch_db(inv_by_id={1: {"id": 1, "material_id": 1, "location_id": 1,
                                   "batch_id": 5}})
    response = client.post(
        "/outbound/create", data={"inventory_id": "1", "qty": "10001"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "10000" in response.get_data(as_text=True)
    assert not fake.executed("INSERT INTO outbound_order")
    assert not fake.executed("INSERT INTO outbound_item")
