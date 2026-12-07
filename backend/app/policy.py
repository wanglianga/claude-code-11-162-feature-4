"""虚构公司政策、人员与结构化票据样例（不访问真实税务/银行，不猜测税法）。"""
from __future__ import annotations

COMPANY = {
    "name": "宏基建工集团有限公司（虚构）",
    "short_name": "宏基建设",
    "policy_code": "HJ-TRAVEL-2026-V1",
    "policy_title": "差旅借款与报销管理办法（虚构演示政策）",
    "settlement_protocol": "net_offset",
    "settlement_protocol_name": "净额结清协议（整单核定后轧差）",
    "ticket_change_protocol": "atomic_swap",
    "ticket_change_protocol_name": "票证改程标准协议：原子换票（同一已批改程在虚构票务端另提供先买后退协议供财务按情景办理）",
    "ticketing_provider": "宏程差旅票务 HJ-TICKET（本地虚构票务端，不连接真实航空/铁路）",
    "currency": "CNY",
    "money_unit": "分（SQLite INTEGER 存储）",
}

# 退改签标准演算样例（题目给定，种子与验证按此复算）
TICKET_CHANGE_CASE = {
    "old_ticket_paid_cents": 100000,
    "old_refund_fee_cents": 10000,
    "old_refund_net_cents": 90000,
    "new_standard_cents": 120000,
    "new_promo_cents": 110000,
    "atomic_change_fee_cents": 10000,
    "manager_max_additional_cents": 40000,
    "employee_advance_buy_refund_cents": 110000,
    "atomic_topup_cents": 30000,
    "atomic_final_cost_cents": 130000,
    "buy_refund_net_add_cents": 20000,
    "buy_refund_final_cost_cents": 120000,
}

POLICY_ARTICLES = [
    "员工出差前提交公务目的、出差区间与地点；直属经理批准公务范围（含可报销晚数/地点）后，财务方可审批借款。",
    "借款的「批准」「实际到账」「尚未清偿」是三个独立事实：财务批准只生成付款指令；出纳模拟放款成功才算到账；"
    "未清偿余额由已到账金额减去已还与合规抵扣实时计算。",
    "费用行必须登记真实付款人（本人/公司/他人代付）、服务期间、公务与私人范围、原票据身份与实付金额；"
    "系统提供结构化票据样例，不做 OCR；电子文件改名或另存不产生新票据。",
    "财务逐行核实并认定可报金额：可报金额不得超过实付，也不得直接等于上传票据总额；"
    "私人消费（如批准范围外的私人延住）由个人负担，原票金额与个人负担金额同时保留。",
    "缺少服务期间等依据的费用行退回补证；补证沿用原费用行与原票据身份，不得新建票据绕过占用。",
    "一张票据在有效占用期间只能被一份报销单的一条费用行认领；重复认领一律拒绝。",
    "本公司采用净额结清：整份报销全部核定终态后，以合规费用抵已到账借款，仅划转净额；"
    "费用合计小于借款时建立应还差额，不发放负数付款；员工还款到账前借款不算清偿。",
    "收付款为本地模拟：渠道结果可能为未知；未知操作必须保留原单并查询，不得换账号、换单号重复支付。",
    "已支付费用事后被新证据否认的，开具追偿调整，冲回费用并确认追偿应收；原真实转账与分录不删除。",
    "费用行、报销结算、借款、收付款与追偿全部结清后才允许最终关单；关单后仍可因新证据开启追偿。",
    "本系统为教学/演示用途，公司、人员、票据、银行与支付渠道均为虚构，不涉及真实税务申报或银行交易。",
    "公务行程改期必须走「员工提交新行程及原因 → 直属经理确认公务范围与最高追加成本 → 财务核对原票实际付款、"
    "已报销、可退金额与手续费」链路；经理批准的是明确旅客与明确行程目标，不是任意一张便宜票；"
    "非本人票、含已使用区段的票不得按整张未使用票操作，只能限定到未使用区段。",
    "原票已报销金额只作原有基础保留，改程时不得把旧票再报一次；增量按最终真实净成本调整报销与借款，"
    "并完整展示旧票金额、新票、手续费、真实退款与最终净费用。",
    "虚构票务端对同一批改程提供两种执行协议：原子换票按标准新价一次失效旧票并出新票，只扣净差额与变更费；"
    "先买后退按新购促销先出新票并全额垫资，再申请原票原路退回，可能更省但有双票与退款追踪。"
    "本系统以原子换票为公司标准协议，两种协议均受同一经理追加上限约束，员工没有绕额度的第二按钮。",
    "票务操作结果未知时只能按原操作号查询最终票号与状态：新出票未知不得先退旧票；原子换票明确拒绝时旧票仍有效；"
    "退款回复未知只登记应退、不认已回款，员工与财务继续追原退款号；退票失败须保留两张票现状与责任待办，"
    "重新确认是否保留，不得伪作失效或让改程行关账。",
    "原票退款一律原路退回原刷卡人卡；退款确认后与改程新票应付轧差，出纳只处理净差额一笔；"
    "补款后出票回执丢失时凭同一票务操作号查询恢复票号与状态。",
    "已用去程只改回程时，报价与原票可退基础仅限回程区段，去程使用事实不删除；员工后来的私人延行只让获批公务追加部分可报，"
    "剩余由个人承担，系统提供可读的公务/私人分解。",
]

# 结构化票据样例：前端“载入样例”后按这些字段登记，可直接演示 800/600/200 拆分。
SAMPLE_RECEIPTS = [
    {
        "key": "hotel-4nights-private",
        "label": "样例旅店账单：4 晚 × 200 元，其中第 4 晚私人延住（原票 800，公务最多认 600）",
        "receipt": {
            "receipt_no": "HOTEL-DEMO-FOLIO-088",
            "issuer": "西安锦绣商务酒店（经开区店）",
            "kind": "hotel",
            "title": "住宿结账单（4 晚）",
            "total_cents": 80000,
            "service_start": "2026-11-10",
            "service_end": "2026-11-14",
            "period_evidence": "结账单逐晚房费明细",
            "file_name": "西安酒店账单_088.pdf",
            "sample": {
                "folio_no": "FOLIO-088",
                "room": "8606",
                "nights": [
                    {"date": "2026-11-10", "amount_cents": 20000, "scope_hint": "business"},
                    {"date": "2026-11-11", "amount_cents": 20000, "scope_hint": "business"},
                    {"date": "2026-11-12", "amount_cents": 20000, "scope_hint": "business"},
                    {"date": "2026-11-13", "amount_cents": 20000, "scope_hint": "private_extension"},
                ],
                "total_cents": 80000,
            },
        },
        "suggested_line": {
            "category": "住宿费",
            "description": "西安出差住宿4晚（批准公务3晚，第4晚私人延住）",
            "payer_type": "self",
            "payer_name": "",
            "paid_cents": 80000,
            "business_cents": 60000,
            "private_cents": 20000,
            "service_start": "2026-11-10",
            "service_end": "2026-11-14",
            "period_basis": "酒店账单逐晚明细：公务三晚 11/10-11/12，私人延住 11/13",
        },
    },
    {
        "key": "taxi-no-period",
        "label": "样例纸质出租车票：200 元，票面缺乘车日期/起止（需补证）",
        "receipt": {
            "receipt_no": "TAXI-DEMO-RCPT-221",
            "issuer": "西安市出租汽车总公司",
            "kind": "taxi",
            "title": "出租车通用机打发票",
            "total_cents": 20000,
            "service_start": None,
            "service_end": None,
            "period_evidence": "",
            "file_name": "出租车票_221.jpg",
            "sample": {
                "invoice_type": "出租车通用机打发票",
                "amount_cents": 20000,
                "printed_fields": {"date": "", "boarding": "", "destination": ""},
                "note": "热敏小票日期与起止栏模糊缺失",
            },
        },
        "suggested_line": {
            "category": "市内交通",
            "description": "西安市区/机场打车",
            "payer_type": "self",
            "payer_name": "",
            "paid_cents": 20000,
            "business_cents": 20000,
            "private_cents": 0,
            "period_basis": "",
        },
        "supplement_hint": "补证材料：网约车行程单 DIDI-20261113-77，2026-11-13 08:12 咸阳机场T3→经开区项目部",
    },
    {
        "key": "meal-third-party",
        "label": "样例工作餐：350 元由同事吴迪代付（登记真实付款人）",
        "receipt": {
            "receipt_no": "MEAL-DEMO-118",
            "issuer": "渭南临渭区老陕面馆",
            "kind": "meal",
            "title": "项目组工作餐结账单",
            "total_cents": 35000,
            "service_start": "2026-12-02",
            "service_end": "2026-12-02",
            "period_evidence": "结账单载明用餐日期",
            "file_name": "面馆结账单_118.jpg",
            "sample": {"bill_no": "118", "date": "2026-12-02", "total_cents": 35000, "payer": "吴迪（微信代付）"},
        },
        "suggested_line": {
            "category": "餐饮费",
            "description": "渭南项目工作餐，同事吴迪代为支付",
            "payer_type": "third_party",
            "payer_name": "吴迪（工程一部安全员）",
            "paid_cents": 35000,
            "business_cents": 35000,
            "private_cents": 0,
            "period_basis": "结账单日期对应渭南行程；代付付款记录可核",
        },
    },
]

ACCOUNTS_GUIDE = [
    {"username": "admin", "password": "demo1234", "name": "秦观澜", "role": "admin", "desc": "公司管理员/HR 模拟：经理更换、重置演示数据、关单"},
    {"username": "zhou", "password": "demo1234", "name": "周建国", "role": "manager", "desc": "工程一部直属经理：审批林晓、何静等行程（不能批本人）"},
    {"username": "li", "password": "demo1234", "name": "李海涛", "role": "manager", "desc": "工程二部直属经理：审批孙鹏、郑凯及经理更换后何静的行程"},
    {"username": "chen", "password": "demo1234", "name": "陈静", "role": "finance", "desc": "财务复核：审批借款、逐行核定可报金额、退回补证、结算与追偿、关单"},
    {"username": "wang", "password": "demo1234", "name": "王秀兰", "role": "cashier", "desc": "出纳：执行放款/净额付款、查询未知渠道、确认还款到账"},
    {"username": "lin", "password": "demo1234", "name": "林晓", "role": "employee", "desc": "工程一部施工员：主案例（800 旅店/600 认定/500 借款/净额 300）"},
    {"username": "sun", "password": "demo1234", "name": "孙鹏", "role": "employee", "desc": "工程二部施工员：别人代付案例"},
    {"username": "he", "password": "demo1234", "name": "何静", "role": "employee", "desc": "工程一部资料员：应还差额 + 还款回执丢失 + 经理更换"},
    {"username": "zheng", "password": "demo1234", "name": "郑凯", "role": "employee", "desc": "工程二部测量员：已付费用被后证据否认 → 追偿"},
    {"username": "wu", "password": "demo1234", "name": "吴迪", "role": "employee", "desc": "工程一部安全员：代付人（可登录查看本人数据）"},
]
