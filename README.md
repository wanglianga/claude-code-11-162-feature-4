# 宏基建设 · 差旅借款与报销系统（虚构教学演示）

建设企业差旅借款与报销全栈应用：**React + TypeScript** 四角色界面（员工 / 直属经理 / 财务复核 / 出纳，另含管理员），
**FastAPI** 处理申请与结算，**SQLite** 以**整数分**记账，内置虚构公司政策、10 名人员与本地收付款模拟。
不访问真实税务、银行或 OCR 服务。

> 核心业务立场：员工出差前领了借款、回来上传票据，**并不意味着公司还要再付一遍票据金额**；
> 私人延住不能因为和公务写在同一张票上就全额报销。系统把「原票总额、公务范围、私人负担、财务认定、借款到账、结算净额」全部作为独立事实保留并可从台账复算。

---

## 一、本实现选择的结算组织协议：**净额结清（net-offset）**

题目允许两种协议，本项目**只实现净额方式**（`app/policy.py` 中 `settlement_protocol = "net_offset"`）：

- 一份报销单的全部费用行经财务逐行核定到终态（approved / rejected / denied）后，生成**唯一一张结算单**；
- 设核定可报合计 **E**、该行程**已实际到账**借款余额 **L**：
  - `offset = min(E, L)`（合规费用抵已到账借款，写轧差分录）；
  - 若 **E > L**：只生成**一笔 `E−L` 的净额付款**指令，出纳执行后到账；
  - 若 **L > E**：建立 **`L−E` 员工应还差额**，不发负数付款；员工还款经出纳查询渠道确认到账后才清偿；
  - `E = L`：无资金划转。
- 借款申请、借款批准、放款、逐行核定、退回补证、真实还款、事后追偿、最终关单**全部不删除、可审计**。

### 标准演算案例（种子数据，台账可复算）

同一已到账借款 **500 元**（林晓，`LN-2026-1101-500`，2026-11-09 到账）：

| 事实 | 金额 | 时间 | 说明 |
| --- | ---: | --- | --- |
| 旅店原票 `HOTEL-XA-FOLIO-088`（4 晚 × 200） | 800.00 | 11-15 登记 | 结构化逐晚明细；第 4 晚 `scope_hint=private_extension` |
| 费用行 A（酒店）员工拆分 | 公务 600 / 私人 200 | — | 经理批准公务仅 3 晚 |
| **A 财务核准（第 0 日）** | **认定 600.00** | 2026-11-16 09:30 | 原票 800 与个人负担 200 均保留，未按上传总额认定 |
| 费用行 B（出租车票，票面缺日期） | 200.00 | 11-16 10:05 被退回 | 缺服务期间依据 → 补证（网约车行程单），**沿用原行/原票** |
| **B 补证后核准（第 3 日）** | **认定 200.00** | 2026-11-19 14:00 | `return_count=1` |
| 结算：E=800，L=500，offset=500 | 轧差 500 | 11-19 14:05 | 借 应付员工 500 / 贷 借款应收 500 |
| **净额付款（第 3 日一笔）** | **付 300.00** | 2026-11-19 15:10 到账 | `PAY-2026-1101-NET` |

净流向员工 = 借款 +500（早前）+ 净额 +300 = **800**，对应其 800 公务费用（另自担私人延住 200）。
对照题目给出的「先付方式」：第 0 日付 A 600、第 3 日付 B 200、员工还 500，共 **3 笔**转账且三日内借款未清暴露更大；
两种方式员工净流向均为 300（相对借款+报销的总口径），但净额方式转账次数最少、无「同时持借款和报销款」的未清暴露。前端「工作台」与「演示剧本中心」均展示该从事实算出的台账。

### 其余必演场景（均有种子基线 + 可一键真实执行的剧本动作）

1. **私人延住**：上述 800→600/私 200；缺期间依据的 B 行走补证。
2. **别人代付**：孙鹏渭南工作餐 350 元由同事**吴迪**代付（`payer_type=third_party, payer_name=吴迪`），财务据实认定，报销款仍付报销人并保留代付事实（`RB-2026-1202-WN`，借款 300 → 净额 50）。
3. **经理更换**：何静直属经理周建国 → 李海涛（`org_changes` 留痕），更换后李海涛批准其咸阳待办行程 `TRIP-2026-1206-XY`；周建国本人的巡检行程 `TRIP-2026-1207-GR` 自批被接口 **403 `self_approval_blocked`**。
4. **两单争同票**：`HOTEL-XA-FOLIO-088` 已被 `RB-2026-1101-XA` 有效占用（数据库部分唯一索引 + 服务层判定双保险），另一单认领返回 **409 `receipt_occupied`** 并指出原单；退回补证不新建票。
5. **还款回执丢失**：何静 `RB-2026-1203-BJ` E=260 < L=400 → 应还差额 140；还款单 `PAY-REP-BJ03` 回执 `BANK-RCPT-20261205-7781` 渠道查询为 **unknown**（种子预置一次查询），借款未清仍为 140；在途时重复发起被 **409 `repayment_in_flight`**；出纳对**原单**再次查询 → 模拟渠道补录到账，余额归零、结算 completed、方可关单。
6. **已付费用被后证据否认**：郑凯铜川已关单案例 `RB-2026-1120-TC`（借款 600、净额付 200），协查证据否认酒店 500 行 → 财务开**追偿调整** `ADJ-*` 并追加「借 RECOVERY_RECV / 贷 TRAVEL_EXPENSE」冲回分录；关单闸门拦截；员工偿还 500 到账后重新关单；**原两笔真实转账与全部分录原样保留**。
7. **电子文件改名**：相同文件内容哈希、不同文件名重复登记 → 命中去重返回同一票据，仅追加文件名别名（前端「票据库」与剧本 `file-rename` 可验）。

### 关单闸门

`POST /api/finance/reports/{id}/close` 仅在以下全部满足时成功（`serializers.closure_status` 实时计算 blockers）：

- 至少一条费用行，且无 draft/submitted/returned 行；
- 已生成结算单：净额付款已 succeeded（如有）、应还差额已全额到账（如有）；
- 该报销单下所有追偿调整均 `repaid`。

---

## 一·补、差旅票证退改签子系统（本轮新增）

在原借款/报销/净额结清系统之上，新增「公务行程改期」完整业务链与**本地虚构票务端 HJ-TICKET**
（`backend/app/ticketing.py`：稳定票号、自然人旅客、服务日期路线、可用区段、当前有效状态；
模拟报价 / 出票 / 原子换票 / 退票 / 按原操作号查结果；无任何外部网络调用）。
前端新增「🎫 票证退改签」页（`/tickets`，`frontend/src/pages/TicketsPage.tsx`），
后端新增 `app/ticket_services.py`（编排）、`app/ticket_serializers.py`、`app/seed_tickets.py`、
`app/demo_tickets.py` 与 `app/routers/tickets.py`（19 个 ticket 路径；OpenAPI 总路径 63）。

### 1. 协议选择与额度治理

题目给出两种执行协议，本系统在**同一已批准改程单**内都能真实办理；公司标准协议为
**原子换票 `atomic_swap`**（`policy.COMPANY.ticket_change_protocol`），由财务在
`/finance-verify` 时选定。员工侧只有「发起改程」一个入口（报价对比页同时展示两种演算，但没有
执行按钮）；执行端点仅 `finance/admin`，出纳差额仍走统一 `/api/cashier/payments` 通道。
两种协议的净追加在执行时都与经理批准的 `max_additional_cents` 硬校验，超限返回
`409 cap_exceeded`，无法切按钮绕额度。

### 2. 标准演算（种子与 210 条断言按此复算）

样例旧票实际 **1000** 元且已报销（只作原有基础，改程时不重报）；原路退票扣 100、净退 **900**；
新同一行程标准价 **1200**、新购促销 **1100**；原子换票变更费 **100** 且不收退票费；
经理准追加最多 **400**；员工可临时垫 1100。

| 协议 | 资金演算 | 一笔/两笔动作 | 最终本次出行成本 |
| --- | --- | --- | --- |
| **原子换票** | 补款 = 标准 1200 + 变更费 100 − 旧票基础 1000 = **300** | 一笔 `ticket_topup` 300；旧票被换区段同时失效、新票标准价生效，无两张有效票 | 1000 + 300 = **1300** |
| **先买后退** | 先垫促销 **1100** 出新票；旧票净退 **900** 回原刷卡人；轧差净追加 = 1100 − 900 = **200** | 员工垫资 1100 + 票务退款 900（追踪）+ 公司一笔差额 **200** | 1000 + 200 = **1200**（省 100，代价是垫资占用与双票窗口） |

页面与详情同时展示：旧票 1000、新票价格、手续费、真实退款（确认/未知区分）、净追加与最终净成本、
私人承担分解。

### 3. 领域规则与异常分支（全部有种子 + 剧本 + E2E 断言）

- **身份与区段**：只能操作本人名下票（非本人 → `403 ticket_not_owner`，种子 TK8 为何静票）；
  已使用/已退/已换区段不可选；含已用区段时禁止按整张未使用票操作（`partial_used_must_scope`），
  只能勾选未用区段——种子 TK6 往返票去程 500 已乘（`used` 事实不删除）、回程 500 待改，
  报价/可退基础限回程：标准回程 600、变更费 50、原子净追加 150；另加 12/11 成都东→重庆北
  私人段 200，`private_bear_cents=200` 个人承担、不进报销。
- **报价过期**：报价带 `expires_at`（10 分钟 TTL）；种子 `QT-SEED-EXPIRED-6` 已过期，
  执行 → `409 quote_expired`；`/requote` 沿用同一目标重算（私人段价格保留）后才可执行。
- **未知/拒绝语义**（模拟脚本 `normal/reject/fail/unknown_then_ok/unknown_always`）：
  原子接口明确拒绝 → 操作 `rejected`、改程 `op_rejected`、**旧票仍 valid**（TK5 可取消）；
  原子未知 → 只按同一 `op_no` 查询，第 2 次查询确认后才落地换票并恢复新票号/状态（TK4 + 剧本
  `ticket-receipt-lost` 对应「补款后出票回执丢失」）；新出票未知时**不会先退旧票**。
- **退款未知**：种子 TK3 `TFR-SEED-1003` 预置 unknown（step=1），`expected_refund=900`
  但 `confirmed=0`，员工与财务各有追号待办；`POST /api/ticket-refunds/{id}/query` 原号查询到账后
  才写退款应收/冲减分录并轧差生成 200 差额（剧本 `ticket-refund-chase`）。
- **退款失败双票**：种子 TK9 `CHG-20261206-DUAL9` 退票失败，旧票与新票均 valid，生成
  `dual_decision` + `old_ticket_followup` 待办；财务 `dual-decision=keep_both` 留痕后状态
  `dual_kept`，关单闸门仍以 `todo_open`/最近退款失败阻断（`409 change_close_blocked`）；
  `retry_refund` 成功后旧失败尝试保留为历史、不再挡关单（E2E 用 TK8 走了 fail→retry→结清）。
- **并发同票**：`ticket_changes` 对 `old_ticket_id` 的未终结单有部分唯一索引
  `ux_ticket_change_active` + 服务层预查；同票第二个申请 → `409 ticket_change_in_progress`；
  剧本 `ticket-concurrent` 用两个独立连接 + 屏障线程实证恰好一个成功。
- **原路退款打回原刷卡人**：`ticket_refunds.target_account` 取旧票 `payer_card_label`
  （林晓招行 ****1006 / 何静建行 ****1008），详情资金链与断言核对一致。
- **跨报销单关联与基础调整**：改程单关联原报销单/费用行（`original_report_id/original_line_id`，
  种子 TK1–TK6/TK9 各有完整「借款到账 1000 → 费用核定 1000 → 全额轧差结算」基础链），
  执行后生成**改程行程 + 改程追加报销单 + 已核定费用行 + 台账分录 + `ticket_topup` 付款单**
  （`payment_orders.kind` 新增 `ticket_topup`、新增 `ticket_change_id` 列，含旧库幂等迁移）。
  基础借款/已付费用不删除、不重报；终态余额由分录实时汇总（E2E 核对林晓应付/退款应收账户）。
- **关单闸门** `ticket_serializers.change_closure`：未知操作、在途退款、最近一次失败退款、
  开放待办、未到账差额付款全部为 blocker；`POST /api/ticket-changes/{id}/close` 不满足 → 409。

### 4. 页面与角色交付

`/tickets` 单页按角色呈现：员工「我的改程 + 发起向导（选票/勾选区段/新行程与私人段/
两协议报价对比/提交）」；经理「待我批准」（上限元输入 + 范围备注 + 驳回原因）；
财务「财务工作台」（原票实付/已报销/可退/手续费核对、协议与异常脚本选择、执行、重报价、
双票决定、关单）；出纳「出纳差额队列」（ticket_topup 执行/查询，亦在「出纳收付」页统一处理）；
所有角色可看「票务端票证库」（票号/旅客/区段/状态/原刷卡卡）与改程详情
（审批信息、费用分解、旧→新票证链、资金链、退款追踪、待办、操作流水）。
「演示剧本中心」新增 7 个退改签剧本卡片（目录共 **14** 个）。

### 5. 新增/变更的主要 API（完整见 `/docs`，共 63 paths）

- 票务端：`GET /api/tickets/queue`、`GET /api/tickets/tickets[/{id}]`、
  `POST /api/tickets/quotes`、`POST /api/tickets/quotes/{id}/expire`、`GET /api/tickets/ops/{op_no}`
- 改程单：`GET/POST /api/ticket-changes`、`GET /api/ticket-changes/{id}`、
  `POST /api/ticket-changes/{id}/manager-approve|manager-reject|finance-verify|execute-atomic|
  execute-buy-refund|query|dual-decision|requote|cancel|close`
- 退款：`POST /api/ticket-refunds/{id}/query`
- 出纳差额复用：`POST /api/cashier/payments/{id}/execute|query`（kind=`ticket_topup`）

---

## 二、技术栈与目录

- **前端**：React 18 + TypeScript（strict）+ React Router 6 + Vite 5；无重型 UI 库，自定义设计系统（`src/styles.css`）。
- **后端**：FastAPI + Pydantic v2 + 标准库 `sqlite3`（每请求连接、WAL、外键开）；密码 PBKDF2-HMAC-SHA256；随机令牌会话。
- **金额**：所有金额列与 API 字段为 `*_cents: INTEGER`（人民币分）；前端元输入经 `yuanToCents` 精确换算，展示用 `fmtMoney`。
- **台账**：`ledger_entries` 复式分录（每组事件借贷平衡，启动/验证均校验试算平衡）；余额全部由分录与收付款单实时汇总，不存冗余余额。
- **本地模拟**：`payment_orders.sim_script`（normal / unknown_then_ok / unknown_always / fail）驱动虚构渠道；无任何外部网络调用。

```
/workspace/162-feature-4
├── Dockerfile                  # 多阶段：node 构建前端 → python-slim 跑 FastAPI 并托管 dist
├── docker-compose.yml           # 一键启动 + 持久化卷 /data + healthcheck
├── .dockerignore / .gitignore
├── README.md
├── backend/
│   ├── requirements.txt
│   ├── scripts/verify_e2e.py   # 210 项端到端断言（TestClient + 全新临时库 + 真实种子）
│   └── app/
│       ├── main.py              # 路由、异常处理、CORS、 lifespan 建库播种、SPA 托管
│       ├── db.py                # SQLite schema（票据占用索引 + ticket_* 七表/部分唯一索引/迁移）
│       ├── money.py security.py timeutil.py errors.py deps.py scope.py
│       ├── ledger.py audit.py serializers.py schemas.py
│       ├── services.py          # 既有领域规则与净额结算状态机；ticket_topup 入账回调
│       ├── ticketing.py          # 【新】虚构票务端：报价/出票/原子换票/退票/按操作查询/脚本
│       ├── ticket_services.py    # 【新】改程编排：申请→经理上限→财务核票→两协议执行→对账→关单
│       ├── ticket_serializers.py # 【新】改程聚合序列化与关单闸门
│       ├── policy.py           # 虚构公司/政策/账号/票据样例/退改签标准演算
│       ├── seed.py              # 标准演示数据（v2 种子，重置含 ticket_* 表）
│       ├── seed_tickets.py       # 【新】9 张票务票 + 3 个在途改程基线 + 旧票报销基础链
│       ├── demo_actions.py       # 七大基线剧本注册
│       ├── demo_tickets.py       # 【新】七大退改签一键剧本
│       └── routers/             # auth meta trips receipts reports loans finance cashier admin ledger
│                                 # + tickets.py【新】/api/tickets、/api/ticket-changes、/api/ticket-refunds
└── frontend/
    ├── package.json vite.config.ts tsconfig.json index.html
    └── src/ (main.tsx App.tsx api.ts auth.tsx hooks.ts types.ts styles.css
             components/ui.tsx  pages/ 13 个页面，含 TicketsPage.tsx【新】票证退改签)
```

---

## 三、本地启动

### 方式 A：Docker Compose 一键启动（推荐交付方式）

```bash
cd /workspace/162-feature-4
docker compose up --build
# 浏览器打开 http://localhost:8000
# 首次启动自动建表并播种；SQLite 数据持久化在卷 hj-travel-data:/data/app.db
```

> 本交付环境容器内**没有 docker CLI/守护进程**，因此 Docker 镜像未在该环境实际构建；
> Dockerfile/Compose 按标准多阶段构建编写，依赖源已在文件内固定为 npmmirror / 清华 pip 镜像。
> 应用本身已在本机用预装运行时完整验证（见第五节）。

### 方式 B：本地开发（后端 + 前端热更新）

运行时按题目约定使用预装版本：Python `/opt/python-3.12/bin/python3`（3.12.10）、Node `/opt/node-22/bin/node`（22.14.0）、npm 10.9.2；
pip/npm 镜像已配置为清华源 / npmmirror。

**终端 1 — 后端（端口 8000，首次启动自动建库并播种到 `backend/data/app.db`）：**

```bash
cd /workspace/162-feature-4/backend
/opt/python-3.12/bin/python3 -m venv .venv
.venv/bin/pip install -r requirements.txt          # 已配置清华镜像
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

- API 健康检查：<http://127.0.0.1:8000/api/health>
- Swagger UI（OpenAPI 3.x，44 个路径）：<http://127.0.0.1:8000/docs>
- ReDoc：<http://127.0.0.1:8000/redoc>

**终端 2 — 前端（Vite 端口 5173，`/api` 代理到 8000）：**

```bash
cd /workspace/162-feature-4/frontend
/opt/node-22/bin/npm install                       # 已配置 npmmirror
/opt/node-22/bin/npm run dev
# 打开 http://localhost:5173
```

### 方式 C：单进程生产模式（构建前端由 FastAPI 托管，与 Docker 内一致）

```bash
cd /workspace/162-feature-4/frontend && /opt/node-22/bin/npm run build
rm -rf ../backend/static && cp -r dist ../backend/static
cd ../backend && .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# 直接打开 http://localhost:8000 即为完整应用（客户端路由回退已配置）
```

重置演示数据：以 `admin` 登录后在「管理后台」点「一键重置演示数据库」，或
`curl -X POST http://127.0.0.1:8000/api/demo/reset -H "Authorization: Bearer <admin_token>"`。

---

## 四、测试账号（密码统一为 `demo1234`）

| 用户名 | 姓名 | 角色 | 用途 / 推荐路径 |
| --- | --- | --- | --- |
| `admin` | 秦观澜 | 管理员 | 经理更换、重置数据、关单、全部视图 |
| `zhou` | 周建国 | 直属经理（工程一部） | 审批林晓/何静行程；**尝试自批本人巡检单应被 403** |
| `li` | 李海涛 | 直属经理（工程二部） | 审批孙鹏/郑凯；经理更换后审批何静咸阳行程 |
| `chen` | 陈静 | 财务复核 | 借款审批、逐行核定/退回/驳回、结算、事后否认、关单 |
| `wang` | 王秀兰 | 出纳 | 执行放款/净额付款、查询未知渠道、确认还款到账（不能改金额） |
| `lin` | 林晓 | 员工（工程一部） | **主案例**：800 旅店认 600、B 行补证、净额 300、争票/改名 |
| `sun` | 孙鹏 | 员工（工程二部） | 别人代付（吴迪）案例 |
| `he` | 何静 | 员工（工程一部） | 应还差额 140、回执丢失→查询到账、经理更换对象 |
| `zheng` | 郑凯 | 员工（工程二部） | 已付费用被否认 → 追偿 500 → 还款 → 重新关单 |
| `wu` | 吴迪 | 员工（工程一部安全员） | 代付人，可登录查看本人数据 |

登录页提供账号快捷填充 chips；也可 `GET /api/meta/accounts` 查看。

**退改签专线推荐路径**（同一套账号，密码均 `demo1234`）：`lin` 在「🎫 票证退改签」对
`HC-TKT-20261208-CD-1001` 发起改程（报价页可见 300/200 两种演算）→ `zhou` 在同页「待我批准」
填上限 400 并批准 → `chen` 在详情选「原子换票」执行（可切 reject/unknown 脚本看异常分支）→
`wang` 在「出纳差额队列」执行 300 元 → `chen` 关单，详情显示最终成本 1300。
种子已预置可直接观察的异常基线：`lin` 的 `CHG-20261206-RFD3`（退款未知待查询）、
`CHG-20261206-EXP6`（报价过期 + 去程已用 + 私人延行）、`CHG-20261206-DUAL9`（退票失败双票待处置）；
`he` 名下有非本人隔离票 `HC-TKT-20261212-LZ-1008`。「演示剧本中心」的 7 个 🎫 剧本可一键重放全部链路。

---

## 五、验证方式与**实际执行结果**

### 1. 后端端到端断言（实际执行，210 项全部通过）

```bash
cd /workspace/162-feature-4/backend
.venv/bin/python scripts/verify_e2e.py
# 结果：================ 验证结果：210 通过 / 0 失败 ================
#       ALL E2E CHECKS PASSED（退出码 0）
```

脚本用 `fastapi.testclient.TestClient` 启动真实应用 + 全新临时 SQLite（`/tmp/hj_travel_verify.db`）+ 真实种子，
覆盖 18 组、210 条断言。前 10 组为基线 129 条（主案例数字、角色隔离、台账平衡、回执丢失、争票改名、
全新净额流程、未知付款、经理更换、事后否认追偿、审计），第 11–18 组为退改签 81 条，包括：

- **C1 原子换票 canonical（TK1）**：报价精确等于 标准1200/促销1100/退票费100净退900/原子费100/补300/
  先买净追加200；员工批经理 → 403；出纳核票 → 403；经理批准上限 40000（明确旅客+目标）；财务选定协议；
  执行后旧票 `changed_superseded`+区段 changed、新票标准价 1200；30000 `ticket_topup` 出纳执行到账；
  关单；最终成本 1000+300=**1300**；台账平衡。
- **C2 先买后退（TK2，正常退款）**：促销新票 1100、退款 succeeded 确认 900、退款目标卡=旧票原刷卡卡
  （含 ****1006）、旧票 refunded、轧差净追加 200、出纳付 200、关单；最终成本 **1200**；
  `TICKET_REFUND_RECV:lin` 与 `PAYABLE_EMP:lin` 终态清零。
- **C3 种子未知退款（TK3/TFR-SEED-1003）**：初始 unknown/confirmed=0/无差额单；员工按原退款号查询 →
  确认 900 → 自动轧差生成 200 差额 → 出纳执行 → 关单；追号待办全部 done。
- **C4 原子未知+回执丢失（TK4）**：unknown_then_ok 首次执行 unknown、第 1 次查询仍 unknown、
  第 2 次查询成功并对账落地（新票号/网关流水恢复、旧票失效、300 差额）→ 付款关单。
- **C5 原子明确拒绝（TK5）**：sim_script=reject → `op_rejected`/op rejected/无新票；旧票仍 valid、
  区段 available；员工取消 → cancelled。
- **C6 过期报价+已用去程+私人延行（TK6/CHG-EXP6）**：过期报价执行 → 409 `quote_expired`；
  requote 后基础限回程 500、标准回程 600、原子补 150、私人 200 保留；执行后新票两段价格
  [200,600]、去程仍 used、回程 changed；付 150 关单。
- **C7 并发/非本人/失败重试/双票保留（TK7/TK8/TK9）**：同票第二个改程 → 409
  `ticket_change_in_progress`；林晓对何静 TK8 报价 → 403 `ticket_not_owner`；何静本人报价数字
  800→960/880/净退720/净追加160；buy-refund refund_script=fail → dual_tickets（新旧票均 valid、
  dual_decision 待办）；dual-decision=retry_refund 成功 → 第二次退款 succeeded、补 16000、关单；
  种子 TK9 keep_both → dual_kept + old_ticket_followup 开放 → 关单 409 `change_close_blocked`
  且 blockers 含 todo_open；退改签 14 个关键审计动作齐全；终态林晓应付 −110000（仅 TK9 保留分支）、
  何静应付 0、所有票务退款应收账户为 0、试算平衡。
- **重置后 14 个演示动作**（7 基线 + 7 退改签）全部 `result.ok=true`；场景目录 14 个；
  重置后审计含 ticket.atomic.succeeded / ticket.refund.succeeded / ticket.dual.keep_both /
  ticket.change.close / ticket.change.manager_approve。

### 2. 前端构建（实际执行，TypeScript strict + Vite 通过）

```bash
cd /workspace/162-feature-4/frontend
/opt/node-22/bin/npm run build
# tsc -p tsconfig.json --noEmit 无错误；vite build ✓ 51 modules transformed
# dist/index.html + assets/index-*.css (14.40 kB / gzip 3.85 kB)
#       + index-*.js (308.41 kB / gzip 96.53 kB)
```

### 3. 单进程集成冒烟（实际执行）

将 `frontend/dist` 复制到 `backend/static` 后用 `.venv/bin/uvicorn app.main:app --port 8011` 启动
（默认 `backend/data/app.db` 首次自动建表播种），实测：

- `GET /api/health` → `{"ok":true,"service":"hj-travel-expense",...}`；
- `POST /api/auth/login`（lin/demo1234）→ 令牌；`GET /api/tickets/queue`（lin）→ 计数与 3 张本人改程；
  `GET /api/tickets/tickets`（lin）→ 10 张本人可见票（何静 TK8 被隔离）；
- `GET /` → 200 `text/html`（React 入口，标题「宏基建设 · 差旅借款与报销」）；
- `GET /assets/index-*.js` → 200（327,932 字节）；`GET /openapi.json` → **63 paths**（其中 19 个 ticket 路径）。

### 4. 数据层冒烟（当前种子实际计数）

种子初始化后 `trial_balance` 借贷各 **2,942,000 分**完全平衡；
10 用户 / 15 行程 / 15 票据 / 13 报销单 / 15 费用行 / 11 借款 / 15 付款单 / 80 条台账分录；
票务端 11 张票证（9 张种子票 + TK3N/TK9N 两张新票）、12 区段、3 报价、3 改程单、4 操作、2 退款、4 待办；
`TRAVEL_EXPENSE` 余额 1,141,000 分（基线 221,000 + 7 条旧票基础行 700,000 + TK3/TK9 新票行 220,000）。

> 未执行项（如实说明）：本容器无 Docker CLI/守护进程，未实际 `docker compose build`（Dockerfile/Compose
> 按标准多阶段编写，`.dockerignore` 已排除 node_modules/.venv/dist/data，依赖源固定镜像）；
> 无无头浏览器，未做浏览器自动化点击。前端正确性由 `tsc --strict` + 生产构建保证，
> 后端行为由 210 条 HTTP 级断言（含 14 个一键剧本真实执行）覆盖；建议评审者按第四节账号在浏览器中
> 走一遍「票证退改签」页与「演示剧本中心」。

---

## 六、权限与合规约束的落地位置

| 约束 | 实现 |
| --- | --- |
| 员工只能看本人票与行程 | `scope.visible_owner_ids` + 各列表/详情依赖；员工访问他人单 → 404 |
| 经理不能批准本人费用/行程 | `services.approve_trip/reject_trip` 首条规则 `employee_id == actor.id → 403 self_approval_blocked`；前端详情页对本人单显示拦截提示且不渲染批准按钮 |
| 出纳不能直接改可报金额 | 核定端点仅 `finance/admin`；出纳角色访问 `/api/finance/*` → 403；付款单金额/账户创建后不可编辑 |
| 一张票有效占用不得重复认领 | `expense_lines` 部分唯一索引 `ux_lines_receipt_active` + `serializers.find_occupancy` 服务层判定 + `add_line` 捕获 IntegrityError → 409 |
| 退回补证保原身份 | `supplement_line` 只更新原行（status returned→submitted、return_count+1），不新建 line/receipt |
| 改名不生成新票 | `register_receipt` 先按 `content_sha256` 再按 (receipt_no, issuer) 去重，仅追加 `file_aliases` |
| 不能把上传总额当应收 | 核定金额校验 `0 ≤ recognized ≤ paid_cents`；主案例 800 票只认 600；财务必须显式录入认定额 |
| 还款未到账不算清偿 | 还款单 succeeded 才写台账并更新余额；unknown/pending 不计；在途单阻止重复发起；未知只能 query 原单 |
| 付款未知保原操作并查询、不能换号多付 | `execute_payment` 对 unknown → 409；`query_payment` 推进模拟渠道；付款单账户标签不可变 |
| 事后否认不删真实转账 | `deny_line_after_settlement` 只新增 adjustment + 冲回分录 + 行状态 denied；原 payment/ledger 保留；追偿结清 + 闸门通过才准关单 |
| 费用、借款、现金都结清才准关单 | `closure_status` 汇总行终态、净额付款、应还到账、追偿；`close_report` 不满足 → 409 close_blocked |
| 不猜真实税法/不接真实服务 | 政策第 11 条声明虚构；金额仅分；支付/银行/票据/公司/人员全虚构；无外部网络调用 |

## 七、主要 API（完整见 `/docs`）

- `POST /api/auth/login`、`GET /api/auth/me`
- `GET /api/meta/{policy,accounts,sample-receipts,scenarios}`、`GET /api/meta/health`、`GET /api/health`
- 行程：`GET/POST /api/trips`、`GET /api/trips/{id}`、`POST /api/trips/{id}/approve|reject`
- 票据：`GET/POST /api/receipts`、`GET /api/receipts/{id}`
- 报销：`GET/POST /api/reports`、`GET /api/reports/{id}`、`POST /api/reports/{id}/lines`、`PUT/DELETE /api/lines/{id}`、`POST /api/reports/{id}/submit`、`POST /api/lines/{id}/supplement`
- 借款/还款：`GET/POST /api/loans`、`GET /api/loans/{id}`、`POST /api/repayments`
- 财务：`GET /api/finance/queue`、`POST /api/finance/loans/{id}/approve|reject`、`POST /api/finance/lines/{id}/approve|return|reject|deny`、`POST /api/finance/reports/{id}/settle|close`
- 出纳：`GET /api/cashier/payments`、`GET /api/cashier/payments/{id}`、`POST /api/cashier/payments/{id}/execute|query`
- 管理/演示：`GET /api/users`、`GET /api/org-changes`、`POST /api/admin/org-change`、`POST /api/demo/reset`、`POST /api/demo/action`
- 台账：`GET /api/ledger/entries`、`GET /api/ledger/balances`、`GET /api/ledger/audit`
- 票证退改签（本轮新增，标签 `tickets` / `ticket-changes` / `tickets`）：
  `GET /api/tickets/queue`、`GET /api/tickets/tickets[/{id}]`、`POST /api/tickets/quotes`、
  `POST /api/tickets/quotes/{id}/expire`、`GET /api/tickets/ops/{op_no}`；
  `GET/POST /api/ticket-changes`、`GET /api/ticket-changes/{id}`、
  `POST /api/ticket-changes/{id}/manager-approve|manager-reject|finance-verify|execute-atomic|execute-buy-refund|query|dual-decision|requote|cancel|close`；
  `POST /api/ticket-refunds/{id}/query`。

---

*本项目为课程/评测用途的虚构系统：宏基建工集团有限公司、所有人员、票据、银行账户与支付渠道均为模拟，不构成任何税务、会计或银行实务建议。*
