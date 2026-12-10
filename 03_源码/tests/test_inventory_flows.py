"""出入库流水组合筛选专项测试，不连接真实MySQL。"""

import pytest

import blueprints.inventory_bp as inventory_bp


class FakeDB:
    def __init__(self):
        self.calls = []

    def query_all(self, sql, args=None):
        self.calls.append((" ".join(sql.split()), args))
        return []


@pytest.fixture
def client(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(inventory_bp, "db", fake)
    from app import create_app

    app = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as client:
        with client.session_transaction() as session:
            session.update(user_id=2, role="keeper", real_name="验收仓管")
        yield client, fake


def test_flows_filter_inbound_and_business_type(client):
    client, fake = client
    response = client.get("/inventory/flows?flow_type=inbound&doc_type=purchase")

    assert response.status_code == 200
    sql, args = fake.calls[0]
    assert "FROM inbound_item" in sql
    assert "FROM outbound_item" not in sql
    assert "o.status = 'approved'" in sql
    assert "WHERE o.type = %s" in sql
    assert args == ("purchase",)


def test_flows_filter_outbound_and_business_type(client):
    client, fake = client
    response = client.get("/inventory/flows?flow_type=outbound&doc_type=issue")

    assert response.status_code == 200
    sql, args = fake.calls[0]
    assert "FROM outbound_item" in sql
    assert "FROM inbound_item" not in sql
    assert "o.status = 'approved'" in sql
    assert args == ("issue",)
