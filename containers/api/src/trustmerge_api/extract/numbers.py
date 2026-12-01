"""Convert USD or unmarked amounts. The caller checks the currency in the source."""

import re
from decimal import Decimal, InvalidOperation, localcontext

_NUMBER = re.compile(
    r"^(?:US\$|USD|\$)?\s*(\d{1,3}(?:,\d{3})*|\d+)(?:\.(\d+))?\s*"
    r"(thousand|k|million|m|mn|billion|bn|b|trillion|tn|t)?\s*(?:USD)?$",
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
    amount = match.group(1).replace(",", "")
    if fraction := match.group(2):
        amount += f".{fraction}"
    try:
        number = Decimal(amount)
    except InvalidOperation:
        return None
    unit = match.group(3)
    with localcontext() as context:
        context.prec = len(amount) + 13
        plain = format(number * _MULTIPLIER[unit.lower() if unit else None], "f")
    return plain.rstrip("0").rstrip(".") if "." in plain else plain
