"""
数据库访问层。

设计要点：
1. 每个请求复用一条连接（存放在 flask.g 里），请求结束自动关闭；
2. 默认关闭自动提交（autocommit=False），需要提交时显式 commit，
   这样"单据审核 → 批量改库存"可以放在一个事务里，失败整体回滚。
"""

import pymysql
from flask import g, current_app


def get_conn():
    """获取当前请求的数据库连接，不存在则新建。"""
    if "db_conn" not in g:
        cfg = current_app.config
        g.db_conn = pymysql.connect(
            host=cfg["MYSQL_HOST"],
            port=cfg["MYSQL_PORT"],
            user=cfg["MYSQL_USER"],
            password=cfg["MYSQL_PASSWORD"],
            database=cfg["MYSQL_DB"],
            charset=cfg["MYSQL_CHARSET"],
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=False,
        )
    return g.db_conn


def close_conn(exception=None):
    """请求结束时关闭连接；有异常则回滚。"""
    conn = g.pop("db_conn", None)
    if conn is None:
        return
    try:
        if exception is not None:
            conn.rollback()
    finally:
        conn.close()


def query_all(sql, args=None):
    """查询多行，返回 list[dict]。"""
    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchall()


def query_one(sql, args=None):
    """查询单行，返回 dict 或 None。"""
    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchone()


def execute(sql, args=None):
    """执行写操作（不提交），返回自增主键或影响行数。"""
    conn = get_conn()
    with conn.cursor() as cur:
        affected = cur.execute(sql, args)
        return cur.lastrowid if cur.lastrowid else affected


def commit():
    get_conn().commit()


def rollback():
    get_conn().rollback()
