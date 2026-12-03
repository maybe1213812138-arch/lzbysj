# -*- coding: utf-8 -*-
"""重置指定账号口令（答辩演示与本地维护用）。

用法（在 03_源码 目录下）：
    python scripts/reset_password.py keeper 123456
    python scripts/reset_password.py qc 123456
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pymysql  # noqa: E402

import auth  # noqa: E402
from config import Config  # noqa: E402


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    username, password = sys.argv[1], sys.argv[2]
    if len(password) < 6:
        print("口令至少 6 位")
        return 1

    conn = pymysql.connect(
        host=Config.MYSQL_HOST, port=Config.MYSQL_PORT, user=Config.MYSQL_USER,
        password=Config.MYSQL_PASSWORD, database=Config.MYSQL_DB,
        charset=Config.MYSQL_CHARSET, autocommit=True,
        cursorclass=pymysql.cursors.DictCursor,
    )
    cur = conn.cursor()
    cur.execute("SELECT id FROM sys_user WHERE username = %s", (username,))
    row = cur.fetchone()
    if not row:
        print(f"账号 {username} 不存在")
        return 1
    cur.execute(
        "UPDATE sys_user SET password_hash = %s WHERE id = %s",
        (auth.hash_password(password), row["id"]),
    )
    print(f"账号 {username} 口令已重置")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
