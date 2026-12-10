# -*- coding: utf-8 -*-
"""用户管理测试：账号创建、临时密码、角色权限与管理员保护。"""

import pytest

import blueprints.user_bp as ub


class FakeDB:
    def __init__(self):
        self.users = {
            1: {"id": 1, "username": "admin", "real_name": "主管理员", "role": "admin",
                "phone": None, "status": 1, "created_at": "2026-12-01"},
            2: {"id": 2, "username": "admin02", "real_name": "备用管理员", "role": "admin",
                "phone": None, "status": 1, "created_at": "2026-12-01"},
            3: {"id": 3, "username": "keeper", "real_name": "仓管员", "role": "keeper",
                "phone": None, "status": 1, "created_at": "2026-12-01"},
        }
        self.other_admin_count = 1
        self.writes = []
        self.committed = False
        self.rolled_back = False

    def query_one(self, sql, args=None):
        s = " ".join(sql.split())
        if "COUNT(*)" in s:
            return {"n": self.other_admin_count}
        if "FROM sys_user" not in s:
            return None
        if "username = %s" in s:
            return next((u for u in self.users.values() if u["username"] == args[0]), None)
        return self.users.get(args[0])

    def query_all(self, sql, args=None):
        return list(self.users.values())

    def execute(self, sql, args=None):
        self.writes.append((" ".join(sql.split()), args))
        return 1

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


@pytest.fixture
def fake_db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(ub, "db", fake)
    monkeypatch.setattr(ub.secrets, "token_urlsafe", lambda n: "TempPass123")
    monkeypatch.setattr(ub, "hash_password", lambda plain: f"hash:{plain}")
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
            s["real_name"] = "主管理员"
        yield c


def valid_form(**overrides):
    data = {"username": "keeper02", "real_name": "二号仓管", "role": "keeper", "phone": "13800000000"}
    data.update(overrides)
    return data


def test_create_user_hashes_temporary_password(client, fake_db):
    response = client.post("/user/create", data=valid_form())
    assert response.status_code == 302
    assert fake_db.committed
    insert = next(item for item in fake_db.writes if "INSERT INTO sys_user" in item[0])
    assert insert[1] == ("keeper02", "hash:TempPass123", "二号仓管", "keeper", "13800000000")
    log = next(args for sql, args in fake_db.writes if "operation_log" in sql)
    assert "TempPass123" not in str(log)


def test_create_user_rejects_duplicate_username(client, fake_db):
    client.post("/user/create", data=valid_form(username="keeper"))
    assert not fake_db.committed
    assert not fake_db.writes


@pytest.mark.parametrize("field,value", [
    ("username", "1bad"), ("username", "ab"), ("real_name", ""),
    ("role", "superadmin"), ("phone", "abc"),
])
def test_create_user_rejects_invalid_fields(client, fake_db, field, value):
    client.post("/user/create", data=valid_form(**{field: value}))
    assert not fake_db.committed
    assert not fake_db.writes


def test_reset_password_replaces_hash_without_logging_password(client, fake_db):
    client.post("/user/3/reset")
    assert fake_db.committed
    update = next(item for item in fake_db.writes if "UPDATE sys_user" in item[0])
    assert update[1] == ("hash:TempPass123", 3)
    log = next(args for sql, args in fake_db.writes if "operation_log" in sql)
    assert "TempPass123" not in str(log)


def test_admin_cannot_disable_self(client, fake_db):
    client.post("/user/1/toggle")
    assert not fake_db.committed
    assert not fake_db.writes


def test_last_active_admin_cannot_be_disabled(client, fake_db):
    fake_db.other_admin_count = 0
    client.post("/user/2/toggle")
    assert not fake_db.committed
    assert not fake_db.writes


def test_admin_can_be_disabled_when_another_admin_remains(client, fake_db):
    client.post("/user/2/toggle")
    assert fake_db.committed
    update = next(item for item in fake_db.writes if "UPDATE sys_user" in item[0])
    assert update[1] == (0, 2)


def test_keeper_can_be_disabled(client, fake_db):
    client.post("/user/3/toggle")
    assert fake_db.committed
    update = next(item for item in fake_db.writes if "UPDATE sys_user" in item[0])
    assert update[1] == (0, 3)


def test_non_admin_cannot_manage_users(fake_db):
    from app import create_app

    app = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as c:
        with c.session_transaction() as s:
            s["user_id"] = 3
            s["role"] = "keeper"
            s["real_name"] = "仓管员"
        response = c.post("/user/create", data=valid_form())
    assert response.status_code == 302
    assert not fake_db.writes


def test_user_list_renders_accounts(client):
    response = client.get("/user/")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "admin02" in html
    assert "新增用户" in html
    assert "用户管理" in html
