# 纺织企业仓储管理系统

西安交通大学城市学院 2027 届毕业设计，计算机科学与技术专业，李臻（23001047），指导教师王锋。

技术栈：Flask + Jinja2 + MySQL 8.0（自建 B/S 全栈），前端服务端渲染，无外部 CDN。

## 目录

- `01_文档/`：开题报告、文献综述、外文翻译、详细提纲、数据库设计说明
- `02_数据库/`：`schema.sql`（14 张表）、30 条测试记录、性能实测报告
- `03_源码/`：Flask 应用（蓝图 + 模板 + 测试 + 脚本）

## 快速开始

```bash
mysql -u root -p < 02_数据库/schema.sql
cd 03_源码
pip install -r requirements.txt
cp config_local.example.py config_local.py   # 填入本机 MySQL 口令
python scripts/seed_data.py                  # 生成 50 种物料 / 200 条流水 / 30 条测试记录
python app.py                                # http://127.0.0.1:5000
```

配置项全部可通过环境变量覆盖（`TEXTILE_DB`、`TEXTILE_DB_PASSWORD`、`TEXTILE_SECRET_KEY` 等），
本机口令写在 `config_local.py` 中，该文件已在 `.gitignore` 内，不会提交。

## 测试与实测

```bash
cd 03_源码
python -m pytest tests -q            # 18 条单元测试（出库 6 / 负库存 10 / 入库 2）
python scripts/benchmark.py          # 六条量化指标实测，结果写入 02_数据库/
```

大数据集复测（500 种物料 / 5000 条流水）：

```bash
python scripts/init_bench_db.py --db textile_wms_bench
set TEXTILE_DB=textile_wms_bench
python scripts/seed_data.py --materials 500 --flows 5000 --no-cases
python scripts/benchmark.py --db textile_wms_bench
```

## 实测结果摘要

| 指标 | 常规规模 | 500 物料 / 5000 流水 | 任务书阈值 |
| --- | --- | --- | --- |
| 库存查询页耗时 | 均 27ms，P95 43ms | 均 79ms，P95 97ms | ≤500ms / ≤2s |
| 库存与流水净和不一致 | 0 条 | 0 条 | 0 条 |
| 提交到库存更新 | 均 38ms | 均 47ms | ≤1s |
| 负库存拦截率 | 10/10 | 10/10 | 100% |

## 功能进度

已完成：登录与三角色权限、物料管理（新增/列表/启停）、入库审核（建批次、加库存）、
出库审核（行锁 + 负库存 + 质检状态 + 数量上下限）、库存查询与安全库存预警、批次双向追溯、
统计报表（收发存汇总 / 库位分布 / 库存周转率，支持 CSV 导出）。

待补：库位维护、物料编辑、调拨、盘点、质检界面、waitress 部署。

## 仓库

https://github.com/maybe1213812138-arch/lzbysj
