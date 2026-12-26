import json
import logging
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from home_butler.core.clock import check_timezone, local_date
from home_butler.core.logging import configure_logging, request_id
from home_butler.core.money import to_paise, to_rupees
from home_butler.core.text import name_key

# --------------------------------------------------
# 1. MONEY
# --------------------------------------------------


@pytest.mark.parametrize(
    ("rupees", "paise"),
    [(Decimal("0"), 0), (Decimal("12.5"), 1250), (Decimal("99.99"), 9999), (Decimal("0.005"), 1)],
)
def test_money_round_trips_through_paise(rupees, paise):
    assert to_paise(rupees) == paise


def test_rupees_always_have_two_decimals():
    assert str(to_rupees(1250)) == "12.50"


# --------------------------------------------------
# 2. NAMES
# --------------------------------------------------


def test_name_key_ignores_case_and_spacing():
    assert name_key("  Basmati   RICE ") == "basmati rice"


def test_name_key_refuses_empty_names():
    with pytest.raises(ValueError):
        name_key("   ")


# --------------------------------------------------
# 3. DATES AND TIME ZONES
# --------------------------------------------------


def test_local_date_crosses_midnight_by_zone():
    utc_evening = datetime(2026, 12, 14, 20, 0, tzinfo=UTC)
    assert local_date(utc_evening, "Asia/Kolkata") == date(2026, 12, 15)
    assert local_date(utc_evening, "Europe/London") == date(2026, 12, 14)


def test_check_timezone():
    assert check_timezone("Asia/Kolkata") == "Asia/Kolkata"
    with pytest.raises(ValueError):
        check_timezone("Not/AZone")


# --------------------------------------------------
# 4. LOGGING
# --------------------------------------------------


def test_json_logs_carry_the_request_id(capsys):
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


def test_bot_tokens_never_reach_the_logs(capsys):
    configure_logging("INFO", json_logs=False)
    # A made-up token in the shape Telegram uses (test input)
    url = "https://api.telegram.org/bot123456:TEST-token_value/getMe"
    logging.getLogger("home_butler.test").warning("Request %s failed", url)
    logging.getLogger("httpx").info("HTTP Request: POST %s", url)  # quieted: not shown

    err = capsys.readouterr().err
    assert "TEST-token_value" not in err
    assert "Request https://api.telegram.org/bot<hidden>/getMe failed" in err
    assert "HTTP Request" not in err


def test_server_keeps_no_access_log(monkeypatch):
    # Uvicorn's access log prints whole URLs, and a store's login callback carries a
    # one-time code in its query: it stays off (requests are logged by path instead)
    from home_butler import main

    seen = {}
    monkeypatch.setattr(main.uvicorn, "run", lambda *args, **kwargs: seen.update(kwargs))
    main.run()
    assert seen["access_log"] is False


def test_only_the_last_turns_are_sent_to_the_model():
    from home_butler.agent.conversation import HISTORY_TURNS, recent_history
    from home_butler.db.models import AgentItemKind

    def item(kind, n):
        return SimpleNamespace(kind=kind, payload={"n": n})

    items = []
    for n in range(HISTORY_TURNS + 2):
        items += [item(AgentItemKind.USER, n), item(AgentItemKind.TOOL_CALL, n)]
        items += [item(AgentItemKind.TOOL_OUTPUT, n), item(AgentItemKind.ASSISTANT, n)]
    sent = recent_history(items)
    assert len(sent) == HISTORY_TURNS * 4  # whole turns: a call never loses its output
    assert sent[0] == {"n": 2}
    assert recent_history(items[:8]) == [i.payload for i in items[:8]]  # short: all of it
