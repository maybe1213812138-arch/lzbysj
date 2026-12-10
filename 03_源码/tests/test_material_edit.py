# -*- coding: utf-8 -*-
"""物料编辑测试：资料更新、编码唯一、数值校验与角色权限。

测试使用内存假库，不连接或修改真实 MySQL 数据。
"""

from decimal import Decimal

import pytest

import blueprints.material_bp as mb


class FakeDB:
    def __init__(self):
        self.rows = {
            1: {"id": 1, "code": "Y001", "name": "纱线·JC40S·本白", "category": "yarn",
                "spec": "JC40S", "unit": "kg", "safety_stock": Decimal("100.00"),
                "batch_managed": 1, "status": 1, "remark": "原备注"},
            2: {"id": 2, "code": "Y002", "name": "涤棉纱", "category": "yarn",
                "spec": "TC32S", "unit": "kg", "safety_stock": Decimal("80.00"),
                "batch_managed": 1, "status": 1, "remark": None},
        }
        self.writes = []
        self.committed = False

    @staticmethod
    def _norm(sql):
        return " ".join(sql.split())

    def query_one(self, sql, args=None):
        s = self._norm(sql)
        if "FROM material" not in s:
            return None
        if "code = %s" in s:
            code, excluded_id = args
            for row in self.rows.values():
                if row["code"] == code and row["id"] != excluded_id:
                    return dict(row)
            return None
        return self.rows.get(args[0])

    def execute(self, sql, args=None):
        self.writes.append((self._norm(sql), args))
        return 1

    def commit(self):
        self.committed = True


@pytest.fixture
def fake_db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(mb, "db", fake)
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


def valid_form(**overrides):
    data = {"code": "Y001", "name": "纱线·JC40S·漂白", "category": "yarn",
            "spec": "JC40S·本白", "unit": "kg", "safety_stock": "120.50",
            "remark": "已修订"}
    data.update(overrides)
    return data


def test_edit_page_renders_existing_material(client):
    response = client.get("/material/1/edit")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "编辑物料" in html
    assert 'value="Y001"' in html
    assert 'value="纱线·JC40S·本白"' in html


def test_edit_material_updates_and_logs(client, fake_db):
    response = client.post("/material/1/edit", data=valid_form())
    assert response.status_code == 302
    assert fake_db.committed
    update = next(item for item in fake_db.writes if "UPDATE material" in item[0])
    assert update[1] == ("Y001", "纱线·JC40S·漂白", "yarn", "JC40S·本白", "kg",
                         "120.5", "已修订", 1)
    assert any("operation_log" in sql for sql, _ in fake_db.writes)


def test_edit_material_rejects_duplicate_code(client, fake_db):
    response = client.post("/material/1/edit", data=valid_form(code="Y002"))
    assert response.status_code == 400
    assert not fake_db.committed
    assert not any("UPDATE material" in sql for sql, _ in fake_db.writes)


@pytest.mark.parametrize("field,value", [("code", ""), ("name", "")])
def test_edit_material_requires_code_and_name(client, fake_db, field, value):
    response = client.post("/material/1/edit", data=valid_form(**{field: value}))
    assert response.status_code == 400
    assert not fake_db.committed


@pytest.mark.parametrize("value", ["-1", "abc", "NaN", "Infinity"])
def test_edit_material_rejects_invalid_safety_stock(client, fake_db, value):
    response = client.post("/material/1/edit", data=valid_form(safety_stock=value))
    assert response.status_code == 400
    assert not fake_db.committed


def test_edit_material_rejects_invalid_category(client, fake_db):
    response = client.post("/material/1/edit", data=valid_form(category="other"))
    assert response.status_code == 400
    assert not fake_db.committed


def test_qc_cannot_edit_material(fake_db):
    from app import create_app

    app = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as c:
        with c.session_transaction() as s:
            s["user_id"] = 3
            s["role"] = "qc"
            s["real_name"] = "质检员"
        response = c.post("/material/1/edit", data=valid_form())
    assert response.status_code == 302
    assert not fake_db.writes
