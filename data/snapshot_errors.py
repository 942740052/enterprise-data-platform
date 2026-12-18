"""Pipeline diagnostics that are safe to display outside the worker logs."""


class InputRejected(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
