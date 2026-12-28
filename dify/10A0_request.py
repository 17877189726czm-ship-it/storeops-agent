import json


def main(query):
    return {"request_body": json.dumps({"query": query}, ensure_ascii=False)}
