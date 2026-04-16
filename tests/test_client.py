import json
from urllib.parse import parse_qs, urlparse

import pytest

from sme_monitor.client import ApiClient
from sme_monitor.config import Config


def make_config(tmp_path):
    return Config(
        authorization="Bearer token",
        smtp_host="smtp.example.com",
        smtp_port=587,
        smtp_user="user",
        smtp_password="password",
        smtp_from="from@example.com",
        smtp_to=["to@example.com"],
        state_path=tmp_path / "state.json",
        max_pages=5,
    )


def payload(rows, total_count):
    return {
        "code": 200,
        "message": "操作成功",
        "data": {
            "tableList": {
                "result": {
                    "data": rows,
                    "totalCount": total_count,
                }
            }
        },
    }


def test_client_fetches_multiple_pages(tmp_path):
    calls = []

    def requester(url, headers, timeout):
        query = parse_qs(urlparse(url).query)
        page_num = int(query["pageNum"][0])
        calls.append(page_num)
        if page_num == 1:
            data = payload(
                [
                    {"unid": "d1", "enterpriseUnid": "e1", "enterpriseName": "A"},
                    {"unid": "d2", "enterpriseUnid": "e2", "enterpriseName": "B"},
                ],
                3,
            )
        else:
            data = payload(
                [{"unid": "d3", "enterpriseUnid": "e3", "enterpriseName": "C"}],
                3,
            )
        return 200, json.dumps(data)

    client = ApiClient(make_config(tmp_path), requester=requester)

    records, total_count = client.fetch_records()

    assert calls == [1, 2]
    assert total_count == 3
    assert [record.enterprise_name for record in records] == ["A", "B", "C"]

