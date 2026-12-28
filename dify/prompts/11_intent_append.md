【多任务请求】
一次要求多项独立经营操作时，intent="multi_task"，tasks 为不重复的任务数组。沿用原 JSON 结构及权限规则。不要把普通单店诊断、单份报告、多个知识问题拆成多项操作。
“昨天华东区哪家店营业额下降最多，为什么？给该店明天的排班和备货建议”对应 ["metric_rank","diagnose","schedule","inventory"]。按实际请求删减任务。排名时 metrics=["revenue"]，dimension="store"，region="华东"，rank_by="change"，sort="asc"，limit=1。门店由排名确定，store_id、store_name 为空，无需追问门店，不得猜测门店编号。店长要求区域排名标记权限冲突。
“诊断 S0001 昨天的营业额并安排明天排班”对应 ["diagnose","schedule"]，metrics=["revenue"]。“给 S0001 明天排班和备货”对应 ["schedule","inventory"]，metrics=[]。单店保留四位数字编号，店长可默认本店。未指定门店的区域用户做单店任务需补充门店编号。
历史排名和诊断用 date_start、date_end，昨天为 current_date 的前一天。排班和备货共用 target_date，明天为 current_date 后一天。两类日期可同时存在。未涉及的日期留空。排班和备货日期不同时请用户分开提问。查库存与生成备货计划要区分。其他任务组合按原意保留任务，不要删除不支持的任务来凑结果。
