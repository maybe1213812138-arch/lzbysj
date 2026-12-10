# 纺织企业仓储管理系统

课题：纺织企业仓储管理系统设计与实现
技术栈：Flask3、Jinja2、MySQL8.0、PyMySQL原生SQL、pytest、Waitress。

## 一、已实现功能

| 模块 | 功能 |
|---|---|
| 登录与权限 | Session、PBKDF2加盐哈希、管理员/仓管员/质检员角色隔离、改密 |
| 物料管理 | 查询、新增、编辑、启停、编码唯一、可配置“品类·规格·颜色”命名校验 |
| 库位管理 | 查询、新增、编辑、启停、三段式编码、有库存禁止停用 |
| 入库管理 | 草稿→审核，事务内建批次并增加库存 |
| 出库管理 | 行锁、负库存拦截、批次质检校验、数量上下限 |
| 调拨管理 | 调出扣减与调入增加在同一事务完成，企业总库存不变 |
| 盘点管理 | 库位账面快照、实盘录入、盘盈盘亏、过期快照拒绝审核 |
| 质检管理 | 合格/不合格判定，记录质检人、时间和操作日志 |
| 库存与追溯 | 库存汇总、安全库存预警、批次正反向追溯 |
| 统计报表 | 收发存、近7日出入库趋势、库位分布、周转率、CSV导出 |
| 用户管理 | 新增用户、角色分配、临时密码重置、启停与管理员保护 |
| 部署 | Waitress生产入口、Nginx反向代理示例、部署检查清单 |

## 二、目录结构

```text
03_源码/
├── app.py                    # Flask应用工厂与蓝图注册
├── run_production.py         # Waitress生产入口
├── config.py                 # 公共配置与可配置校验规则
├── config_local.example.py   # 私有配置模板
├── db.py                     # PyMySQL连接与事务封装
├── auth.py                   # 密码哈希与权限装饰器
├── blueprints/              # 各业务蓝图
├── templates/               # Jinja2页面
├── tests/                   # 单元测试，使用假库，不修改真实数据
├── scripts/                 # 种子数据、压测、真实MySQL验收与账号脚本
├── deploy/nginx.conf.example
└── docs/                    # 流程图、部署架构、接口与部署说明
```

数据库建表脚本位于`02_数据库/schema.sql`，共14张表；E-R图位于`01_文档/数据库ER图.png`。

## 三、开发运行

1. 用MySQL8.0执行`02_数据库/schema.sql`。
2. 在`03_源码`目录安装依赖：

   ```powershell
   python -m pip install -r requirements.txt
   ```

3. 复制`config_local.example.py`为`config_local.py`，填写本机MySQL口令和固定随机`SECRET_KEY`。该文件不提交Git。
4. 启动开发服务器：

   ```powershell
   python app.py
   ```

5. 浏览器访问`http://127.0.0.1:5000/login`。

演示账号以`schema.sql`底部注释为准：admin/admin123、keeper/keeper123、qc/qc123。首次演示后可通过用户管理或改密功能更换。

## 四、生产运行

```powershell
python run_production.py
```

默认通过Waitress监听`127.0.0.1:8000`。Nginx合并`deploy/nginx.conf.example`中的`server`块后，将80端口请求反向代理到Waitress。详细步骤见`docs/部署说明.md`，不要将示例片段覆盖为完整Nginx配置。

## 五、测试与验收

安装测试依赖并运行：

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest tests -q
```

当前全量测试124条，覆盖出入库事务、负库存、库位与物料校验、库存库位筛选、出入库流水组合筛选、调拨库存守恒、盘点快照、质检权限、用户保护、报表和生产入口。单元与路由测试使用内存假库，不连接或修改真实MySQL。

真实MySQL验收脚本会重建独立验收库并逐条回填`02_数据库/测试记录_30条.csv`，严禁指向业务库。数据库口令只从环境变量读取：

```powershell
$env:TEXTILE_ACCEPTANCE_HOST='127.0.0.1'
$env:TEXTILE_ACCEPTANCE_PORT='3306'
$env:TEXTILE_ACCEPTANCE_USER='root'
$env:TEXTILE_ACCEPTANCE_PASSWORD='本机验收账号口令'
python scripts/mysql_acceptance.py --recreate
```

脚本仅接受`textile_wms_acceptance`或其小写后缀作为库名。2026-12-10已在独立MySQL8.0实例完成30/30条真实验收，覆盖库存查询、预警、出入库审核与回滚、权限、批次追溯及编码唯一性。

真实启动验收：Waitress启动后访问`http://127.0.0.1:8000/login`，HTTP200且显示登录页即表示应用进程正常；业务验收还需MySQL可用。

## 六、设计与答辩资料

- `docs/接口说明.md`：按实际Flask路由整理的页面接口、角色与库存影响。
- `docs/部署说明.md`：Waitress与Nginx上线步骤。
- `docs/*流程图.png`：库位、物料、调拨、盘点、质检、用户和基础数据校验流程。
- `docs/生产部署架构图.png`：浏览器→Nginx→Waitress→Flask→MySQL。
- `01_文档/数据库ER图.png`：14张表的分区E-R图。

核心事务口径：单据仅在审核时改变库存，任一明细失败即整体回滚；出库、调拨与盘点通过`FOR UPDATE`行锁防止并发覆盖。
