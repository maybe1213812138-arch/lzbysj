# -*- coding: utf-8 -*-
"""质检模块测试：结论保存、角色权限、参数校验与页面查询。"""

import pytest

import blueprints.qc_bp as qb


class FakeDB:
    def __init__(self):
        self.batch = {"id": 10, "batch_no": "B20261201"}
        self.writes = []
        self.committed = False
        self.rolled_back = False
        self.fail_on_write = False

    def query_one(self, sql, args=None):
        if "FROM batch" in " ".join(sql.split()):
            return self.batch
        return None

    def query_all(self, sql, args=None):
        return [{"id": 10, "batch_no": "B20261201", "qc_status": "pending",
                 "qc_time": None, "in_date": "2026-12-01", "remark": None,
                 "material_code": "Y001", "material_name": "精梳棉纱", "spec": "JC40S",
                 "unit": "kg", "qc_user_name": None, "stock_qty": 100}]

    def execute(self, sql, args=None):
        if self.fail_on_write:
            raise RuntimeError("simulated database failure")
        self.writes.append((" ".join(sql.split()), args))
        return 1

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


@pytest.fixture
def fake_db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(qb, "db", fake)
    return fake


@pytest.fixture
def client(fake_db):
    from app import create_app

    app = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as c:
        with c.session_transaction() as s:
            s["user_id"] = 3
            s["role"] = "qc"
            s["real_name"] = "质检员"
        yield c


@pytest.mark.parametrize("result", ["qualified", "unqualified"])
def test_qc_can_save_inspection_result(client, fake_db, result):
    response = client.post("/qc/10/inspect", data={"result": result, "remark": "抽检完成"})
    assert response.status_code == 302
    assert fake_db.committed and not fake_db.rolled_back
    update = next(item for item in fake_db.writes if "UPDATE batch" in item[0])
    assert update[1] == (result, 3, "抽检完成", 10)
    assert any("operation_log" in sql for sql, _ in fake_db.writes)


def test_invalid_inspection_result_is_rejected(client, fake_db):
    client.post("/qc/10/inspect", data={"result": "pending"})
    assert not fake_db.writes
    assert not fake_db.committed


def test_missing_batch_is_rejected(client, fake_db):
    fake_db.batch = None
    client.post("/qc/10/inspect", data={"result": "qualified"})
    assert not fake_db.writes
    assert not fake_db.committed


def test_database_failure_rolls_back(client, fake_db):
    fake_db.fail_on_write = True
    client.post("/qc/10/inspect", data={"result": "qualified"})
    assert fake_db.rolled_back and not fake_db.committed


def test_keeper_cannot_inspect_batch(fake_db):
    from app import create_app

    app = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as c:
        with c.session_transaction() as s:
            s["user_id"] = 2
            s["role"] = "keeper"
            s["real_name"] = "仓管员"
        response = c.post("/qc/10/inspect", data={"result": "qualified"})
    assert response.status_code == 302
    assert not fake_db.writes


def test_qc_list_renders_batch(client):
    response = client.get("/qc/")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "B20261201" in html
    assert "精梳棉纱" in html
    assert "质检操作" in html
