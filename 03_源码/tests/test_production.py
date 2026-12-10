# -*- coding: utf-8 -*-
"""生产入口测试：确认Waitress监听地址、端口和线程参数可配置。"""

import sys
import types


def test_production_server_defaults(monkeypatch):
    for name in ("TEXTILE_HOST", "TEXTILE_PORT", "TEXTILE_THREADS"):
        monkeypatch.delenv(name, raising=False)
    calls = []
    fake_waitress = types.SimpleNamespace(
        serve=lambda app, **kwargs: calls.append((app, kwargs))
    )
    monkeypatch.setitem(sys.modules, "waitress", fake_waitress)

    import run_production

    run_production.main()
    assert len(calls) == 1
    _, kwargs = calls[0]
    assert kwargs == {"host": "127.0.0.1", "port": 8000, "threads": 8}


def test_production_server_accepts_environment(monkeypatch):
    monkeypatch.setenv("TEXTILE_HOST", "127.0.0.2")
    monkeypatch.setenv("TEXTILE_PORT", "8100")
    monkeypatch.setenv("TEXTILE_THREADS", "4")
    calls = []
    fake_waitress = types.SimpleNamespace(
        serve=lambda app, **kwargs: calls.append(kwargs)
    )
    monkeypatch.setitem(sys.modules, "waitress", fake_waitress)

    import run_production

    run_production.main()
    assert calls == [{"host": "127.0.0.2", "port": 8100, "threads": 4}]
