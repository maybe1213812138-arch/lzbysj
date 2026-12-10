# -*- coding: utf-8 -*-
"""统计报表模块测试：页面渲染口径与 CSV 导出。

运行：python -m pytest tests/test_reports.py -q
"""

from datetime import date, timedelta

import pytest

import blueprints.reports_bp as rb


class FakeDB:
    """按 SQL 特征返回预置聚合结果，避免依赖真实库。"""

    def __init__(self):
        self.calls = []

    def query_all(self, sql, args=None):
        s = " ".join(sql.split())
        self.calls.append(s)
        if "WITH RECURSIVE dates" in s:
            start = date(2026, 12, 4)
            return [
                {"stat_date": start + timedelta(days=i),
                 "in_qty": 100 if i == 6 else 0, "out_qty": 50 if i == 6 else 0}
                for i in range(7)
            ]
        if "FROM warehouse_location" in s:
            return [
                {"code": "WH01-A01-01", "name": "A 区 1 号货架", "area": "A区",
                 "capacity": 5000, "qty": 1200, "kinds": 3},
                {"code": "WH01-B01-01", "name": "B 区 1 号货架", "area": "B区",
                 "capacity": 0, "qty": 0, "kinds": 0},
            ]
        # 收发存：两行，第一行期末 80（低于安全库存 100），第二行期末 600
        return [
            {"code": "Y001", "name": "纱线·JC40S·本白", "unit": "kg",
             "safety_stock": 300, "in_qty": 500, "out_qty": 420, "end_qty": 80},
            {"code": "Y002", "name": "纱线·C32S·漂白", "unit": "kg",
             "safety_stock": 200, "in_qty": 100, "out_qty": 100, "end_qty": 600},
        ]


@pytest.fixture
def client(monkeypatch):
    from app import create_app

    monkeypatch.setattr(rb, "db", FakeDB())
    app = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as c:
        with c.session_transaction() as s:
            s["user_id"] = 1
            s["role"] = "admin"
            s["real_name"] = "系统管理员"
        yield c


def test_reports_page_renders(client):
    """页面能渲染，且期初 = 期末 - 入库 + 出库 的口径正确。"""
    r = client.get("/reports/")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "收发存汇总" in html and "库位分布" in html
    # Y001：80 - 500 + 420 = 0
    assert ">0.00<" in html
    assert "纱线·JC40S·本白" in html


def test_turnover_and_warning(client):
    """周转率 = 出库 420 / 平均库存 40 = 10.5；低于安全库存的物料计入预警数。"""
    r = client.get("/reports/")
    html = r.get_data(as_text=True)
    assert "10.5" in html
    assert "warn-row" in html


def test_trend_chart_includes_seven_days_and_bar_widths(client):
    """趋势图保留7个日期，入库100、出库50对应100%与50%条宽。"""
    response = client.get("/reports/")
    html = response.get_data(as_text=True)
    assert "近7日出入库趋势" in html
    assert "12-04" in html and "12-10" in html
    assert "width:100.0%" in html
    assert "width:50.0%" in html


def test_export_csv(client):
    """导出 CSV：表头齐全，行数 = 表头 + 物料数。"""
    r = client.get("/reports/export.csv")
    assert r.status_code == 200
    assert "attachment" in r.headers["Content-Disposition"]
    text = r.get_data(as_text=True)
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    assert lines[0].lstrip("\ufeff").startswith("物料编码")
    assert len(lines) == 3
    assert "Y001" in text


def test_reports_requires_login():
    """未登录访问应被拦回登录页。"""
    from app import create_app

    app = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as c:
        r = c.get("/reports/")
        assert r.status_code == 302
        assert "/login" in r.headers["Location"]
