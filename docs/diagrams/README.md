# 禾序 ERP 流程图

下方保留 609e503 审查时的 13 张图。图 08 的虚线与图 12 为当时的规划，图 10、11 为缺陷复现。图 09 仅表达业务关系，建表以源码为准。

- [00 业务模块总流程图](00%20%E4%B8%9A%E5%8A%A1%E6%A8%A1%E5%9D%97%E6%80%BB%E6%B5%81%E7%A8%8B%E5%9B%BE.mmd)
- [01 ERP 整体系统架构](01%20ERP%20%E6%95%B4%E4%BD%93%E7%B3%BB%E7%BB%9F%E6%9E%B6%E6%9E%84.mmd)
- [02 功能模块全景图](02%20%E5%8A%9F%E8%83%BD%E6%A8%A1%E5%9D%97%E5%85%A8%E6%99%AF%E5%9B%BE.mmd)
- [03 从商品到资金结算的完整流程](03%20%E4%BB%8E%E5%95%86%E5%93%81%E5%88%B0%E8%B5%84%E9%87%91%E7%BB%93%E7%AE%97%E7%9A%84%E5%AE%8C%E6%95%B4%E6%B5%81%E7%A8%8B.mmd)
- [04 分销业务示例：销售、退款与结算](04%20%E5%88%86%E9%94%80%E4%B8%9A%E5%8A%A1%E7%A4%BA%E4%BE%8B%EF%BC%9A%E9%94%80%E5%94%AE%E3%80%81%E9%80%80%E6%AC%BE%E4%B8%8E%E7%BB%93%E7%AE%97.mmd)
- [05 广告消耗、钱包、返点和垫款](05%20%E5%B9%BF%E5%91%8A%E6%B6%88%E8%80%97%E3%80%81%E9%92%B1%E5%8C%85%E3%80%81%E8%BF%94%E7%82%B9%E5%92%8C%E5%9E%AB%E6%AC%BE.mmd)
- [06 客户预存资金流动](06%20%E5%AE%A2%E6%88%B7%E9%A2%84%E5%AD%98%E8%B5%84%E9%87%91%E6%B5%81%E5%8A%A8.mmd)
- [07 飞书数据输入、机器人交互、日报输出](07%20%E9%A3%9E%E4%B9%A6%E6%95%B0%E6%8D%AE%E8%BE%93%E5%85%A5%E3%80%81%E6%9C%BA%E5%99%A8%E4%BA%BA%E4%BA%A4%E4%BA%92%E3%80%81%E6%97%A5%E6%8A%A5%E8%BE%93%E5%87%BA.mmd)
- [08 当前权限架构与未来客户门户](08%20%E5%BD%93%E5%89%8D%E6%9D%83%E9%99%90%E6%9E%B6%E6%9E%84%E4%B8%8E%E6%9C%AA%E6%9D%A5%E5%AE%A2%E6%88%B7%E9%97%A8%E6%88%B7.mmd)
- [09 核心数据库关系图](09%20%E6%A0%B8%E5%BF%83%E6%95%B0%E6%8D%AE%E5%BA%93%E5%85%B3%E7%B3%BB%E5%9B%BE.mmd)
- [10 Bug 1 广告日报客户余额计算错误](10%20Bug%201%20%E5%B9%BF%E5%91%8A%E6%97%A5%E6%8A%A5%E5%AE%A2%E6%88%B7%E4%BD%99%E9%A2%9D%E8%AE%A1%E7%AE%97%E9%94%99%E8%AF%AF.mmd)
- [11 Bug 2 导出订单时重复计算销售额](11%20Bug%202%20%E5%AF%BC%E5%87%BA%E8%AE%A2%E5%8D%95%E6%97%B6%E9%87%8D%E5%A4%8D%E8%AE%A1%E7%AE%97%E9%94%80%E5%94%AE%E9%A2%9D.mmd)
- [12 建议的下一代生产架构](12%20%E5%BB%BA%E8%AE%AE%E7%9A%84%E4%B8%8B%E4%B8%80%E4%BB%A3%E7%94%9F%E4%BA%A7%E6%9E%B6%E6%9E%84.mmd)
- [13 场景驱动的用户验收测试与实战训练](13%20%E5%9C%BA%E6%99%AF%E9%A9%B1%E5%8A%A8%E7%9A%84%E7%94%A8%E6%88%B7%E9%AA%8C%E6%94%B6%E6%B5%8B%E8%AF%95%E4%B8%8E%E5%AE%9E%E6%88%98%E8%AE%AD%E7%BB%83.mmd)

## 00 业务模块总流程图

```mermaid
flowchart TB
  A["吉客云 · 巨量与千川 · 飞书表格 · 手工录入"] --> B["数据与任务 · 校验与去重"]
  B --> C["分销业务"]
  B --> D["广告业务"]
  C --> E["开团管理"]
  E --> F["订单明细"]
  E --> P["商品资料 · 海报"]
  F --> G["认领与配额"]
  G --> H["库存管理 · 出库与售后"]
  H --> I["应收应付"]
  I --> J["品牌原单对账"]
  D --> K["消耗与余额"]
  K --> L["返点核算"]
  D --> M["垫款回款"]
  N["客户预存"] --> M
  N --> I
  I & J & L & M --> O["经营总览与结算报表"]
  O --> Q["Excel · 飞书日报"]
  R["接口与岗位 · 授权与审计"] -.-> B
  R -.-> I
  R -.-> K
  classDef trade fill:#d1fae5,color:#064e3b,stroke:#059669
  classDef ad fill:#ede9fe,color:#4c1d95,stroke:#7c3aed
  classDef report fill:#dbeafe,color:#1e3a8a,stroke:#2563eb
  class C,E,F,G,H,I,J,P trade
  class D,K,L,M,N ad
  class B,O,Q,R report
```

## 01 ERP 整体系统架构

```mermaid
flowchart TB
    subgraph Users["用户与操作入口"]
        A["超级管理员"]
        B["运营人员"]
        C["财务人员"]
        D["AI 助手"]
    end

    subgraph Front["交互层"]
        E["ERP 网页工作台"]
        F["飞书机器人"]
        G["CLI 命令行"]
        H["Workbench MCP"]
    end

    subgraph API["服务层"]
        I["Python API Server"]
        J["身份认证与权限控制"]
        K["业务校验与审计"]
    end

    subgraph Business["核心业务层"]
        L["分销与订单"]
        M["广告与返点"]
        N["库存与履约"]
        O["财务与结算"]
        P["商品与素材"]
    end

    subgraph Data["数据与后台任务"]
        Q[("SQLite 数据库")]
        R["Worker 定时任务"]
        S["报表与通知"]
        T["备份与恢复"]
    end

    A & B & C --> E
    B & C --> F
    D --> G & H
    F --> G
    E & G & H --> I
    I --> J --> K
    K --> L & M & N & O & P
    L & M & N & O & P --> Q
    R <--> Q
    R --> S
    Q --> T

    style I fill:#2563eb,color:#fff
    style Q fill:#047857,color:#fff
    style R fill:#7c3aed,color:#fff
```

## 02 功能模块全景图

```mermaid
flowchart TB
    ERP["合旭 ERP"]

    ERP --> A["工作台"]
    ERP --> B["分销业务"]
    ERP --> C["广告业务"]
    ERP --> D["运营工具"]

    A --> A1["01 经营总览"]

    B --> B1["02 开团管理"]
    B --> B2["03 订单明细"]
    B --> B3["04 库存管理"]
    B --> B4["05 应收应付"]
    B --> B5["06 品牌原单对账"]
    B --> B6["07 认领与配额"]

    C --> C1["08 消耗与余额"]
    C --> C2["09 返点核算"]
    C --> C3["10 垫款回款"]
    C --> C4["11 客户预存"]

    D --> D1["12 商品资料"]
    D --> D2["13 数据与任务"]
    D --> D3["14 接口与岗位"]

    style ERP fill:#172554,color:#fff
    style A fill:#0369a1,color:#fff
    style B fill:#047857,color:#fff
    style C fill:#7c3aed,color:#fff
    style D fill:#b45309,color:#fff
```

## 03 从商品到资金结算的完整流程

```mermaid
flowchart TB
    A["品牌方提供商品"] --> B["商品资料库"]
    B --> C["运营创建团期"]
    C --> D["设置零售价、结算价、成本价"]
    D --> E["设置库存与配额"]

    E --> F["接收订单"]
    G["吉客云"] --> F
    H["飞书表格或 CSV"] --> F

    F --> I{"订单能否匹配"}
    I -->|否| J["待认领订单"]
    J --> K["运营人工认领"]
    K --> L["有效订单"]
    I -->|是| L

    L --> M["库存占用"]
    M --> N["发货出库"]
    N --> O{"是否发生售后"}

    O -->|是| P["退款与退货"]
    P --> Q["按实际退回数量入库"]
    O -->|否| R["计算净销售"]
    P --> R

    R --> S["客户应收"]
    R --> T["品牌应付"]

    S --> U["收款核销"]
    T --> V["付款核销"]
    W["品牌原始账单"] --> X["品牌原单对账"]
    T --> X

    U & V & X --> Y["经营报表"]

    style L fill:#047857,color:#fff
    style J fill:#d97706,color:#fff
    style S fill:#2563eb,color:#fff
    style T fill:#be123c,color:#fff
```

## 04 分销业务示例：销售、退款与结算

```mermaid
flowchart TB
    A["销售 10 件"] --> B["退款 2 件"]
    B --> C["净销售 8 件"]

    C --> D["零售额 792 元"]
    C --> E["客户结算额 560 元"]
    C --> F["品牌成本 400 元"]

    E --> G["已收 300 元"]
    G --> H["应收余额 260 元"]

    F --> I["已付 200 元"]
    I --> J["应付余额 200 元"]

    E --> K["交易毛利 160 元"]
    F --> K

    style H fill:#2563eb,color:#fff
    style J fill:#dc2626,color:#fff
    style K fill:#047857,color:#fff
```

## 05 广告消耗、钱包、返点和垫款

```mermaid
flowchart TB
    A["巨量引擎"]
    B["千川"]
    C["飞书业务表格"]

    A & B & C --> D["广告数据接入"]

    D --> E["广告账户"]
    E --> F["每日广告消耗"]
    E --> G["钱包余额"]

    F --> H["合格消耗"]
    H --> I["返点政策"]
    I --> J["阶梯返点计算"]
    J --> K["财务确认返点"]

    G --> L{"是否共享钱包"}
    L -->|是| M["客户余额分摊"]
    L -->|否| N["客户独立余额"]
    M & N --> O["客户可用余额"]

    F --> P["日均消耗"]
    P & O --> Q["预计可投天数"]
    Q --> R["余额不足预警"]

    S["公司垫款"] --> T["客户待回款"]
    U["客户预存"] --> V["资金分配"]
    V --> T
    V --> W["分销订单核销"]

    K & R & T --> X["广告经营日报"]

    style K fill:#047857,color:#fff
    style R fill:#dc2626,color:#fff
    style X fill:#2563eb,color:#fff
```

## 06 客户预存资金流动

```mermaid
flowchart TB
    A["客户预存 100,000 元"]
    A --> B["登记到账凭证"]
    B --> C["可分配余额 100,000 元"]

    C --> D["用于订单核销 30,000 元"]
    C --> E["用于偿还垫款 20,000 元"]
    C --> F["剩余余额 50,000 元"]

    D --> G{"是否分配错误"}
    G -->|正确| H["保留原核销"]
    G -->|错误| I["登记冲正凭证"]

    I --> J["恢复可分配余额"]
    J --> K["重新分配"]

    F --> L["客户申请退款"]
    L --> M["登记退款凭证"]

    H & K & M --> N["资金流水与审计记录"]

    style C fill:#047857,color:#fff
    style I fill:#d97706,color:#fff
    style N fill:#2563eb,color:#fff
```

## 07 飞书数据输入、机器人交互、日报输出

```mermaid
flowchart TB
    subgraph Input["数据输入"]
        A["飞书电子表格"]
        B["选择工作表与数据范围"]
        C["字段映射与导入预览"]
        D["确认导入"]
        A --> B --> C --> D
    end

    subgraph Interaction["机器人交互"]
        E["员工发送消息"]
        F["飞书机器人"]
        G["身份白名单"]
        H["ERP CLI 查询"]
        E --> F --> G --> H
    end

    subgraph Core["ERP 核心"]
        I["ERP API"]
        J[("业务数据库")]
        K["业务计算"]
        I --> K --> J
    end

    subgraph Output["自动输出"]
        L["定时任务"]
        M["生成日报"]
        N["飞书群通知"]
        O{"发送状态"}
        P["已送达"]
        Q["待确认与人工补发"]
        L --> M --> N --> O
        O --> P
        O --> Q
        Q --> N
    end

    D --> I
    H <--> I
    J --> L

    style I fill:#2563eb,color:#fff
    style J fill:#047857,color:#fff
    style Q fill:#d97706,color:#fff
```

## 08 当前权限架构与未来客户门户

```mermaid
flowchart TB
    A["ERP 身份认证"]

    A --> B["内部员工"]
    A --> C["外部客户"]
    A --> D["系统服务账号"]

    B --> E["管理员 admin"]
    B --> F["综合编辑 editor"]
    B --> G["运营 operations"]
    B --> H["财务 finance"]
    B --> I["只读 viewer"]

    E --> J["账号管理、审计、全部业务"]
    F --> K["综合业务操作"]
    G --> L["订单、库存、商品、广告录入"]
    H --> M["核销、返点、预存、退款"]
    I --> N["内部数据查询"]

    C -.-> O["客户身份绑定"]
    O -.-> P["仅访问所属客户数据"]
    P -.-> Q["客户账单与余额"]

    D --> R["MCP、CLI、机器人"]
    R --> S["按授权调用接口"]

    style E fill:#be123c,color:#fff
    style C fill:#d97706,color:#fff
    style O fill:#d97706,color:#fff
    style P fill:#d97706,color:#fff
    style Q fill:#d97706,color:#fff
```

## 09 核心数据库关系图

```mermaid
erDiagram
    tr_groups ||--o{ tr_orders : 包含订单
    tr_orders ||--o{ tr_refunds : 售后记录
    tr_orders ||--o{ tr_payments : 核销明细
    tr_vouchers ||--o{ tr_payments : 分配凭证
    tr_orders ||--o{ tr_stock_moves : 库存变动

    ad_accounts ||--o{ ad_spend : 每日消耗
    ad_accounts }o--o{ ad_wallets : 按钱包编号关联
    ad_advances ||--o{ ad_repayments : 回款

    deposits ||--o{ deposit_uses : 预存分配
    deposit_uses ||--o{ deposit_adjustments : 冲正记录

    erp_users ||--o{ erp_sessions : 登录会话
    erp_users ||--o{ erp_audit : 操作记录
```

## 10 Bug 1 广告日报客户余额计算错误

```mermaid
flowchart TB
    A["客户甲"]
    A --> B["昨日已有钱包 100 元"]
    A --> C["今日新增钱包 200 元"]

    B --> D["公司钱包汇总"]
    C --> D
    D --> E["正确显示 300 元"]

    B --> F["客户余额汇总"]
    C -.-> G["新增钱包被遗漏"]
    F --> H["错误显示 100 元"]
    H --> I["错误触发余额预警"]
    H --> J["错误写入 Excel 日报"]

    style E fill:#047857,color:#fff
    style G fill:#dc2626,color:#fff
    style H fill:#dc2626,color:#fff
    style I fill:#dc2626,color:#fff
    style J fill:#dc2626,color:#fff
```

## 11 Bug 2 导出订单时重复计算销售额

```mermaid
sequenceDiagram
    participant F as 财务人员
    participant W as ERP 网页
    participant D as 数据库
    participant O as 运营人员

    F->>W: 导出全部订单
    W->>D: 查询前 200 条
    D-->>W: 返回 200 条
    O->>D: 新增一笔订单
    W->>D: 从第 201 条继续查询
    D-->>W: 返回 2 条
    W-->>F: 导出 202 行
    Note over F,D: 只有 201 个唯一订单行 ID
```

## 12 建议的下一代生产架构

```mermaid
flowchart TB
    subgraph Client["访问入口"]
        A["内部 ERP 工作台"]
        B["外部客户门户"]
        C["飞书机器人"]
        D["AI 与 MCP"]
    end

    subgraph Gateway["访问控制"]
        E["HTTPS 与反向代理"]
        F["统一身份认证"]
        G["角色与客户数据权限"]
    end

    subgraph Services["业务应用"]
        H["ERP API"]
        I["订单与履约"]
        J["广告与资金"]
        K["财务与审批"]
        L["异步任务"]
    end

    subgraph Storage["数据基础设施"]
        M[("PostgreSQL")]
        N[("Redis")]
        O["阿里云 OSS"]
        P["异地备份"]
    end

    subgraph Monitor["生产保障"]
        Q["运行监控"]
        R["异常告警"]
        S["独立审计记录"]
    end

    A & B & C & D --> E
    E --> F --> G --> H
    H --> I & J & K & L
    I & J & K --> M
    L --> N
    L --> O
    M --> P
    H --> Q --> R
    K --> S

    style M fill:#047857,color:#fff
    style G fill:#be123c,color:#fff
    style H fill:#2563eb,color:#fff
```

## 13 场景驱动的用户验收测试与实战训练

```mermaid
flowchart TB
    A["第一阶段：建立公司与账号"]
    B["第二阶段：导入基础数据"]
    C["第三阶段：模拟正常经营"]
    D["第四阶段：模拟异常业务"]
    E["第五阶段：财务月结"]
    F["第六阶段：多人并发"]
    G["第七阶段：故障恢复"]
    H{"是否达到上线标准"}

    A --> B --> C --> D
    D --> E --> F --> G --> H
    H -->|未通过| I["修复代码并补回归测试"]
    I --> C
    H -->|通过| J["小范围真实试运营"]

    style J fill:#047857,color:#fff
    style I fill:#d97706,color:#fff
```
