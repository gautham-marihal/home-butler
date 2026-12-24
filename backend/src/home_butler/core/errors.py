# --------------------------------------------------
# 1. APP ERRORS (each one maps to an HTTP status code)
# --------------------------------------------------


class NotFoundError(LookupError):
    # A household, member, item or record that does not exist
    pass


class NotReadyError(ValueError):
    # The request is fine, but the household has not told us enough yet
    pass


class ConflictError(ValueError):
    # The request clashes with what is already saved (a duplicate name or order)
    pass


class TooManyRequestsError(Exception):
    # The same caller asked too often in a short time
    pass
