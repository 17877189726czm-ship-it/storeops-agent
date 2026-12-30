"""基于经营事实构造提示词、发送流式预览，并核对模型解读中的数字。"""
import json
import re
import time


# 先校验数字，再让前端展示。简短解读的数值由本地表格统一提供。
_NUMBER = re.compile(r"[+−-]?\d+(?:,\d{3})*(?:\.\d+)?[%％]?")
_LABEL = re.compile(r"营业额|销售额|营收|客单价|客流量?|订单量?|损耗率|翻台率|转化率")
_CN_AMOUNT = re.compile(r"[零〇一二两三四五六七八九十百千万亿点]+(?:元|万元|单|人|成)|百分之[零一二三四五六七八九十百]")


def _metric_numbers(text):
    """对照指标和数字的组合，避免把原始回答中的客流、订单或金额互换。"""
    for line in text.splitlines():
        label = None
        for match in re.finditer(f"({_LABEL.pattern})|({_NUMBER.pattern})", line):
            name, value = match.groups()
            if name:
                label = {"销售额":"营业额", "营收":"营业额", "客流量":"客流", "订单量":"订单"}.get(name, name)
            elif label:
                yield label, value


def supported(text, draft, brief):
    if not isinstance(text, str) or not text.strip() or _CN_AMOUNT.search(text):
        return False
    values = _NUMBER.findall(text)
    if brief:
        return not values
    return (set(values).issubset(_NUMBER.findall(draft))
            and set(_metric_numbers(text)).issubset(_metric_numbers(draft)))


def store_prompt(name, day, label, rows):
    focus = next(row for row in rows if row["metric"] == label)
    header = f"**{name}** · {day} {label} **{focus['value']}**"
    if focus["baseline"] == "—":
        header += "，暂无同星期基线。"
    else:
        header += f"，同星期基线 {focus['baseline']}，变化 {focus['change']}。"
    evidence = "，".join(f"{r['metric']}{r['change']}" for r in rows[:4] if r["change"] != "—")
    system = ("为店长写一句解读和一条可执行的核查建议，合计不超过70字。"
              "只用给出的同星期变化，不复述数值，不推断未证实的原因，不输出思考过程。")
    user = f"重点看{label}。相较同星期基线：{evidence or '缺少可比数据'}。"
    return header, system, user


def interpret(gateway, answer_md, facts, scope_note, brief_prompt, *, stream, timings, started):
    """先发可用数据，再返回模型结果。最终发布前由调用方核对完整文本。"""
    # 先发送已按权限取数的本地结果，诊断等意图也需要等待云端解读。
    system = (
        "你是连锁餐饮集团的门店经营分析助手。请把【分析草稿】改写为简洁、专业、结论先行的中文解读："
        "可优化结构与措辞，但必须保留草稿中的全部门店名、数字、时间与口径，不得编造草稿和事实数据中没有的信息。"
        "口径用语必须与草稿一致：草稿说“较同星期基线/较基线/变化”就保留该说法，不得改写成“同比”“环比”“较上周同日”；"
        "只有草稿本身是两段等长周期的对比时才可用“环比上期”。"
        "使用 Markdown（加粗、列表），不超过 350 字。"
    )
    if brief_prompt:
        header, system, user = brief_prompt
    else:
        user = "【分析草稿】\n" + answer_md + "\n\n【事实数据】" + json.dumps(
            facts, ensure_ascii=False, default=str, separators=(",", ":"))
    timings["prompt_chars"] = len(system) + len(user)
    preview = header if brief_prompt else answer_md
    yield {"preview": f"{scope_note}\n\n{preview}" if scope_note else preview}
    tick = time.perf_counter()
    if stream and gateway.active_provider == "dify":
        chunks = gateway.stream_narrative(system, user)
        hold = False
        try:
            while True:
                chunk = next(chunks)
                # 数字可能跨多个分片，遇到数字后只在完整解读通过核对时发布。
                if hold or re.search(r"[\d零〇一二两三四五六七八九十百千万亿]", chunk):
                    hold = True
                    continue
                if timings["first_text_ms"] is None and chunk.strip():
                    timings["first_text_ms"] = round((time.perf_counter()-started)*1000, 2)
                yield {"delta": chunk}
        except StopIteration as done:
            result = done.value
        finally:
            chunks.close()
    else:
        result = gateway.generate_text("qa_narrative", system, user)
    timings["narrative_ms"] = round((time.perf_counter()-tick)*1000, 2)
    return result
