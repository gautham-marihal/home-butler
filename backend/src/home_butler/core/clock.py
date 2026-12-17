from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def utc_now() -> datetime:
    return datetime.now(UTC)


def check_timezone(name: str) -> str:
    """Return `name` if it is a real IANA time zone such as Asia/Kolkata."""
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"Unknown time zone: {name!r}") from exc
    return name


def local_date(now: datetime, timezone: str) -> date:
    """The household's calendar date: servers run on UTC, households do not."""
    return now.astimezone(ZoneInfo(timezone)).date()
