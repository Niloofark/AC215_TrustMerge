"""Safe conversion of stated USD amounts into plain numbers."""

import re
from decimal import Decimal, InvalidOperation

_NUMBER = re.compile(
    r"^(?:US\$|USD|\$)?\s*(\d{1,3}(?:,\d{3})*|\d+)(?:\.(\d+))?\s*"
    r"(thousand|k|million|m|mn|billion|bn|b|trillion|tn|t)?\s*(?:USD|dollars)?$",
    re.IGNORECASE,
)
_MULTIPLIER = {
    None: Decimal(1),
    "thousand": Decimal(1_000),
    "k": Decimal(1_000),
    "million": Decimal(1_000_000),
    "m": Decimal(1_000_000),
    "mn": Decimal(1_000_000),
    "billion": Decimal(1_000_000_000),
    "bn": Decimal(1_000_000_000),
    "b": Decimal(1_000_000_000),
    "trillion": Decimal(1_000_000_000_000),
    "tn": Decimal(1_000_000_000_000),
    "t": Decimal(1_000_000_000_000),
}


def plain_number(value: str) -> str | None:
    match = _NUMBER.fullmatch(value.strip())
    if not match:
        return None
    try:
        number = Decimal(match.group(1).replace(",", "") + (f".{match.group(2)}" if match.group(2) else ""))
    except InvalidOperation:
        return None
    result = number * _MULTIPLIER[match.group(3).lower() if match.group(3) else None]
    return format(result.normalize(), "f").rstrip("0").rstrip(".") if result % 1 else str(int(result))
