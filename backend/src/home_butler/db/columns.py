from datetime import UTC

from sqlalchemy import DateTime
from sqlalchemy.types import TypeDecorator

# --------------------------------------------------
# 1. UTC DATE-TIME COLUMN
# --------------------------------------------------

# SQLite drops time zones, so this column stores UTC and always reads it back with UTC.
# Without it, comparing a stored expiry with utc_now() would fail.


class UTCDateTime(TypeDecorator):
    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Store moments with a time zone")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=UTC)
