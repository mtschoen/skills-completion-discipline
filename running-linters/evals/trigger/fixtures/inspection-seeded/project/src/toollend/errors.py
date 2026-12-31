"""Errors the desk can be shown."""


class LendingError(Exception):
    """Base class for refusals with a message fit for a volunteer."""


class NotFound(LendingError):
    pass


class NotAvailable(LendingError):
    pass


class BorrowingBlocked(LendingError):
    pass


class DataFileError(LendingError):
    pass
