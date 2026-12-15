"""统一指标口径元数据注册表 (Metric Governance Registry).

所有核心业务指标的计算公式、过滤条件、单位与边界处理规则均在此集中定义，
供 API 接口查询、看板气泡提示与周报口径版本号溯源共同引用，彻底避免"同名不同义"。
"""

METRIC_VERSION = "v1.0.0"

METRIC_DEFINITIONS: list[dict] = [
    {
        "code": "gmv",
        "name": "成交总额 (GMV)",
        "unit": "元 (CNY)",
        "formula": "SUM(order_amount) WHERE event_type = 'pay'",
        "scope": "仅统计清洗后状态有效的已支付订单实付金额，剔除未支付、负金额及超上限异常脏单。",
        "edge_case": "周期内无支付订单时记为 0.00。",
        "version": METRIC_VERSION,
    },
    {
        "code": "paid_orders",
        "name": "已支付订单数 (Paid Orders)",
        "unit": "单",
        "formula": "COUNT(DISTINCT order_id) WHERE event_type = 'pay'",
        "scope": "按 order_id 去重统计完成支付的有效订单笔数。",
        "edge_case": "无有效支付事件时记为 0。",
        "version": METRIC_VERSION,
    },
    {
        "code": "aov",
        "name": "客单价 / 笔单价 (AOV & ARPPU)",
        "unit": "元 (CNY)",
        "formula": "AOV = GMV / Paid Orders; ARPPU = GMV / COUNT(DISTINCT pay user_id)",
        "scope": "同时提供笔单价 (AOV，衡量单笔订单价值) 与付费用户均价 (ARPPU，衡量单客贡献)。",
        "edge_case": "当分母 Paid Orders 或 Paid Users 为 0 时安全返回 0.00，不抛除零异常。",
        "version": METRIC_VERSION,
    },
    {
        "code": "conversion_rate",
        "name": "全链路支付转化率 (Pay Conversion Rate)",
        "unit": "%",
        "formula": "COUNT(DISTINCT pay user_id) / COUNT(DISTINCT visit user_id)",
        "scope": "基于独立访客 UV 构建五级漏斗：访问(visit) -> 浏览(view) -> 加购(cart) -> 下单(order) -> 支付(pay)。",
        "edge_case": "当访问 UV 为 0 时返回 0.0。",
        "version": METRIC_VERSION,
    },
    {
        "code": "retention_rate",
        "name": "新增用户留存率 (Cohort Retention Rate)",
        "unit": "%",
        "formula": "Active New Users on Day(d + N) / New Users Cohort Size on Day(d), N ∈ {1, 3, 7}",
        "scope": "以用户在观测全量数据集中的首次出现日期 (first_active_date) 定义新增队列 Cohort，第 d+N 天存在任意有效行为即计为留存。",
        "edge_case": "距离数据最新截止日不足 N 天的队列标记为未成熟窗口 (None)，不计入留存均值以免拉低真实留存。",
        "version": METRIC_VERSION,
    },
]
