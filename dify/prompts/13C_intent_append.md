【排名、趋势和周期对比】
保留原 JSON 字段及权限规则。单独排名、趋势、相邻周期对比的 tasks 只包含本次 intent。问排名并分析原因仍保留 multi_task。未提出数值筛选时 condition.metric、condition.operator 为空字符串，condition.value 为 null。
华东区门店排名用 metric_rank，dimension="store"，region="华东"，不预填门店编号。营业额降幅最大用 metrics=["revenue"]，rank_by="change"，sort="asc"，limit=1。营业额最高五家用 rank_by="value"，sort="desc"，limit=5。昨天的起止日期均为 current_date 前一天。
按天看走势用 metric_trend，近七天以 data_end 为截止日，向前共七天。单店保留编号。区域合计趋势用 dimension="none"。
两段紧邻等长周期对比用 metric_compare，date_start 和 date_end 只填较新一期。上周按 current_date 所在周的前一个完整周一到周日计算。对比上周与上上周时仅填上周，后端计算上上周。昨天与前天对比只填昨天。当 current_date 为 2026-12-18 时，上周为 2026-12-07 到 2026-12-13。
不相邻、不等长、同比或不同门店之间的比较请用户补充为同一范围的相邻等长周期，need_clarification=true，不要改写成相邻周期直接查询。
