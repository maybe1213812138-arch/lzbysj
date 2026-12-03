"""
全局配置。请先把 MYSQL_PASSWORD 改成你本机 MySQL 的 root 密码。
数据库名可用环境变量 TEXTILE_DB 覆盖，便于压测时切到独立的大数据集库。
"""

import os

class Config:
    # Flask 会话密钥，正式部署请改成随机长字符串
    SECRET_KEY = "textile-wms-dev-secret-change-me"

    # MySQL 连接参数
    MYSQL_HOST = "127.0.0.1"
    MYSQL_PORT = 3306
    MYSQL_USER = "root"
    MYSQL_PASSWORD = "123456"          # ← 改成你自己的密码
    MYSQL_DB = os.environ.get("TEXTILE_DB", "textile_wms")
    MYSQL_CHARSET = "utf8mb4"

    # 分页默认每页条数
    PAGE_SIZE = 10
