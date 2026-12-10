"""
全局配置。

敏感项（数据库口令、会话密钥）一律从环境变量或本地文件读取，不写入仓库。
本机开发时把 config_local.example.py 复制为 config_local.py 并填自己的口令；
config_local.py 已在 .gitignore 中，不会被提交。
"""

import os
import secrets


class Config:
    # Flask 会话密钥：优先环境变量，其次 config_local.py，最后退化为每次启动随机
    SECRET_KEY = os.environ.get("TEXTILE_SECRET_KEY", "")

    # MySQL 连接参数：全部可由环境变量覆盖
    MYSQL_HOST = os.environ.get("TEXTILE_DB_HOST", "127.0.0.1")
    MYSQL_PORT = int(os.environ.get("TEXTILE_DB_PORT", "3306"))
    MYSQL_USER = os.environ.get("TEXTILE_DB_USER", "root")
    MYSQL_PASSWORD = os.environ.get("TEXTILE_DB_PASSWORD", "")
    MYSQL_DB = os.environ.get("TEXTILE_DB", "textile_wms")
    MYSQL_CHARSET = "utf8mb4"

    # 基础数据校验规则：可在config_local.py中按企业规范覆盖
    LOCATION_CODE_PATTERN = r"^(?:[A-Z]-\d{2}-\d{2}|WH\d{2}-[A-Z]\d{2}-\d{2})$"
    LOCATION_CODE_HINT = "A-01-01或WH01-A01-01"
    MATERIAL_NAME_PATTERN = r"^[^·\s]+·[^·\s]+·[^·\s]+$"
    MATERIAL_NAME_HINT = "品类·规格·颜色，例如纱线·JC40S·本白"

    # 分页默认每页条数
    PAGE_SIZE = 10


# 本地私有配置：存在则覆盖上面的默认值（文件不入库）
try:
    from config_local import LocalConfig  # type: ignore

    for _name in dir(LocalConfig):
        if not _name.startswith("_"):
            setattr(Config, _name, getattr(LocalConfig, _name))
except ImportError:
    pass

# 三者都没给密钥时，退化为进程内随机值：本地能跑通，重启会掉登录态
if not Config.SECRET_KEY:
    Config.SECRET_KEY = secrets.token_hex(16)
