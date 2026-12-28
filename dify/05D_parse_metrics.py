"""Dify 经营问数响应解析，输入与 HTTP 节点保持一致。"""
import json


def main(status_code: int, body: str) -> dict:
    def error(reason):
        return {"status": "error", "answer": reason, "store_id": ""}

    if status_code in (401, 403):
        return error("接口鉴权失败或查询范围受限，请检查访问配置。")
    if status_code not in (200, 422):
        return error("经营服务暂时不可用，请稍后重试。")
    try:
        payload = json.loads(body)
    except (ValueError, TypeError):
        return error("经营服务未返回有效 JSON。")
    if not isinstance(payload, dict):
        return error("经营服务响应格式异常。")
    if status_code == 422:
        detail = payload.get("detail")
        if payload.get("success") is False and isinstance(detail, str) and detail:
            return error(detail)
        return error("请检查查询参数和经营数据截止日期。")
    data = payload.get("data")
    answer = data.get("answer_md") if isinstance(data, dict) else None
    if payload.get("success") is not True or not isinstance(answer, str) or not answer.strip():
        return error("未获取到有效的经营分析结果。")
    store = data.get("store_id")
    return {"status": "ok", "answer": answer.strip(), "store_id": store if isinstance(store, str) else ""}
