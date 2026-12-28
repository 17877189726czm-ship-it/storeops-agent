"""演示用主数据与默认规则配置（集中放置，便于按实际业务调整）。"""
from __future__ import annotations

# 区域 -> 城市（每城 10 家门店，6 区域 x 4 城 x 10 = 240 家）
REGION_CITIES: dict[str, list[str]] = {
    "华东": ["上海", "杭州", "南京", "苏州"],
    "华南": ["广州", "深圳", "厦门", "佛山"],
    "华北": ["北京", "天津", "济南", "石家庄"],
    "华中": ["武汉", "长沙", "郑州", "南昌"],
    "西南": ["成都", "重庆", "昆明", "贵阳"],
    "东北": ["沈阳", "大连", "哈尔滨", "长春"],
}
REGIONS: list[str] = list(REGION_CITIES.keys())

# 店型及其经营特征（订单系数 / 客单价系数 / 节假日敏感度）
STORE_FORMATS: dict[str, dict[str, float]] = {
    "商场店": {"orders_factor": 1.15, "ticket_factor": 1.12},
    "街边店": {"orders_factor": 1.00, "ticket_factor": 0.98},
    "社区店": {"orders_factor": 0.86, "ticket_factor": 0.90},
    "交通枢纽店": {"orders_factor": 0.95, "ticket_factor": 0.95},
}
FORMATS: list[str] = list(STORE_FORMATS.keys())

CITY_LANDMARKS: list[str] = [
    "人民广场", "万达广场", "大学城", "火车站", "高新园区",
    "滨江", "老城中心", "万象城", "体育中心", "科技园",
]

SURNAMES = "王李张刘陈杨黄赵吴周徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾"
GIVEN_NAMES = ["伟", "芳", "娜", "敏", "静", "磊", "强", "洋", "艳", "勇", "军", "杰", "娟", "涛", "明", "超", "秀英", "霞", "平", "刚", "桂英", "建国", "晓东", "海燕", "志强"]

# 食材/包材：名称、类别、单位、单均用量、保质期(天)、目标覆盖天数、采购步长
INGREDIENTS: list[dict] = [
    {"ingredient": "鲜牛肉", "category": "肉禽", "unit": "kg", "usage_per_order": 0.030, "shelf_life_days": 2, "target_coverage_days": 1.5, "unit_cost": 68.0, "step": 0.5},
    {"ingredient": "鸡腿肉", "category": "肉禽", "unit": "kg", "usage_per_order": 0.045, "shelf_life_days": 2, "target_coverage_days": 1.5, "unit_cost": 22.0, "step": 0.5},
    {"ingredient": "大米", "category": "粮油", "unit": "kg", "usage_per_order": 0.090, "shelf_life_days": 30, "target_coverage_days": 5.0, "unit_cost": 6.5, "step": 1.0},
    {"ingredient": "生菜", "category": "蔬果", "unit": "kg", "usage_per_order": 0.035, "shelf_life_days": 2, "target_coverage_days": 1.5, "unit_cost": 7.0, "step": 0.5},
    {"ingredient": "食用油", "category": "粮油", "unit": "L", "usage_per_order": 0.030, "shelf_life_days": 60, "target_coverage_days": 6.0, "unit_cost": 14.0, "step": 1.0},
    {"ingredient": "面粉", "category": "粮油", "unit": "kg", "usage_per_order": 0.020, "shelf_life_days": 20, "target_coverage_days": 5.0, "unit_cost": 5.0, "step": 1.0},
    {"ingredient": "包装餐盒", "category": "包材", "unit": "个", "usage_per_order": 1.10, "shelf_life_days": 180, "target_coverage_days": 5.0, "unit_cost": 0.8, "step": 10.0},
]

# 指标元数据：单位、展示名
METRIC_META: dict[str, dict[str, str]] = {
    "revenue": {"label": "营业额", "unit": "元", "family": "currency"},
    "orders": {"label": "订单量", "unit": "单", "family": "count"},
    "traffic": {"label": "客流", "unit": "人", "family": "count"},
    "avg_ticket": {"label": "客单价", "unit": "元", "family": "currency"},
    "table_turnover": {"label": "翻台率", "unit": "次", "family": "rate"},
    "waste_rate": {"label": "损耗率", "unit": "%", "family": "percent"},
    "conversion_rate": {"label": "成交转化率", "unit": "%", "family": "percent"},
    "revenue_chg": {"label": "营业额变化", "unit": "%", "family": "percent"},
    "orders_chg": {"label": "订单量变化", "unit": "%", "family": "percent"},
    "traffic_chg": {"label": "客流变化", "unit": "%", "family": "percent"},
    "avg_ticket_chg": {"label": "客单价变化", "unit": "%", "family": "percent"},
    "ticket_chg": {"label": "客单价变化", "unit": "%", "family": "percent"},
    "table_turnover_chg": {"label": "翻台率变化", "unit": "%", "family": "percent"},
    "turnover_chg": {"label": "翻台率变化", "unit": "%", "family": "percent"},
    "conversion_chg": {"label": "转化率变化", "unit": "%", "family": "percent"},
    "waste_rate_diff": {"label": "损耗率变化", "unit": "pp", "family": "percent"},
}

# 默认诊断规则：条件全部满足才命中；所有指标均为「当日 vs 前 4 个同星期日均值」
RULE_DEFAULTS: list[dict] = [
    {
        "code": "R_TRAFFIC_DROP",
        "name": "客流下滑型",
        "cause_category": "客流下滑",
        "severity": "中",
        "description": "营业额与客流同步明显下滑，客单价基本持平：问题在“来客数”而非“消费力”。",
        "condition": {
            "all": [
                {"metric": "revenue_chg", "op": "<=", "value": -15},
                {"metric": "traffic_chg", "op": "<=", "value": -10},
                {"metric": "ticket_chg", "op": "between", "value": [-5, 5]},
            ]
        },
        "suggestion": "① 核对商圈客流、竞品促销与周边施工/活动信息；② 检查线上曝光（点评/抖音/美团）与团购核销是否异常；③ 高峰前 30 分钟安排迎宾引流，必要时投放本地生活引流券；④ 连续 3 日未恢复则上报区域运营。",
    },
    {
        "code": "R_TICKET_DROP",
        "name": "客单价下滑型",
        "cause_category": "客单价下滑",
        "severity": "中",
        "description": "客流基本持平但客单价明显下滑，多为折扣叠加、套餐结构变化或高毛利单品售罄。",
        "condition": {
            "all": [
                {"metric": "revenue_chg", "op": "<=", "value": -10},
                {"metric": "ticket_chg", "op": "<=", "value": -8},
                {"metric": "traffic_chg", "op": "between", "value": [-5, 5]},
            ]
        },
        "suggestion": "① 复盘近 3 日折扣、满减与套餐销售结构，排查叠加券；② 检查高毛利单品是否下架或售罄；③ 恢复“主食+小食+饮品”组合推荐话术；④ 临时折扣需按营销规范报区域审批。",
    },
    {
        "code": "R_VOLUME_PRICE_DROP",
        "name": "量价齐跌型",
        "cause_category": "量价齐跌",
        "severity": "高",
        "description": "客流与客单价同时下滑，营业额跌幅通常超过 15%，需当日响应。",
        "condition": {
            "all": [
                {"metric": "revenue_chg", "op": "<=", "value": -15},
                {"metric": "traffic_chg", "op": "<=", "value": -8},
                {"metric": "ticket_chg", "op": "<=", "value": -8},
            ]
        },
        "suggestion": "① 区域运营当日电话或到店复盘，排查周边事件、线上差评与食安投诉；② 检查排班与出品效率是否拖累体验；③ 启动“老客召回+套餐升级”组合动作；④ 次日跟踪客流与客单价是否止跌。",
    },
    {
        "code": "R_PROMO_DEPENDENCE",
        "name": "折扣依赖型",
        "cause_category": "折扣过度",
        "severity": "中",
        "description": "客流上升但客单价明显下滑，营业额未同步增长，提示折扣拉动、毛利承压。",
        "condition": {
            "all": [
                {"metric": "ticket_chg", "op": "<=", "value": -8},
                {"metric": "traffic_chg", "op": ">=", "value": 5},
            ]
        },
        "suggestion": "① 评估在投折扣活动的 ROI 与毛利变化，限制叠加券；② 以套餐升级、加料购替代直接降价；③ 设置折扣审批阈值（低于 8.5 折需区域审批）；④ 关注活动结束后的客流回落。",
    },
    {
        "code": "R_CONVERSION_DROP",
        "name": "转化下滑型",
        "cause_category": "转化下滑",
        "severity": "中",
        "description": "进店客流未降但成交订单下滑，多为高峰等位流失、点单或出餐效率问题。",
        "condition": {
            "all": [
                {"metric": "conversion_chg", "op": "<=", "value": -8},
                {"metric": "traffic_chg", "op": ">=", "value": -5},
                {"metric": "ticket_chg", "op": "between", "value": [-5, 5]},
                {"metric": "revenue_chg", "op": "<=", "value": -8},
            ]
        },
        "suggestion": "① 回看高峰时段等位与出餐时长，检查是否排队流失；② 高峰时段增设点单/取餐支援岗，优化动线；③ 检查收银/POS 与点单设备是否故障；④ 次日同时段对比转化率是否恢复。",
    },
    {
        "code": "R_WASTE_SPIKE",
        "name": "损耗异常型",
        "cause_category": "备货过量/损耗",
        "severity": "中",
        "description": "营业额未明显下滑但损耗率显著高于基线，提示订货过量或效期管理不到位。",
        "condition": {
            "all": [
                {"metric": "waste_rate", "op": ">=", "value": 7.0},
                {"metric": "revenue_chg", "op": ">=", "value": -10},
            ]
        },
        "suggestion": "① 按效期执行先进先出，复核昨日订货量与小批量补货频次；② 对叶菜、鲜肉等短保食材次日缩减订货 10%–15%；③ 核查报损登记是否规范、是否存在未登记损耗；④ 连续 3 日超标纳入店长月度考核。",
    },
]
