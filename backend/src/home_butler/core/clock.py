from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# --------------------------------------------------
# 1. TIME HELPERS
# --------------------------------------------------


def utc_now():
    return datetime.now(UTC)


def check_timezone(name):
    # Only real IANA zones such as Asia/Kolkata are allowed
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ValueError(f"Unknown time zone: {name!r}") from e
    return name


def local_date(now, timezone):
    # Servers run on UTC, but "today" is the household's own date
    return now.astimezone(ZoneInfo(timezone)).date()
