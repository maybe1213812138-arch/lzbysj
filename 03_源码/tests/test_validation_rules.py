# -*- coding: utf-8 -*-
"""可配置基础数据校验测试：库位三段式与物料命名规则。"""

import pytest

import blueprints.location_bp as lb
import blueprints.material_bp as mb


class FakeWriteDB:
    def __init__(self):
        self.writes = []
        self.committed = False

    def query_one(self, sql, args=None):
        return None

    def execute(self, sql, args=None):
        self.writes.append((" ".join(sql.split()), args))
        return 1

    def commit(self):
        self.committed = True


@pytest.fixture
def app(monkeypatch):
    from app import create_app

    material_db = FakeWriteDB()
    location_db = FakeWriteDB()
    monkeypatch.setattr(mb, "db", material_db)
    monkeypatch.setattr(lb, "db", location_db)
    application = create_app()
    application.config.update(TESTING=True)
    application.material_db = material_db
    application.location_db = location_db
    return application


@pytest.fixture
def client(app):
    with app.test_client() as c:
        with c.session_transaction() as s:
            s["user_id"] = 1
            s["role"] = "admin"
            s["real_name"] = "管理员"
        yield c


@pytest.mark.parametrize("name", ["纱线·JC40S·本白", "坯布·C32S·漂白", "成品布·40支·藏青"])
def test_material_name_rule_accepts_three_segments(name):
    assert mb.validate_material_name(name, r"^[^·\s]+·[^·\s]+·[^·\s]+$")


@pytest.mark.parametrize("name", ["普通纱线", "纱线·JC40S", "纱线·JC40S·本白·额外", "纱线· ·本白"])
def test_material_name_rule_rejects_invalid_segments(name):
    assert not mb.validate_material_name(name, r"^[^·\s]+·[^·\s]+·[^·\s]+$")


def test_create_material_applies_default_name_rule(client, app):
    client.post("/material/create", data={
        "code": "Y100", "name": "普通纱线", "category": "yarn", "unit": "kg", "safety_stock": "10"
    })
    assert not app.material_db.writes
    client.post("/material/create", data={
        "code": "Y100", "name": "纱线·JC40S·本白", "category": "yarn", "unit": "kg", "safety_stock": "10"
    })
    assert app.material_db.committed
    assert any("INSERT INTO material" in sql for sql, _ in app.material_db.writes)


def test_material_name_rule_can_be_overridden(client, app):
    app.config["MATERIAL_NAME_PATTERN"] = r"^[^·]+$"
    client.post("/material/create", data={
        "code": "Y101", "name": "普通纱线", "category": "yarn", "unit": "kg", "safety_stock": "10"
    })
    assert app.material_db.committed


def test_location_rule_accepts_existing_seed_format(client, app):
    client.post("/location/create", data={"code": "wh01-a01-01", "name": "A区1排1位"})
    assert app.location_db.committed
    insert = next(args for sql, args in app.location_db.writes if "INSERT INTO warehouse_location" in sql)
    assert insert[0] == "WH01-A01-01"


def test_location_rule_can_be_overridden(client, app):
    app.config["LOCATION_CODE_PATTERN"] = r"^X-\d{2}-\d{2}$"
    app.config["LOCATION_CODE_HINT"] = "X-01-01"
    client.post("/location/create", data={"code": "x-02-03", "name": "自定义库位"})
    assert app.location_db.committed
    insert = next(args for sql, args in app.location_db.writes if "INSERT INTO warehouse_location" in sql)
    assert insert[0] == "X-02-03"
