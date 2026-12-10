"""本机私有配置模板。

用法：复制本文件为 config_local.py，填入自己的数据库口令与会话密钥。
config_local.py 已在 .gitignore 中，不会被提交到仓库。
"""


class LocalConfig:
    # Flask 会话密钥，随便一串长随机字符串即可
    SECRET_KEY = "把这里换成一串随机字符串"

    # 本机 MySQL
    MYSQL_HOST = "127.0.0.1"
    MYSQL_PORT = 3306
    MYSQL_USER = "root"
    MYSQL_PASSWORD = "你的 MySQL root 口令"
    MYSQL_DB = "textile_wms"

    # 基础数据校验规则（可选：按企业实际规范覆盖）
    LOCATION_CODE_PATTERN = r"^(?:[A-Z]-\d{2}-\d{2}|WH\d{2}-[A-Z]\d{2}-\d{2})$"
    LOCATION_CODE_HINT = "A-01-01或WH01-A01-01"
    MATERIAL_NAME_PATTERN = r"^[^·\s]+·[^·\s]+·[^·\s]+$"
    MATERIAL_NAME_HINT = "品类·规格·颜色，例如纱线·JC40S·本白"

    # 分页每页条数
    PAGE_SIZE = 10
