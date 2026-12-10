"""批次追溯反向查询的物料范围测试，不连接真实MySQL。

批次号只在同一物料内唯一（uk_material_batch），两个物料允许使用同一个批次号。
反向追溯若只按 batch_no 过滤，会把另一物料的入库单也列出来，属于串料。
"""

import pytest

import blueprints.inventory_bp as inventory_bp


class FakeDB:
    def __init__(self, batch_info):
        self.batch_info = batch_info
        self.calls = []

    def query_one(self, sql, args=None):
        self.calls.append((" ".join(sql.split()), args))
        return self.batch_info

    def query_all(self, sql, args=None):
        self.calls.append((" ".join(sql.split()), args))
        return []


@pytest.fixture
def make_client(monkeypatch):
    def _make(batch_info):
        fake = FakeDB(batch_info)
        monkeypatch.setattr(inventory_bp, "db", fake)
        from app import create_app

        app = create_app()
        app.config.update(TESTING=True)
        client = app.test_client()
        with client.session_transaction() as session:
            session.update(user_id=3, role="qc", real_name="验收质检")
        return client, fake

    return _make


def test_reverse_trace_filters_by_material(make_client):
    client, fake = make_client(
        {
            "id": 8,
            "material_id": 5,
            "batch_no": "20260817-008",
            "material_code": "Y005",
            "name": "纱线·JC32S·本白",
            "supplier": "盐城锦程面料",
            "in_date": "2026-08-17",
            "qc_status": "qualified",
            "qc_time": "2026-08-17 16:00:00",
        }
    )

    response = client.get("/inventory/trace?batch_no=20260817-008")

    assert response.status_code == 200
    reverse = [
        (sql, args)
        for sql, args in fake.calls
        if "FROM inbound_item" in sql and "i.batch_no = %s" in sql
    ]
    assert len(reverse) == 1
    sql, args = reverse[0]
    assert "i.material_id = %s" in sql
    assert args == ("20260817-008", 5)


def test_batch_info_carries_material_id(make_client):
    client, fake = make_client(
        {
            "id": 8,
            "material_id": 5,
            "batch_no": "20260817-008",
            "material_code": "Y005",
            "name": "纱线·JC32S·本白",
            "supplier": "盐城锦程面料",
            "in_date": "2026-08-17",
            "qc_status": "qualified",
            "qc_time": None,
        }
    )

    client.get("/inventory/trace?batch_no=20260817-008")

    sql, _ = fake.calls[0]
    assert "b.material_id" in sql


def test_forward_trace_uses_batch_id(make_client):
    client, fake = make_client(
        {
            "id": 8,
            "material_id": 5,
            "batch_no": "20260817-008",
            "material_code": "Y005",
            "name": "纱线·JC32S·本白",
            "supplier": "盐城锦程面料",
            "in_date": "2026-08-17",
            "qc_status": "qualified",
            "qc_time": None,
        }
    )

    client.get("/inventory/trace?batch_no=20260817-008")

    forward = [
        (sql, args)
        for sql, args in fake.calls
        if "FROM outbound_item" in sql
    ]
    assert len(forward) == 1
    sql, args = forward[0]
    assert "i.batch_id = %s" in sql
    assert args == (8,)
