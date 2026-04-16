import argparse
import logging
import sys

from .client import ApiClient
from .config import Config, ConfigError
from .monitor import Monitor
from .notifier import EmailNotificationError, Notifier
from .state import StateStore


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def build_monitor(config: Config) -> Monitor:
    client = ApiClient(config)
    store = StateStore(config.state_path)
    notifier = Notifier(config)
    return Monitor(config=config, client=client, store=store, notifier=notifier)


def main(argv: list[str] | None = None) -> int:
    configure_logging()

    parser = argparse.ArgumentParser(description="SME non-targeted demand monitor")
    parser.add_argument(
        "command",
        nargs="?",
        default="run",
        choices=["run", "run-once", "send-test-email"],
    )
    args = parser.parse_args(argv)

    try:
        config = Config.from_env()
    except ConfigError as exc:
        logging.getLogger(__name__).error("Configuration error: %s", exc)
        return 2

    if args.command == "send-test-email":
        try:
            Notifier(config).send(
                "[SME监控] 测试邮件",
                "这是一封测试邮件。收到此邮件说明 SMTP 配置可用。",
            )
        except EmailNotificationError as exc:
            logging.getLogger(__name__).error("Test email failed: %s", exc)
            return 1
        logging.getLogger(__name__).info("Test email sent")
        return 0

    monitor = build_monitor(config)
    if args.command == "run-once":
        result = monitor.run_once()
        return 0 if result.success else 1

    monitor.run_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())

