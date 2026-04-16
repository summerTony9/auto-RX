import json

from sme_monitor.client import ApiError, AuthExpiredError
from sme_monitor.config import Config
from sme_monitor.models import DemandRecord
from sme_monitor.monitor import Monitor
from sme_monitor.notifier import EmailNotificationError, build_new_companies_body
from sme_monitor.state import StateStore


def make_config(tmp_path, **overrides):
    values = dict(
        authorization="Bearer token",
        smtp_host="smtp.example.com",
        smtp_port=587,
        smtp_user="user",
        smtp_password="password",
        smtp_from="from@example.com",
        smtp_to=["to@example.com"],
        state_path=tmp_path / "state.json",
        error_notify_cooldown_seconds=3600,
        send_baseline=False,
    )
    values.update(overrides)
    return Config(**values)


def record(
    enterprise_unid="e1",
    enterprise_name="大有平控（北京）咨询有限公司",
    demand_unid="d1",
    contact_name="毛迎凌",
    contact_phone="13910109689",
):
    return DemandRecord(
        demand_unid=demand_unid,
        enterprise_unid=enterprise_unid,
        enterprise_name=enterprise_name,
        contact_name=contact_name,
        contact_phone=contact_phone,
        region="朝阳区",
        amount="100",
        term="12个月",
        guarantee="信用",
        demand_date="2026-04-03 15:18:33",
        status="待处理",
    )


class FakeClient:
    def __init__(self, records=None, exc=None, total=0):
        self.records = records or []
        self.exc = exc
        self.total = total or len(self.records)

    def fetch_records(self):
        if self.exc:
            raise self.exc
        return self.records, self.total


class FakeNotifier:
    def __init__(self, fail_new=False):
        self.new_batches = []
        self.errors = []
        self.offline_alerts = []
        self.recoveries = []
        self.fail_new = fail_new

    def send_new_companies(self, records):
        if self.fail_new:
            raise EmailNotificationError("smtp down")
        self.new_batches.append(records)

    def send_error(self, title, details):
        self.errors.append((title, details))

    def send_offline(
        self,
        title,
        details,
        consecutive_failures,
        offline_since,
        checked_at,
    ):
        self.offline_alerts.append(
            (title, details, consecutive_failures, offline_since, checked_at)
        )

    def send_recovery(self, offline_since, recovered_at, fetched_count, total_count):
        self.recoveries.append(
            (offline_since, recovered_at, fetched_count, total_count)
        )


def build_monitor(tmp_path, client, notifier, **config_overrides):
    config = make_config(tmp_path, **config_overrides)
    return Monitor(
        config=config,
        client=client,
        store=StateStore(config.state_path),
        notifier=notifier,
        now_func=lambda: "2026-04-16T10:00:00Z",
    )


def load_state(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_first_run_creates_baseline_without_email(tmp_path):
    notifier = FakeNotifier()
    monitor = build_monitor(tmp_path, FakeClient([record()]), notifier)

    result = monitor.run_once()

    assert result.success is True
    assert result.baseline_created is True
    assert notifier.new_batches == []
    state = load_state(monitor.config.state_path)
    assert "enterprise:e1" in state["seen_companies"]


def test_first_run_can_send_baseline_email(tmp_path):
    notifier = FakeNotifier()
    monitor = build_monitor(
        tmp_path,
        FakeClient([record()]),
        notifier,
        send_baseline=True,
    )

    result = monitor.run_once()

    assert result.success is True
    assert result.baseline_created is True
    assert len(notifier.new_batches) == 1
    assert notifier.new_batches[0][0].contact_name == "毛迎凌"


def test_new_enterprise_sends_email_and_updates_state(tmp_path):
    notifier = FakeNotifier()
    monitor = build_monitor(tmp_path, FakeClient([record()]), notifier)
    monitor.run_once()

    monitor.client = FakeClient(
        [
            record(),
            record(enterprise_unid="e2", enterprise_name="新公司", demand_unid="d2"),
        ]
    )
    result = monitor.run_once()

    assert result.new_count == 1
    assert len(notifier.new_batches) == 1
    assert notifier.new_batches[0][0].enterprise_name == "新公司"
    state = load_state(monitor.config.state_path)
    assert "enterprise:e2" in state["seen_companies"]


def test_email_body_contains_contact_name_and_phone():
    body = build_new_companies_body([record()], "https://example.com")

    assert "联系人姓名：毛迎凌" in body
    assert "联系电话：13910109689" in body


def test_same_enterprise_new_demand_does_not_notify(tmp_path):
    notifier = FakeNotifier()
    monitor = build_monitor(tmp_path, FakeClient([record()]), notifier)
    monitor.run_once()

    monitor.client = FakeClient(
        [
            record(demand_unid="d2", contact_name="另一个联系人"),
        ]
    )
    result = monitor.run_once()

    assert result.new_count == 0
    assert notifier.new_batches == []


def test_missing_enterprise_unid_uses_enterprise_name_for_dedup(tmp_path):
    notifier = FakeNotifier()
    first = record(enterprise_unid="", enterprise_name="  测试 公司 ", demand_unid="d1")
    monitor = build_monitor(tmp_path, FakeClient([first]), notifier)
    monitor.run_once()

    second = record(enterprise_unid="", enterprise_name="测试公司", demand_unid="d2")
    monitor.client = FakeClient([second])
    result = monitor.run_once()

    assert result.new_count == 0
    assert notifier.new_batches == []


def test_email_failure_does_not_update_new_company_state(tmp_path):
    notifier = FakeNotifier()
    monitor = build_monitor(tmp_path, FakeClient([record()]), notifier)
    monitor.run_once()

    monitor.notifier = FakeNotifier(fail_new=True)
    monitor.client = FakeClient(
        [record(enterprise_unid="e2", enterprise_name="新公司", demand_unid="d2")]
    )
    result = monitor.run_once()

    assert result.success is False
    state = load_state(monitor.config.state_path)
    assert "enterprise:e2" not in state["seen_companies"]


def test_auth_expired_does_not_update_seen_and_sends_error(tmp_path):
    notifier = FakeNotifier()
    monitor = build_monitor(tmp_path, FakeClient([record()]), notifier)
    monitor.run_once()

    monitor.client = FakeClient(exc=AuthExpiredError("请先进行登录"))
    result = monitor.run_once()

    assert result.success is False
    assert notifier.offline_alerts == [
        (
            "登录态失效",
            "请先进行登录",
            1,
            "2026-04-16T10:00:00Z",
            "2026-04-16T10:00:00Z",
        )
    ]
    state = load_state(monitor.config.state_path)
    assert list(state["seen_companies"]) == ["enterprise:e1"]
    assert state["last_error_at"] == "2026-04-16T10:00:00Z"
    assert state["consecutive_failures"] == 1
    assert state["offline_notified_at"] == "2026-04-16T10:00:00Z"


def test_api_error_sends_offline_notification(tmp_path):
    notifier = FakeNotifier()
    monitor = build_monitor(tmp_path, FakeClient([record()]), notifier)
    monitor.run_once()

    monitor.client = FakeClient(exc=ApiError("timed out"))
    result = monitor.run_once()

    assert result.success is False
    assert notifier.offline_alerts[0][0] == "接口请求失败"
    assert notifier.offline_alerts[0][1] == "timed out"


def test_first_success_after_initial_auth_error_still_creates_baseline(tmp_path):
    notifier = FakeNotifier()
    monitor = build_monitor(
        tmp_path,
        FakeClient(exc=AuthExpiredError("请先进行登录")),
        notifier,
    )
    first_result = monitor.run_once()

    assert first_result.success is False
    assert notifier.offline_alerts[0][0] == "登录态失效"

    monitor.client = FakeClient([record()])
    second_result = monitor.run_once()

    assert second_result.success is True
    assert second_result.baseline_created is True
    assert notifier.new_batches == []
    assert notifier.recoveries == [
        ("2026-04-16T10:00:00Z", "2026-04-16T10:00:00Z", 1, 1)
    ]
    state = load_state(monitor.config.state_path)
    assert "enterprise:e1" in state["seen_companies"]
    assert state["consecutive_failures"] == 0
    assert state["offline_since"] is None
    assert state["offline_notified_at"] is None


def test_offline_notification_not_repeated_before_cooldown(tmp_path):
    notifier = FakeNotifier()
    monitor = build_monitor(tmp_path, FakeClient([record()]), notifier)
    monitor.run_once()

    monitor.client = FakeClient(exc=AuthExpiredError("请先进行登录"))
    monitor.run_once()
    monitor.run_once()

    assert len(notifier.offline_alerts) == 1
    state = load_state(monitor.config.state_path)
    assert state["consecutive_failures"] == 2


def test_offline_threshold_can_delay_notification(tmp_path):
    notifier = FakeNotifier()
    monitor = build_monitor(
        tmp_path,
        FakeClient([record()]),
        notifier,
        offline_failure_threshold=2,
    )
    monitor.run_once()

    monitor.client = FakeClient(exc=AuthExpiredError("请先进行登录"))
    monitor.run_once()
    assert notifier.offline_alerts == []

    monitor.run_once()
    assert len(notifier.offline_alerts) == 1
    assert notifier.offline_alerts[0][2] == 2


def test_missing_contact_fields_render_as_not_provided():
    body = build_new_companies_body(
        [record(contact_name="", contact_phone="")],
        "https://example.com",
    )

    assert "联系人姓名：未提供" in body
    assert "联系电话：未提供" in body


def test_contact_fields_can_be_read_from_nested_enterprise_info():
    parsed = DemandRecord.from_api(
        {
            "unid": "d1",
            "enterpriseUnid": "e1",
            "enterpriseName": "测试公司",
            "enterpriseInfo": {
                "contactName": "毛迎凌",
                "contactPhone": "13910109689",
                "regionName": "朝阳区",
            },
        }
    )

    assert parsed.contact_name == "毛迎凌"
    assert parsed.contact_phone == "13910109689"
    assert parsed.region == "朝阳区"
