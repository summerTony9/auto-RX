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


def test_client_refreshes_token_after_auth_expired(tmp_path):
    calls = []

    class FakeAuthManager:
        def __init__(self):
            self.authorization = "Bearer expired"
            self.refreshes = 0

        def can_refresh(self):
            return True

        def get_authorization(self):
            return self.authorization

        def refresh_authorization(self):
            self.refreshes += 1
            self.authorization = "Bearer fresh"
            return self.authorization

    def requester(url, headers, timeout):
        calls.append(headers["Authorization"])
        if len(calls) == 1:
            return 401, json.dumps({"code": 401, "message": "请先进行登录"})
        return 200, json.dumps(
            payload(
                [{"unid": "d1", "enterpriseUnid": "e1", "enterpriseName": "A"}],
                1,
            )
        )

    auth_manager = FakeAuthManager()
    client = ApiClient(
        make_config(tmp_path),
        requester=requester,
        auth_manager=auth_manager,
    )

    records, total_count = client.fetch_records()

    assert auth_manager.refreshes == 1
    assert calls == ["Bearer expired", "Bearer fresh"]
    assert total_count == 1
    assert [record.enterprise_name for record in records] == ["A"]
