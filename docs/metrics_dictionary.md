# 统一指标口径治理规范 (`v1.0.0`)

为解决业务运营中常见的“同名不同义、多张报表数字打架”问题，平台将所有指标定义固化于代码注册表 `app/services/metrics_definitions.py`，并随每份自动周报绑定口径版本号 (`metric_version = v1.0.0`) 与数据快照哈希。

## 一、五大核心经营指标定义

| 指标编码 | 指标中文名 | 单位 | 标准计算公式 | 统计过滤口径 | 异常与边界处理 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| `gmv` | **成交总额 (GMV)** | 元 | $\sum \text{order\_amount}$ (`event_type = 'pay'`) | 仅纳入经过三阶段清洗后的有效已支付事件；剔除未支付下单、负金额、超 10 万元上限测试脏单 | 无支付记录时返回 `0.00` |
| `paid_orders` | **已支付订单数** | 单 | $\text{COUNT}(\text{DISTINCT order\_id})$ (`event_type = 'pay'`) | 按订单号精确去重统计已完成支付的有效订单笔数 | 无支付记录时返回 `0` |
| `aov` / `arppu` | **客单价 (笔单价 AOV & 付费客单价 ARPPU)** | 元 | $\text{AOV} = \frac{\text{GMV}}{\text{Paid Orders}}$<br>$\text{ARPPU} = \frac{\text{GMV}}{\text{COUNT(DISTINCT pay user\_id)}}$ | 区分**笔单价 (AOV)** 与**单付费用户贡献 (ARPPU)**，避免复购频次变化掩盖真实客单波动 | 分母为 `0` 时安全返回 `0.00`，禁止抛出除零错误 |
| `conversion_rate` | **全链路支付转化率** | % | $\frac{\text{COUNT(DISTINCT pay user\_id)}}{\text{COUNT(DISTINCT visit user\_id)}}$ | 基于独立访客 UV 构建五级漏斗：`visit -> view -> cart -> order -> pay` | `visit_uv = 0` 时返回 `0.0` |
| `retention_rate` | **新增用户队列留存率** | % | $\frac{\text{Cohort Active UV on } (d + N)}{\text{Cohort New UV on } d}, N \in \{1,3,7\}$ | 以用户在观测全集（或所选渠道集）的首次活跃日 `min(event_date)` 作为新增队列日 $d$；第 $d+N$ 日产生任意有效事件即计为留存 | **窗口成熟度保护**：若 $d + N > \max(\text{observed\_date})$，标记为 `None`（未到期），不参与均值计算，防止近几日未到期队列拉低整体留存均值 |

---

## 二、异常检测口径与告警分级

平台对全局 (`ALL`) 及各细分获客渠道每日指标序列执行四重互补规则扫描：

1. **周同比下跌告警 (`WoW_DROP_ALERT`)**：
   - 公式：$\frac{\text{GMV}_t - \text{GMV}_{t-7}}{\text{GMV}_{t-7}} \le -20\%$
   - 设计考量：电商与内容渠道存在显著周末波峰效应，与上周同星期对比可消除“周日到周一自然回落”导致的误报。跌幅超过阈值 1.5 倍（即 $\le -30\%$）升级为 `HIGH` 高危等级。
2. **日环比骤降告警 (`DoD_DROP_ALERT`)**：
   - 公式：$\frac{\text{GMV}_t - \text{GMV}_{t-1}}{\text{GMV}_{t-1}} \le -25\%$
   - 季节性抑制：若当日存在 $t-7$ 基线且周同比跌幅在 $10\%$ 以内，判定为正常周期性回落，自动抑制日环比误报。
3. **转化率安全红线告警 (`THRESHOLD_MIN_CONVERSION`)**：
   - 公式：当日 `visit_uv >= 30` 且 `conversion_rate < 3.0%`
   - 设计考量：附加最低样本量门槛 (`UV >= 30`) 过滤冷门渠道小样本随机噪声；低于红线 70%（即 `< 2.1%`）标记为 `HIGH`（常见于支付接口异常、落地页失效或直播间挂车链接故障）。
4. **滑动窗口统计突增告警 (`ZSCORE_SPIKE_ALERT`)**：
   - 公式：基于前 7 日（不含当日 $t$，防止异常点污染自身均值方差）计算 $Z = \frac{\text{GMV}_t - \mu_{t-7..t-1}}{\sigma_{t-7..t-1}} \ge 2.2$
   - 用途：自动捕捉大促爆量或达人带货破峰，提示运营团队及时复盘流量归因与库存水位。
