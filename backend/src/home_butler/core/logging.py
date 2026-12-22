import json
import logging
import re
from contextvars import ContextVar
from datetime import UTC, datetime

# Set per request so every log line of that request carries the same id
request_id = ContextVar("request_id", default=None)


# --------------------------------------------------
# 1. ADD THE REQUEST ID TO EVERY LOG LINE
# --------------------------------------------------


def add_request_id(record):
    record.request_id = request_id.get() or "-"
    return True


# --------------------------------------------------
# 2. KEEP SECRETS OUT OF THE LOGS
# --------------------------------------------------

# Telegram puts the bot token in every request URL (https://api.telegram.org/bot<token>/...)
BOT_TOKEN = re.compile(r"bot\d+:[A-Za-z0-9_-]+")

# HTTP libraries log every request URL at INFO; only their warnings are kept
NOISY_LOGGERS = ("httpx", "httpx2", "httpcore")


def hide_secrets(record):
    message = record.getMessage()
    hidden = BOT_TOKEN.sub("bot<hidden>", message)
    if hidden != message:
        record.msg = hidden
        record.args = None
    return True


# --------------------------------------------------
# 3. JSON LOGS (one JSON object per line, for production)
# --------------------------------------------------


class JsonFormatter(logging.Formatter):
    def format(self, record):
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        entry.update(getattr(record, "fields", {}))
        if record.exc_info:
            entry["error"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


# --------------------------------------------------
# 4. SET UP LOGGING
# --------------------------------------------------


def configure_logging(level, json_logs):
    handler = logging.StreamHandler()
    handler.addFilter(add_request_id)
    handler.addFilter(hide_secrets)

    if json_logs:
        handler.setFormatter(JsonFormatter())
    else:
        text_format = "%(asctime)s %(levelname)-7s [%(request_id)s] %(name)s: %(message)s"
        handler.setFormatter(logging.Formatter(text_format))

    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
