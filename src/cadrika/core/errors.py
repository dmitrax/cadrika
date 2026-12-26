"""The one kind of error a caller sees: what happened, what to do, whether it was applied."""


class CadrikaError(Exception):
    """`applied` is None when nobody can tell."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        retryable: bool = False,
        applied: bool | None = False,
        details: list[dict] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.retryable = retryable
        self.applied = applied
        self.details = details or []

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "hint": self.hint,
            "retryable": self.retryable,
            "applied": self.applied,
            "details": self.details,
        }
