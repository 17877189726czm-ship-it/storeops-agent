"""经营问数和周期对比共享的 ECharts 配置，不依赖数据库或模型。"""

# 图表配色（与前端主题一致）
PALETTE = ["#2E6BE6", "#F08A3C", "#12A594", "#8B5CF6", "#E5484D", "#EAB308"]
UP_COLOR = "#E5484D"   # 中式习惯：上升为红
DOWN_COLOR = "#0E9F6E"  # 下降为绿
NEUTRAL_COLOR = "#64748B"


def line_option(title: str, x_labels: list[str], series: list[dict], y_names: tuple[str, str] | None = None, rotate: int = 0) -> dict:
    """折线/柱状组合图：series 项为 {name, type, data, axis, color?, area?}。"""
    has_second = any(s.get("axis", 0) == 1 for s in series)
    x_axis = {
        "type": "category", "data": x_labels, "boundaryGap": any(s.get("type") == "bar" for s in series),
        "axisLabel": {"color": "#64748B", "fontSize": 11, "interval": 0, "rotate": rotate},
        "axisLine": {"lineStyle": {"color": "#E2E8F0"}}, "axisTick": {"show": False},
    }
    y_axes: list[dict] = [{
        "type": "value", "name": (y_names[0] if y_names else ""), "nameTextStyle": {"color": "#94A3B8", "fontSize": 11},
        "axisLabel": {"color": "#64748B", "fontSize": 11}, "splitLine": {"lineStyle": {"color": "#EEF2F7"}},
        "axisLine": {"show": False},
    }]
    if has_second:
        y_axes.append({
            "type": "value", "name": (y_names[1] if y_names and len(y_names) > 1 else ""),
            "nameTextStyle": {"color": "#94A3B8", "fontSize": 11},
            "axisLabel": {"color": "#64748B", "fontSize": 11}, "splitLine": {"show": False}, "axisLine": {"show": False},
        })
    option_series: list[dict] = []
    for i, s in enumerate(series):
        color = s.get("color") or PALETTE[i % len(PALETTE)]
        item: dict = {"name": s["name"], "type": s.get("type", "line"), "data": s["data"], "yAxisIndex": s.get("axis", 0)}
        if s.get("type") == "bar":
            item["barMaxWidth"] = 26
            item["itemStyle"] = {"color": color, "borderRadius": [4, 4, 0, 0]}
        else:
            item["smooth"] = True
            item["symbol"] = "circle"
            item["symbolSize"] = 5
            item["lineStyle"] = {"width": 2.5, "color": color}
            item["itemStyle"] = {"color": color}
            if s.get("area"):
                item["areaStyle"] = {"color": color, "opacity": 0.10}
        option_series.append(item)
    return {
        "backgroundColor": "transparent",
        "title": {"text": title, "left": 0, "top": 0, "textStyle": {"fontSize": 14, "fontWeight": 600, "color": "#0F172A"}},
        "tooltip": {"trigger": "axis"},
        "legend": {"top": 0, "right": 0, "icon": "roundRect", "itemWidth": 12, "itemHeight": 6, "textStyle": {"color": "#64748B", "fontSize": 11}},
        "grid": {"left": 8, "right": 16, "top": 48, "bottom": 8, "containLabel": True},
        "xAxis": x_axis,
        "yAxis": y_axes,
        "series": option_series,
    }


def vertical_bar_option(title: str, categories: list[str], series: list[dict], y_name: str = "", rotate: int = 0) -> dict:
    """分组柱状图（多指标同轴，如各区域对比）。series 项为 {name, data, color?}。"""
    return {
        "backgroundColor": "transparent",
        "title": {"text": title, "left": 0, "top": 0, "textStyle": {"fontSize": 14, "fontWeight": 600, "color": "#0F172A"}},
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}},
        "legend": {"top": 0, "right": 0, "icon": "roundRect", "itemWidth": 12, "itemHeight": 6, "textStyle": {"color": "#64748B", "fontSize": 11}},
        "grid": {"left": 8, "right": 16, "top": 48, "bottom": 8, "containLabel": True},
        "xAxis": {
            "type": "category", "data": categories,
            "axisLabel": {"color": "#64748B", "fontSize": 11, "interval": 0, "rotate": rotate},
            "axisLine": {"lineStyle": {"color": "#E2E8F0"}}, "axisTick": {"show": False},
        },
        "yAxis": {
            "type": "value", "name": y_name, "nameTextStyle": {"color": "#94A3B8", "fontSize": 11},
            "axisLabel": {"color": "#64748B", "fontSize": 11}, "splitLine": {"lineStyle": {"color": "#EEF2F7"}}, "axisLine": {"show": False},
        },
        "series": [
            {
                "name": s["name"], "type": "bar", "data": s["data"], "barMaxWidth": 28,
                "itemStyle": {"color": s.get("color") or PALETTE[i % len(PALETTE)], "borderRadius": [4, 4, 0, 0]},
            }
            for i, s in enumerate(series)
        ],
    }


def horizontal_bar_option(title: str, names: list[str], values: list[float], colors: list[str] | None = None, unit: str = "") -> dict:
    """横向条形图：用于门店排行与异动拆解（按传入顺序从上到下展示）。"""
    data = []
    for i, v in enumerate(values):
        color = (colors[i] if colors and i < len(colors) else PALETTE[0])
        data.append({"value": round(v, 2), "itemStyle": {"color": color, "borderRadius": [0, 4, 4, 0]}})
    return {
        "backgroundColor": "transparent",
        "title": {"text": title, "left": 0, "top": 0, "textStyle": {"fontSize": 14, "fontWeight": 600, "color": "#0F172A"}},
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}},
        "grid": {"left": 8, "right": 48, "top": 44, "bottom": 8, "containLabel": True},
        "xAxis": {
            "type": "value", "name": unit, "nameTextStyle": {"color": "#94A3B8", "fontSize": 11},
            "axisLabel": {"color": "#64748B", "fontSize": 11}, "splitLine": {"lineStyle": {"color": "#EEF2F7"}}, "axisLine": {"show": False},
        },
        "yAxis": {
            "type": "category", "data": names, "inverse": True,
            "axisLabel": {"color": "#334155", "fontSize": 11, "width": 150, "overflow": "truncate"},
            "axisLine": {"lineStyle": {"color": "#E2E8F0"}}, "axisTick": {"show": False},
        },
        "series": [{"type": "bar", "data": data, "barMaxWidth": 20, "label": {"show": True, "position": "right", "color": "#475569", "fontSize": 11}}],
    }


def change_colors(values):
    return [UP_COLOR if v > 0 else DOWN_COLOR if v < 0 else NEUTRAL_COLOR for v in values]
