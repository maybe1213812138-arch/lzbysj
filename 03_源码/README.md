# 纺织企业仓储管理系统 —— 源码骨架说明

## 一、技术栈

| 层 | 技术 |
|---|---|
| 后端 | Python 3.10+ / Flask 3 |
| 数据库 | MySQL 8.0（PyMySQL 驱动 + 原生 SQL） |
| 前端 | Jinja2 模板 + 原生 HTML/CSS（不依赖 CDN，离线可跑） |
| 权限 | Session + PBKDF2 密码哈希 + 角色装饰器 |

> 选原生 SQL 而不是 ORM 的原因：库存增减要走事务，SQL 写得直观，答辩时能手写、能讲清每一条语句在做什么。

## 二、目录结构

```
03_源码/
├── app.py                 # 应用入口，注册蓝图
├── config.py              # 数据库/密钥配置（先改这里的密码）
├── db.py                  # 数据库连接与事务封装
├── auth.py                # 密码哈希 + login_required / role_required
├── requirements.txt
├── blueprints/
│   ├── auth_bp.py         # 登录、退出、改密码
│   ├── material_bp.py     # 物料增删查改
│   ├── inbound_bp.py      # 入库单 + 审核事务（核心）
│   ├── outbound_bp.py     # 出库单 + 审核扣减（含库存校验、批次质检校验）
│   └── inventory_bp.py    # 库存查询、安全库存预警、批次追溯
└── templates/
    ├── base.html          # 公共框架与导航
    ├── login.html
    ├── material_list.html
    ├── inbound_list.html
    ├── inbound_create.html
    ├── outbound_list.html
    ├── outbound_create.html
    ├── inventory_list.html
    ├── trace.html
└── tests/
    └── test_outbound.py   # 出库模块 6 条单元测试（假库，不依赖 MySQL）
```

## 三、跑起来的步骤

**1. 建库建表**

用 Navicat / MySQL 命令行执行 `02_数据库/schema.sql`：

```bash
mysql -u root -p < schema.sql
```

**2. 安装依赖**

```bash
cd 03_源码
pip install -r requirements.txt
```

**3. 改配置**

打开 `config.py`，把 `MYSQL_PASSWORD` 改成你本机 MySQL 的密码。

**4. 启动**

```bash
python app.py
```

浏览器访问 `http://127.0.0.1:5000`

**5. 登录**

| 账号 | 密码 | 角色 | 可做操作 |
|---|---|---|---|
| admin | admin123 | 管理员 | 全部 |
| keeper | keeper123 | 仓管员 | 物料、入库、库存 |
| qc | qc123 | 质检员 | 只能查看 |

## 四、已实现的演示链路（答辩可走一遍）

1. 用 keeper 登录 → 物料管理看到 5 条预置物料
2. 新建入库单（选物料+库位+填批次号+数量）→ 保存为草稿
3. 点"审核" → 事务执行：建批次、加库存、单据置为已审核
4. 到"库存查询"看库存明细、按物料汇总、预警列表
5. 到"批次追溯"输入刚才的批次号 → 看到反向来源（入库单）与正向去向
6. 出库：新建出库单（从"现存 > 0"的库存条目里选）→ 保存草稿 → 点"审核" → 校验库存余量与批次质检状态后扣减库存
7. 出库单元测试不依赖 MySQL：`python -m pytest tests -q`（6 条，覆盖正常扣减 / 库存不足 / 批次未质检 / 重复审核 / 数量非法 / 草稿写入）

## 五、还没做、需要你继续补的模块

按同样的"蓝图 + 模板"套路复制即可：

| 待补模块 | 参考哪个文件 | 关键差异 |
|---|---|---|
| 库位管理 | material_bp.py | 字段更少，最简单 |
| 调拨管理 | inbound_bp.py | 一次操作两张库存记录：调出减、调入加 |
| 盘点管理 | inbound_bp.py | 审核时按差异量调库存，生成盘盈/盘亏 |
| 质检管理 | — | 新增：qc 角色把 batch.qc_status 改为合格/不合格 |
| 统计报表 | — | 收发存汇总、库位分布、周转率 |
| 用户管理 | material_bp.py | 新增用户、重置密码、角色分配 |

## 六、写论文时的对应关系

| 论文章节 | 对应代码 |
|---|---|
| 5.1 开发环境与项目结构 | 本文件第一、二节 |
| 5.2 登录与权限实现 | auth_bp.py、auth.py |
| 5.3 物料管理实现 | material_bp.py |
| 5.4 入库单据与库存事务 | inbound_bp.py 的 approve_inbound 函数 |
| 5.5 出库单据与库存扣减 | outbound_bp.py 的 approve_outbound 函数（行锁 + 质检校验） |
| 5.6 库存查询与预警 | inventory_bp.py 的 list_inventory 函数 |
| 5.7 批次追溯 | inventory_bp.py 的 trace 函数 |

答辩被问"库存怎么保证不加错"，答这一句就够：**单据审核在一个数据库事务内完成，任何一条明细失败就整体回滚（`db.rollback()`），库存不会出现加一半的情况。**
