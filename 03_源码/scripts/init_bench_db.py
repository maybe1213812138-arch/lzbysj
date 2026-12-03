# -*- coding: utf-8 -*-
"""在独立库里重建一份表结构，用于大数据集压测（不动教学库 textile_wms）。

用法（在 03_源码 目录下）：
    python scripts/init_bench_db.py --db textile_wms_bench
"""

import argparse
import os
import re
import sys

import pymysql

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from config import Config  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="textile_wms_bench")
    args = ap.parse_args()

    sql_path = os.path.join(os.path.dirname(ROOT), "02_数据库", "schema.sql")
    with open(sql_path, encoding="utf-8") as f:
        sql = f.read()

    if args.db == Config.MYSQL_DB and args.db == "textile_wms":
        raise SystemExit("拒绝在教学库上执行：请换一个 --db 名称")
    sql = re.sub(r"\btextile_wms\b", args.db, sql)

    conn = pymysql.connect(
        host=Config.MYSQL_HOST, port=Config.MYSQL_PORT, user=Config.MYSQL_USER,
        password=Config.MYSQL_PASSWORD, charset=Config.MYSQL_CHARSET,
        autocommit=True,
    )
    cur = conn.cursor()
    stmts = [s.strip() for s in sql.split(";") if s.strip()]
    for st in stmts:
        cur.execute(st)
    cur.execute(f"SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = %s",
                (args.db,))
    print(f"库 {args.db} 已重建，表数量：{cur.fetchone()[0]}")
    conn.close()


if __name__ == "__main__":
    main()
