class NotFoundError(LookupError):
    """A household, member, item or record that does not exist."""


class NotReadyError(ValueError):
    """The request is valid but the household has not given us enough to answer it yet."""


class ConflictError(ValueError):
    """The request clashes with what is already stored (a duplicate name or order)."""
