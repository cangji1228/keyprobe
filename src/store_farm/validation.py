from __future__ import annotations

from .models import ExpectedApp


def matches(actual: str, expected: ExpectedApp) -> bool:
    if expected.match == "contains":
        return expected.title.casefold() in actual.casefold()
    return actual.casefold() == expected.title.casefold()
