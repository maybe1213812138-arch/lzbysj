# -*- coding: utf-8 -*-
"""库位维护模块测试：编码校验、新增、编辑、权限与启停边界。

运行：python -m pytest tests/test_location.py -q
测试使用内存假库，不连接或修改真实 MySQL 数据。
"""

from decimal import Decimal

import pytest

import blueprints.location_bp as lb


class FakeDB:
    def __init__(self, locations=None, stock_qty=0):
        self.locations = locations or {}
        self.stock_qty = stock_qty
        self.writes = []
        self.committed = False

    @staticmethod
    def _norm(sql):
        return " ".join(sql.split())

    def query_all(self, sql, args=None):
        s = self._norm(sql)
        if "SELECT DISTINCT area" in s:
            return [{"area": "A区"}]
        if "FROM warehouse_location" in s:
            return [dict(row) for row in self.locations.values()]
        return []

    def query_one(self, sql, args=None):
        s = self._norm(sql)
        if "FROM inventory" in s:
            return {"qty": self.stock_qty}
        if "FROM warehouse_location" in s:
            if "code = %s" in s:
                code = args[0]
                excluded_id = args[1] if "id <>" in s else None
                for row in self.locations.values():
                    if row["code"] == code and row["id"] != excluded_id:
                        return dict(row)
                return None
            return self.locations.get(args[0])
        return None

    def execute(self, sql, args=None):
        self.writes.append((self._norm(sql), args))
        return 1

    def commit(self):
        self.committed = True


@pytest.fixture
def fake_db(monkeypatch):
    fake = FakeDB({
        1: {"id": 1, "code": "A-01-01", "name": "A区1排1位", "area": "A区",
            "capacity": Decimal("500.00"), "status": 1, "remark": "原库位"},
        2: {"id": 2, "code": "B-01-01", "name": "B区1排1位", "area": "B区",
            "capacity": None, "status": 0, "remark": None},
    })
    monkeypatch.setattr(lb, "db", fake)
    return fake


@pytest.fixture
def client(fake_db):
    from app import create_app

    app = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as c:
        with c.session_transaction() as s:
            s["user_id"] = 1
            s["role"] = "admin"
            s["real_name"] = "系统管理员"
        yield c


@pytest.mark.parametrize("code", ["A-01-01", "b-12-03", "wh01-a01-01", "WH01-B12-03"])
def test_parse_location_form_accepts_three_part_code(code):
    data, error = lb.parse_location_form({"code": code, "name": "测试库位", "capacity": "20.50"})
    assert error is None
    assert data["code"] == code.upper()
    assert data["capacity"] == "20.5"


@pytest.mark.parametrize("code", ["", "A0101", "A-1-01", "AA-01-01", "A-01-01-01"])
def test_parse_location_form_rejects_invalid_code(code):
    data, error = lb.parse_location_form({"code": code, "name": "测试库位"})
    assert data is None
    assert error


@pytest.mark.parametrize("capacity", ["-1", "abc", "NaN", "Infinity"])
def test_parse_location_form_rejects_invalid_capacity(capacity):
    data, error = lb.parse_location_form(
        {"code": "A-02-01", "name": "测试库位", "capacity": capacity}
    )
    assert data is None
    assert "容量" in error


def test_create_location_normalizes_code_and_writes_log(client, fake_db):
    response = client.post("/location/create", data={
        "code": "c-02-03", "name": "C区2排3位", "area": "C区",
        "capacity": "800.00", "remark": "新增测试",
    })
    assert response.status_code == 302
    assert fake_db.committed
    insert = next(item for item in fake_db.writes if "INSERT INTO warehouse_location" in item[0])
    assert insert[1][0] == "C-02-03"
    assert any("operation_log" in sql for sql, _ in fake_db.writes)


def test_create_location_rejects_duplicate(client, fake_db):
    response = client.post("/location/create", data={"code": "A-01-01", "name": "重复库位"})
    assert response.status_code == 302
    assert not fake_db.writes
    assert not fake_db.committed


def test_edit_location_updates_fields(client, fake_db):
    response = client.post("/location/1/edit", data={
        "code": "A-01-02", "name": "A区1排2位", "area": "A区",
        "capacity": "600", "remark": "已调整",
    })
    assert response.status_code == 302
    assert fake_db.committed
    update = next(item for item in fake_db.writes if "UPDATE warehouse_location" in item[0])
    assert update[1] == ("A-01-02", "A区1排2位", "A区", "600", "已调整", 1)


def test_edit_location_rejects_other_rows_code(client, fake_db):
    response = client.post("/location/1/edit", data={"code": "B-01-01", "name": "编码冲突"})
    assert response.status_code == 400
    assert not fake_db.committed
    assert not any("UPDATE warehouse_location" in sql for sql, _ in fake_db.writes)


def test_location_with_stock_cannot_be_disabled(client, fake_db):
    fake_db.stock_qty = Decimal("3.5")
    response = client.post("/location/1/toggle")
    assert response.status_code == 302
    assert not fake_db.committed
    assert not any("UPDATE warehouse_location" in sql for sql, _ in fake_db.writes)


def test_empty_location_can_be_disabled(client, fake_db):
    response = client.post("/location/1/toggle")
    assert response.status_code == 302
    assert fake_db.committed
    update = next(item for item in fake_db.writes if "UPDATE warehouse_location" in item[0])
    assert update[1] == (0, 1)


def test_location_list_renders(client):
    response = client.get("/location/")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "库位列表" in html
    assert "A-01-01" in html
    assert "新增库位" in html


def test_qc_cannot_create_location(fake_db):
    from app import create_app

    app = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as c:
        with c.session_transaction() as s:
            s["user_id"] = 3
            s["role"] = "qc"
            s["real_name"] = "质检员"
        response = c.post("/location/create", data={"code": "C-01-01", "name": "越权库位"})
    assert response.status_code == 302
    assert not fake_db.writes
