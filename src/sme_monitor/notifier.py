from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from .config import Config
from .models import DemandRecord

LOGGER = logging.getLogger(__name__)


class EmailNotificationError(RuntimeError):
    """Email could not be sent."""


class Notifier:
    def __init__(self, config: Config) -> None:
        self.config = config

    def send_new_companies(self, records: list[DemandRecord]) -> None:
        subject = build_new_companies_subject(len(records))
        body = build_new_companies_body(records, self.config.hall_url)
        self.send(subject, body)

    def send_error(self, title: str, details: str) -> None:
        self.send(build_error_subject(title), build_error_body(title, details))

    def send_offline(
        self,
        title: str,
        details: str,
        consecutive_failures: int,
        offline_since: str | None,
        checked_at: str,
    ) -> None:
        self.send(
            build_offline_subject(title),
            build_offline_body(
                title=title,
                details=details,
                consecutive_failures=consecutive_failures,
                offline_since=offline_since,
                checked_at=checked_at,
            ),
        )

    def send_recovery(
        self,
        offline_since: str | None,
        recovered_at: str,
        fetched_count: int,
        total_count: int,
    ) -> None:
        self.send(
            build_recovery_subject(),
            build_recovery_body(
                offline_since=offline_since,
                recovered_at=recovered_at,
                fetched_count=fetched_count,
                total_count=total_count,
            ),
        )

    def send(self, subject: str, body: str) -> None:
        if self.config.notify_mode == "console":
            print("=" * 80)
            print(subject)
            print("-" * 80)
            print(body.rstrip())
            print("=" * 80)
            return

        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = self.config.smtp_from
        message["To"] = ", ".join(self.config.smtp_to)
        message.set_content(body)

        try:
            if self.config.smtp_mode == "ssl":
                with smtplib.SMTP_SSL(
                    self.config.smtp_host,
                    self.config.smtp_port,
                    timeout=20,
                ) as smtp:
                    self._login_and_send(smtp, message)
            else:
                with smtplib.SMTP(
                    self.config.smtp_host,
                    self.config.smtp_port,
                    timeout=20,
                ) as smtp:
                    if self.config.smtp_mode == "starttls":
                        smtp.starttls()
                    self._login_and_send(smtp, message)
        except Exception as exc:
            raise EmailNotificationError(str(exc)) from exc

        LOGGER.info("Email sent: subject=%s recipients=%s", subject, len(self.config.smtp_to))

    def _login_and_send(self, smtp, message: EmailMessage) -> None:
        if self.config.smtp_user or self.config.smtp_password:
            smtp.login(self.config.smtp_user, self.config.smtp_password)
        smtp.send_message(message)


def build_new_companies_subject(count: int) -> str:
    return f"[SME监控] 新公司出现：{count} 家"


def build_new_companies_body(records: list[DemandRecord], hall_url: str) -> str:
    lines = [
        f"发现 {len(records)} 家新公司出现在非定向需求列表中。",
        "",
        f"原始页面链接：{hall_url}",
        "",
    ]

    for index, record in enumerate(records, start=1):
        lines.extend(
            [
                f"{index}. {record.display(record.enterprise_name)}",
                f"企业名称：{record.display(record.enterprise_name)}",
                f"联系人姓名：{record.display(record.contact_name)}",
                f"联系电话：{record.display(record.contact_phone)}",
                f"企业所在区：{record.display(record.region)}",
                f"融资金额(万元)：{record.display(record.amount)}",
                f"融资期限：{record.display(record.term)}",
                f"担保方式：{record.display(record.guarantee)}",
                f"发布时间：{record.display(record.demand_date)}",
                f"需求状态：{record.display(record.status)}",
                f"需求 ID：{record.display(record.demand_unid)}",
                "",
            ]
        )

    return "\n".join(lines).rstrip() + "\n"


def build_error_subject(title: str) -> str:
    return f"[SME监控] 监控异常：{title}"


def build_error_body(title: str, details: str) -> str:
    return "\n".join(
        [
            f"监控异常：{title}",
            "",
            "处理方式：",
            "1. 如果是登录态失效，请检查 .env 中的 SME_LOGIN_USERNAME/SME_LOGIN_PASSWORD，或手动更新 SME_AUTHORIZATION/SME_COOKIE。",
            "2. 更新后重启容器：docker compose restart monitor",
            "",
            "异常详情：",
            details or "未提供",
            "",
        ]
    )


def build_offline_subject(title: str) -> str:
    return f"[SME监控] 监控掉线：{title}"


def build_offline_body(
    title: str,
    details: str,
    consecutive_failures: int,
    offline_since: str | None,
    checked_at: str,
) -> str:
    return "\n".join(
        [
            f"监控掉线：{title}",
            "",
            f"连续失败次数：{consecutive_failures}",
            f"首次失败时间：{offline_since or '未记录'}",
            f"本次检查时间：{checked_at}",
            "",
            "处理方式：",
            "1. 如果是登录态失效，请检查 .env 中的 SME_LOGIN_USERNAME/SME_LOGIN_PASSWORD。",
            "2. 也可以手动更新服务器 data/authorization.txt 中的 Bearer token 后重启容器。",
            "3. 如果是网络或接口失败，查看日志：docker compose logs -f monitor",
            "",
            "异常详情：",
            details or "未提供",
            "",
        ]
    )


def build_recovery_subject() -> str:
    return "[SME监控] 监控恢复：已恢复正常"


def build_recovery_body(
    offline_since: str | None,
    recovered_at: str,
    fetched_count: int,
    total_count: int,
) -> str:
    return "\n".join(
        [
            "监控已恢复正常。",
            "",
            f"首次失败时间：{offline_since or '未记录'}",
            f"恢复检查时间：{recovered_at}",
            f"本次抓取记录数：{fetched_count}",
            f"接口总记录数：{total_count}",
            "",
        ]
    )
