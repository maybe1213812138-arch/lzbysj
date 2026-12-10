"""Waitress生产运行入口。

直接运行：python run_production.py
默认仅监听127.0.0.1:8000，公网访问应由Nginx反向代理，不直接暴露Waitress端口。
"""

import os

from app import app


def main():
    from waitress import serve

    host = os.environ.get("TEXTILE_HOST", "127.0.0.1")
    port = int(os.environ.get("TEXTILE_PORT", "8000"))
    threads = int(os.environ.get("TEXTILE_THREADS", "8"))
    serve(app, host=host, port=port, threads=threads)


if __name__ == "__main__":
    main()
