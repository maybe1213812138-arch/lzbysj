-- ============================================================
-- 纺织企业仓储管理系统 数据库建表脚本
-- 数据库：MySQL 8.0+
-- 字符集：utf8mb4
-- 说明：共 14 张表，覆盖 用户权限 / 物料 / 库位 / 批次 / 库存 /
--       入库 / 出库 / 调拨 / 盘点 / 操作日志
-- ============================================================

DROP DATABASE IF EXISTS textile_wms;
CREATE DATABASE textile_wms DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
USE textile_wms;

-- ------------------------------------------------------------
-- 1. 用户表：三种角色 —— admin(管理员) / keeper(仓管员) / qc(质检员)
-- ------------------------------------------------------------
CREATE TABLE sys_user (
    id            BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    username      VARCHAR(50)  NOT NULL                COMMENT '登录账号',
    password_hash VARCHAR(128) NOT NULL                COMMENT '密码（加盐哈希存储）',
    real_name     VARCHAR(50)  NOT NULL                COMMENT '真实姓名',
    role          VARCHAR(20)  NOT NULL DEFAULT 'keeper' COMMENT '角色：admin/keeper/qc',
    phone         VARCHAR(20)  DEFAULT NULL            COMMENT '联系电话',
    status        TINYINT      NOT NULL DEFAULT 1      COMMENT '状态：1启用 0停用',
    created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_username (username)
) ENGINE=InnoDB COMMENT='系统用户表';

-- ------------------------------------------------------------
-- 2. 物料表：纱线 / 坯布 / 成品布
--    安全库存用于预警，batch_managed 标记是否按批次管理
-- ------------------------------------------------------------
CREATE TABLE material (
    id            BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键',
    code          VARCHAR(30)   NOT NULL                COMMENT '物料编码',
    name          VARCHAR(100)  NOT NULL                COMMENT '物料名称',
    category      VARCHAR(20)   NOT NULL                COMMENT '类别：yarn纱线/fabric坯布/finished成品布',
    spec          VARCHAR(100)  DEFAULT NULL            COMMENT '规格型号',
    unit          VARCHAR(10)   NOT NULL DEFAULT 'kg'   COMMENT '计量单位',
    safety_stock  DECIMAL(12,2) NOT NULL DEFAULT 0      COMMENT '安全库存下限',
    batch_managed TINYINT       NOT NULL DEFAULT 1      COMMENT '是否批次管理：1是 0否',
    status        TINYINT       NOT NULL DEFAULT 1      COMMENT '状态：1启用 0停用',
    remark        VARCHAR(255)  DEFAULT NULL            COMMENT '备注',
    created_at    DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    updated_at    DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_code (code),
    KEY idx_category (category)
) ENGINE=InnoDB COMMENT='物料主数据表';

-- ------------------------------------------------------------
-- 3. 库位表
-- ------------------------------------------------------------
CREATE TABLE warehouse_location (
    id         BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    code       VARCHAR(30)  NOT NULL                COMMENT '库位编码，如 A-01-01',
    name       VARCHAR(50)  NOT NULL                COMMENT '库位名称',
    area       VARCHAR(50)  DEFAULT NULL            COMMENT '所属区域',
    capacity   DECIMAL(12,2) DEFAULT NULL           COMMENT '容量上限（可空）',
    status     TINYINT      NOT NULL DEFAULT 1      COMMENT '状态：1可用 0停用',
    remark     VARCHAR(255) DEFAULT NULL            COMMENT '备注',
    created_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_loc_code (code),
    KEY idx_area (area)
) ENGINE=InnoDB COMMENT='库位表';

-- ------------------------------------------------------------
-- 4. 批次表：批次追溯的核心载体
--    一次入库一个批次号，质检合格后才允许出库
-- ------------------------------------------------------------
CREATE TABLE batch (
    id           BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    material_id  BIGINT       NOT NULL                COMMENT '物料ID',
    batch_no     VARCHAR(50)  NOT NULL                COMMENT '批次号',
    supplier     VARCHAR(100) DEFAULT NULL            COMMENT '供应商',
    produce_date DATE         DEFAULT NULL            COMMENT '生产日期',
    in_date      DATE         NOT NULL                COMMENT '首次入库日期',
    qc_status    VARCHAR(20)  NOT NULL DEFAULT 'pending' COMMENT '质检状态：pending待检/qualified合格/unqualified不合格',
    qc_user_id   BIGINT       DEFAULT NULL            COMMENT '质检人ID',
    qc_time      DATETIME     DEFAULT NULL            COMMENT '质检时间',
    remark       VARCHAR(255) DEFAULT NULL            COMMENT '备注',
    PRIMARY KEY (id),
    UNIQUE KEY uk_material_batch (material_id, batch_no),
    KEY idx_qc_status (qc_status),
    CONSTRAINT fk_batch_material FOREIGN KEY (material_id) REFERENCES material (id)
) ENGINE=InnoDB COMMENT='物料批次表';

-- ------------------------------------------------------------
-- 5. 库存表：物料 + 库位 + 批次 三维唯一
--    qty 现存量 / locked_qty 锁定量（已下单未出库部分）
-- ------------------------------------------------------------
CREATE TABLE inventory (
    id          BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键',
    material_id BIGINT        NOT NULL                COMMENT '物料ID',
    location_id BIGINT        NOT NULL                COMMENT '库位ID',
    batch_id    BIGINT        DEFAULT NULL            COMMENT '批次ID（不按批次管理的物料可为空）',
    qty         DECIMAL(14,3) NOT NULL DEFAULT 0      COMMENT '现存数量',
    locked_qty  DECIMAL(14,3) NOT NULL DEFAULT 0      COMMENT '锁定数量',
    updated_at  DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_mat_loc_batch (material_id, location_id, batch_id),
    KEY idx_material (material_id),
    KEY idx_location (location_id),
    CONSTRAINT fk_inv_material FOREIGN KEY (material_id) REFERENCES material (id),
    CONSTRAINT fk_inv_location FOREIGN KEY (location_id) REFERENCES warehouse_location (id),
    CONSTRAINT fk_inv_batch FOREIGN KEY (batch_id) REFERENCES batch (id)
) ENGINE=InnoDB COMMENT='库存表';

-- ------------------------------------------------------------
-- 6. 入库单头表：采购入库 / 退料入库 / 调拨入库
--    status: draft草稿 -> approved已审核(才动库存) / cancelled作废
-- ------------------------------------------------------------
CREATE TABLE inbound_order (
    id          BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    order_no    VARCHAR(32)  NOT NULL                COMMENT '单据号',
    type        VARCHAR(20)  NOT NULL                COMMENT '类型：purchase采购/return退料/adjust盘盈',
    supplier    VARCHAR(100) DEFAULT NULL            COMMENT '供应商',
    status      VARCHAR(20)  NOT NULL DEFAULT 'draft' COMMENT '状态：draft/approved/cancelled',
    keeper_id   BIGINT       DEFAULT NULL            COMMENT '经办人ID',
    approver_id BIGINT       DEFAULT NULL            COMMENT '审核人ID',
    approve_time DATETIME    DEFAULT NULL            COMMENT '审核时间',
    remark      VARCHAR(255) DEFAULT NULL            COMMENT '备注',
    created_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_in_no (order_no),
    KEY idx_in_status (status),
    KEY idx_in_time (created_at)
) ENGINE=InnoDB COMMENT='入库单头表';

CREATE TABLE inbound_item (
    id          BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键',
    order_id    BIGINT        NOT NULL                COMMENT '入库单ID',
    material_id BIGINT        NOT NULL                COMMENT '物料ID',
    location_id BIGINT        NOT NULL                COMMENT '目标库位ID',
    batch_no    VARCHAR(50)   DEFAULT NULL            COMMENT '批次号',
    qty         DECIMAL(14,3) NOT NULL                COMMENT '入库数量',
    price       DECIMAL(12,2) DEFAULT NULL            COMMENT '单价（可空）',
    remark      VARCHAR(255)  DEFAULT NULL            COMMENT '备注',
    PRIMARY KEY (id),
    KEY idx_in_item_order (order_id),
    KEY idx_in_item_material (material_id),
    CONSTRAINT fk_in_item_order FOREIGN KEY (order_id) REFERENCES inbound_order (id) ON DELETE CASCADE,
    CONSTRAINT fk_in_item_material FOREIGN KEY (material_id) REFERENCES material (id),
    CONSTRAINT fk_in_item_location FOREIGN KEY (location_id) REFERENCES warehouse_location (id)
) ENGINE=InnoDB COMMENT='入库单明细表';

-- ------------------------------------------------------------
-- 7. 出库单头表：销售出库 / 领料出库 / 报损
-- ------------------------------------------------------------
CREATE TABLE outbound_order (
    id          BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    order_no    VARCHAR(32)  NOT NULL                COMMENT '单据号',
    type        VARCHAR(20)  NOT NULL                COMMENT '类型：sale销售/issue领料/loss报损',
    receiver    VARCHAR(50)  DEFAULT NULL            COMMENT '领用人/客户',
    status      VARCHAR(20)  NOT NULL DEFAULT 'draft' COMMENT '状态：draft/approved/cancelled',
    keeper_id   BIGINT       DEFAULT NULL            COMMENT '经办人ID',
    approver_id BIGINT       DEFAULT NULL            COMMENT '审核人ID',
    approve_time DATETIME    DEFAULT NULL            COMMENT '审核时间',
    remark      VARCHAR(255) DEFAULT NULL            COMMENT '备注',
    created_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_out_no (order_no),
    KEY idx_out_status (status),
    KEY idx_out_time (created_at)
) ENGINE=InnoDB COMMENT='出库单头表';

CREATE TABLE outbound_item (
    id          BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键',
    order_id    BIGINT        NOT NULL                COMMENT '出库单ID',
    material_id BIGINT        NOT NULL                COMMENT '物料ID',
    location_id BIGINT        NOT NULL                COMMENT '来源库位ID',
    batch_id    BIGINT        DEFAULT NULL            COMMENT '批次ID',
    qty         DECIMAL(14,3) NOT NULL                COMMENT '出库数量',
    remark      VARCHAR(255)  DEFAULT NULL            COMMENT '备注',
    PRIMARY KEY (id),
    KEY idx_out_item_order (order_id),
    KEY idx_out_item_material (material_id),
    CONSTRAINT fk_out_item_order FOREIGN KEY (order_id) REFERENCES outbound_order (id) ON DELETE CASCADE,
    CONSTRAINT fk_out_item_material FOREIGN KEY (material_id) REFERENCES material (id),
    CONSTRAINT fk_out_item_location FOREIGN KEY (location_id) REFERENCES warehouse_location (id),
    CONSTRAINT fk_out_item_batch FOREIGN KEY (batch_id) REFERENCES batch (id)
) ENGINE=InnoDB COMMENT='出库单明细表';

-- ------------------------------------------------------------
-- 8. 调拨单：库位之间移库，不改变企业总库存
-- ------------------------------------------------------------
CREATE TABLE transfer_order (
    id             BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    order_no       VARCHAR(32)  NOT NULL                COMMENT '单据号',
    from_location_id BIGINT     NOT NULL                COMMENT '调出库位ID',
    to_location_id BIGINT       NOT NULL                COMMENT '调入库位ID',
    status         VARCHAR(20)  NOT NULL DEFAULT 'draft' COMMENT '状态：draft/approved/cancelled',
    keeper_id      BIGINT       DEFAULT NULL            COMMENT '经办人ID',
    approver_id    BIGINT       DEFAULT NULL            COMMENT '审核人ID',
    approve_time   DATETIME     DEFAULT NULL            COMMENT '审核时间',
    remark         VARCHAR(255) DEFAULT NULL            COMMENT '备注',
    created_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_tf_no (order_no),
    KEY idx_tf_status (status),
    CONSTRAINT fk_tf_from FOREIGN KEY (from_location_id) REFERENCES warehouse_location (id),
    CONSTRAINT fk_tf_to FOREIGN KEY (to_location_id) REFERENCES warehouse_location (id)
) ENGINE=InnoDB COMMENT='调拨单头表';

CREATE TABLE transfer_item (
    id          BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键',
    order_id    BIGINT        NOT NULL                COMMENT '调拨单ID',
    material_id BIGINT        NOT NULL                COMMENT '物料ID',
    batch_id    BIGINT        DEFAULT NULL            COMMENT '批次ID',
    qty         DECIMAL(14,3) NOT NULL                COMMENT '调拨数量',
    PRIMARY KEY (id),
    KEY idx_tf_item_order (order_id),
    CONSTRAINT fk_tf_item_order FOREIGN KEY (order_id) REFERENCES transfer_order (id) ON DELETE CASCADE,
    CONSTRAINT fk_tf_item_material FOREIGN KEY (material_id) REFERENCES material (id),
    CONSTRAINT fk_tf_item_batch FOREIGN KEY (batch_id) REFERENCES batch (id)
) ENGINE=InnoDB COMMENT='调拨单明细表';

-- ------------------------------------------------------------
-- 9. 盘点单：账面量 vs 实盘量，差异量作为盘盈盘亏依据
-- ------------------------------------------------------------
CREATE TABLE stock_check_order (
    id          BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    order_no    VARCHAR(32)  NOT NULL                COMMENT '单据号',
    location_id BIGINT       NOT NULL                COMMENT '盘点库位ID',
    status      VARCHAR(20)  NOT NULL DEFAULT 'draft' COMMENT '状态：draft/approved/cancelled',
    keeper_id   BIGINT       DEFAULT NULL            COMMENT '盘点人ID',
    approver_id BIGINT       DEFAULT NULL            COMMENT '审核人ID',
    approve_time DATETIME    DEFAULT NULL            COMMENT '审核时间',
    remark      VARCHAR(255) DEFAULT NULL            COMMENT '备注',
    created_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_ck_no (order_no),
    KEY idx_ck_status (status),
    CONSTRAINT fk_ck_location FOREIGN KEY (location_id) REFERENCES warehouse_location (id)
) ENGINE=InnoDB COMMENT='盘点单头表';

CREATE TABLE stock_check_item (
    id          BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键',
    order_id    BIGINT        NOT NULL                COMMENT '盘点单ID',
    material_id BIGINT        NOT NULL                COMMENT '物料ID',
    batch_id    BIGINT        DEFAULT NULL            COMMENT '批次ID',
    book_qty    DECIMAL(14,3) NOT NULL DEFAULT 0      COMMENT '账面数量',
    actual_qty  DECIMAL(14,3) NOT NULL DEFAULT 0      COMMENT '实盘数量',
    diff_qty    DECIMAL(14,3) GENERATED ALWAYS AS (actual_qty - book_qty) STORED COMMENT '差异数量（正为盘盈，负为盘亏）',
    PRIMARY KEY (id),
    KEY idx_ck_item_order (order_id),
    CONSTRAINT fk_ck_item_order FOREIGN KEY (order_id) REFERENCES stock_check_order (id) ON DELETE CASCADE,
    CONSTRAINT fk_ck_item_material FOREIGN KEY (material_id) REFERENCES material (id),
    CONSTRAINT fk_ck_item_batch FOREIGN KEY (batch_id) REFERENCES batch (id)
) ENGINE=InnoDB COMMENT='盘点单明细表';

-- ------------------------------------------------------------
-- 10. 操作日志表：登录、增删改、单据审核全部留痕
-- ------------------------------------------------------------
CREATE TABLE operation_log (
    id         BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    user_id    BIGINT       DEFAULT NULL            COMMENT '操作人ID',
    module     VARCHAR(50)  NOT NULL                COMMENT '模块名，如 material/inbound',
    action     VARCHAR(50)  NOT NULL                COMMENT '动作，如 create/update/approve',
    target     VARCHAR(100) DEFAULT NULL            COMMENT '操作对象（单号或ID）',
    detail     TEXT         DEFAULT NULL            COMMENT '详细内容',
    ip         VARCHAR(50)  DEFAULT NULL            COMMENT '客户端IP',
    created_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '操作时间',
    PRIMARY KEY (id),
    KEY idx_log_user (user_id),
    KEY idx_log_time (created_at)
) ENGINE=InnoDB COMMENT='操作日志表';

-- ============================================================
-- 初始化数据（演示用，可按需修改）
-- ============================================================

-- 演示账号密码：admin/admin123、keeper/keeper123、qc/qc123
-- 密码以 PBKDF2-HMAC-SHA256 加盐哈希存储，不可逆
INSERT INTO sys_user (username, password_hash, real_name, role, phone) VALUES
('admin',  'pbkdf2$120000$86d440abb0293e5c64835e5ada317159$6613c2785187dcffd38b5ff75e73078a7212295276d7edae5111ef37b71ddac4', '系统管理员', 'admin',  '13800000001'),
('keeper', 'pbkdf2$120000$6308d6d80cbe597323fc0cd2f46c55cf$b2f3221915ffe12825bfe6372100a89d5cf99e5e8ab14784f1d759bb3ef451ac', '张仓管',     'keeper', '13800000002'),
('qc',     'pbkdf2$120000$bdc9b6d680e3c37bc446cef86c4898c8$d29fa13d9ce20527181cfd42083253de7f5a990fb8b6c28deb25e5640a3fecb5', '李质检',     'qc',     '13800000003');

INSERT INTO warehouse_location (code, name, area, capacity) VALUES
('A-01-01', 'A区01排01位', 'A区', 500),
('A-01-02', 'A区01排02位', 'A区', 500),
('B-01-01', 'B区01排01位', 'B区', 800),
('C-01-01', 'C区01排01位', 'C区', 1000);

INSERT INTO material (code, name, category, spec, unit, safety_stock, batch_managed) VALUES
('YL-001', '纯棉精梳纱 32支', 'yarn',     'JC32S', 'kg', 200, 1),
('YL-002', '涤纶纱 45支',     'yarn',     'T45S',  'kg', 150, 1),
('PB-001', '纯棉坯布 108*56',  'fabric',   'C108',  'm',  300, 1),
('PB-002', '涤棉坯布 63*40',   'fabric',   'T63',   'm',  200, 1),
('CP-001', '漂白成品布 幅宽1.6m','finished','B160',  'm',  100, 1);
