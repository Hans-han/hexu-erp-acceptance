"""Independent, nullable CNY line amounts. Header amounts are never copied down to lines."""
from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from jackyun_sync import yuan_cents

MONEY_FIELDS: dict[str, str] = {
    "amount_cents": "customerTotal",
    "sale_cents": "sellTotal",
    "allocated_cents": "shareFavourableAfterFee",
}

MAX_LINE_CENTS = 10**13
MAX_TOTAL_CENTS = (1 << 53) - 1

_UNKNOWN_KEYS: dict[str, str] = {
    "amount_cents": "unknown_amounts",
    "sale_cents": "unknown_sales",
    "allocated_cents": "unknown_allocated",
}


def _parse_cents(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        return None
    try:
        cents = yuan_cents(value, MAX_LINE_CENTS)
    except (ValueError, TypeError, ArithmeticError):
        return None
    return cents


def _parse_gift_flag(value: Any) -> int | None:
    return int(value) if type(value) in (int, str) and value in (0, 1, "0", "1") else None


def line_amounts(currency: Any, item: Mapping[str, Any]) -> dict[str, int | None]:
    if not isinstance(item, Mapping):
        raise TypeError("item must be a mapping")
    is_cny = currency == "CNY"
    result: dict[str, int | None] = {
        key: _parse_cents(item.get(src)) if is_cny else None
        for key, src in MONEY_FIELDS.items()
    }
    g1 = _parse_gift_flag(item.get("isGift"))
    g2 = _parse_gift_flag(item.get("isPlatGift"))
    if g1 == 1 or g2 == 1:
        result["gift"] = 1
    elif g1 == 0 and g2 == 0:
        result["gift"] = 0
    else:
        result["gift"] = None
    return result


def validate_amounts(row: Mapping[str, Any]) -> None:
    for key in MONEY_FIELDS:
        value = row[key]
        if value is not None and (type(value) is not int or not 0 <= value <= MAX_LINE_CENTS):
            raise ValueError("销售单行金额无效")
    if row["gift"] is not None and (type(row["gift"]) is not int or row["gift"] not in (0,1)):
        raise ValueError("销售单赠品标识无效")


class AmountTotals:
    __slots__ = ("_sums", "_unknowns", "_gift_lines", "_unknown_gifts", "_zero_sales")

    def __init__(self) -> None:
        self._sums: dict[str, int] = {key: 0 for key in MONEY_FIELDS}
        self._unknowns: dict[str, int] = {key: 0 for key in MONEY_FIELDS}
        self._gift_lines: int = 0
        self._unknown_gifts: int = 0
        self._zero_sales: int = 0

    def add(self, row: Mapping[str, Any]) -> None:
        # The reader rejects the entire query on any bad row or overflow.
        validate_amounts(row)
        for key in MONEY_FIELDS:
            val = row[key]
            if val is None:
                self._unknowns[key] += 1
            else:
                self._sums[key] += val
                if self._sums[key] > MAX_TOTAL_CENTS:
                    raise OverflowError("金额合计超出可精确显示范围")
        if row["gift"] == 1:
            self._gift_lines += 1
        elif row["gift"] is None:
            self._unknown_gifts += 1
        if row["sale_cents"] == 0:
            self._zero_sales += 1

    def to_dict(self) -> dict[str, int | None]:
        out: dict[str, int | None] = {
            key: None if self._unknowns[key] else self._sums[key]
            for key in MONEY_FIELDS
        }
        for key, unknown_key in _UNKNOWN_KEYS.items():
            out[unknown_key] = self._unknowns[key]
        out["gift_lines"] = self._gift_lines
        out["unknown_gifts"] = self._unknown_gifts
        out["zero_sales"] = self._zero_sales
        return out
