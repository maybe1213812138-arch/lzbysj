"""库存库位筛选专项测试，不连接真实MySQL。"""

import pytest

import blueprints.inventory_bp as inventory_bp


class FakeDB:
    def __init__(self):
        self.calls = []

    def query_all(self, sql, args=None):
        normalized = " ".join(sql.split())
        self.calls.append((normalized, args))
        if "FROM warehouse_location" in normalized and "SELECT id, code, name" in normalized:
            return [{"id": 2, "code": "A-01-02", "name": "验收库位2"}]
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


def test_inventory_combines_keyword_and_location_filters(client):
    client, fake = client
    response = client.get("/inventory/?kw=YL-001&location_id=2")

    assert response.status_code == 200
    inventory_calls = [call for call in fake.calls if "FROM inventory inv" in call[0]]
    assert len(inventory_calls) == 1
    sql, args = inventory_calls[0]
    assert "(m.code LIKE %s OR m.name LIKE %s)" in sql
    assert "inv.location_id = %s" in sql
    assert args == ("%YL-001%", "%YL-001%", 2)
    assert b'value="2" selected' in response.data
