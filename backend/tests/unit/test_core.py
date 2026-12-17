import json
import logging
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from home_butler.core.clock import check_timezone, local_date
from home_butler.core.logging import configure_logging, request_id
from home_butler.core.money import to_paise, to_rupees
from home_butler.core.text import name_key


@pytest.mark.parametrize(
    ("rupees", "paise"),
    [(Decimal("0"), 0), (Decimal("12.5"), 1250), (Decimal("99.99"), 9999), (Decimal("0.005"), 1)],
)
def test_money_round_trips_through_paise(rupees: Decimal, paise: int) -> None:
    assert to_paise(rupees) == paise


def test_rupees_always_have_two_decimals() -> None:
    assert str(to_rupees(1250)) == "12.50"


def test_name_key_ignores_case_and_spacing() -> None:
    assert name_key("  Basmati   RICE ") == "basmati rice"


def test_name_key_refuses_empty_names() -> None:
    with pytest.raises(ValueError):
        name_key("   ")


def test_local_date_crosses_midnight_by_zone() -> None:
    utc_evening = datetime(2026, 12, 14, 20, 0, tzinfo=UTC)
    assert local_date(utc_evening, "Asia/Kolkata") == date(2026, 12, 15)
    assert local_date(utc_evening, "Europe/London") == date(2026, 12, 14)


def test_check_timezone() -> None:
    assert check_timezone("Asia/Kolkata") == "Asia/Kolkata"
    with pytest.raises(ValueError):
        check_timezone("Not/AZone")


def test_json_logs_carry_the_request_id(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json_logs=True)
    token = request_id.set("req-42")
    try:
        logging.getLogger("home_butler.test").info("hello %s", "there")
    finally:
        request_id.reset(token)

    entry = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert entry["message"] == "hello there"
    assert entry["request_id"] == "req-42"
    assert entry["level"] == "INFO"
