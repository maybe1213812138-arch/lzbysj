# 纺织企业仓储管理系统

西安交通大学城市学院 2027 届毕业设计，计算机科学与技术专业，李臻（23001047），指导教师王锋。

## 目录

- `02_数据库/schema.sql`：14 张表的建表脚本
- `03_源码/`：Flask 应用（蓝图 + 模板 + 测试）
- `01_文档/`：需求、数据库设计说明等过程文档

## 快速开始

```bash
mysql -u root -p < 02_数据库/schema.sql
cd 03_源码
pip install -r requirements.txt
# 修改 config.py 中的数据库密码
python scripts/seed_data.py     # 生成模拟数据集
python app.py                   # http://127.0.0.1:5000
```

## 测试与实测

```bash
cd 03_源码
python -m pytest tests -q              # 单元测试
python scripts/benchmark.py            # 6 项指标实测
```
