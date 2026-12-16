"""A number as printed in a paper, and when it matches a value."""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections.abc import Mapping
from dataclasses import dataclass, replace
from decimal import Decimal

# A number not glued to a word, a path or a command: `123d0d04`, `3.0cm`, `RQ1` and `\\2` are not
# numbers. The lookahead refuses a trailing `.x`/`,x`, so backtracking cannot cut `3.0cm` to `3`.
# A minus sign (`-` or `−`) right before it is its sign, unless the sign is itself glued to a word,
# a number or another dash: `10-20`, `10--20` and `GPT-4` print no negative number. Groups: sign,
# integer part, fraction.
SIGN = r"(?:(?<![\w.\\/)\]%\-−–])([-−])(?=\d))?"
NUMBER = SIGN + r"(?<![\w.\\/])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?![.,]?\w)"
# A number that names a part of a document, not a quantity: "Section 4.3", "Table~1", "p. 107".
PART = re.compile(
    r"\b(?:sections?|sec\.|tables?|tab\.|figures?|fig\.|definitions?|equations?|eq\.|appendix"
    r"|chapters?|ch\.|pages?|pp?\.)(?:\s|~)*\d+(?:\.\d+)*(?:\s*[-–]\s*\d+)?",
    re.IGNORECASE)
# The neighbours of a printed number that measure how often a number matches results by chance.
NEIGHBOURS = 100
PRINTED = re.compile(r"\s*([-−])?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*(\\?%)?\s*")


@dataclass(frozen=True)
class Num:
    """A printed number: `text` as in the paper, `value` without separators, d `decimals`."""

    file: str
    line: int
    text: str
    value: Decimal
    decimals: int
    percent: bool

    @property
    def key(self) -> tuple[Decimal, int, bool]:
        """What makes two printed numbers the same number (`1,204` and `1204`)."""
        return (self.value, self.decimals, self.percent)


def make(file: str, line: int, text: str, integer: str, frac: str | None, percent: bool,
         sign: str | None = None) -> Num:
    digits = integer.replace(",", "") + (frac or "")
    value = -Decimal(digits) if sign else Decimal(digits)
    return Num(file, line, text, value, len(frac) - 1 if frac else 0, percent)


def parse(text: str) -> Num | None:
    """Parse a value written in `osaudit.toml` (`"1,204"`, `"80.3%"`, `"80.3\\%"`, `"-0.19"`)."""
    m = PRINTED.fullmatch(text)
    if not m:
        return None
    return make("", 0, text.strip(), m.group(2), m.group(3), m.group(4) is not None, m.group(1))


def _half(num: Num) -> Decimal:
    """Half a unit of the last digit of `num`."""
    return Decimal(5) * Decimal(10) ** -(num.decimals + 1)


def _value(x: tuple[Decimal, str]) -> Decimal:
    return x[0]


def close(num: Num, v: Decimal) -> bool:
    """`num` is `v` printed with its decimals: equal within half a unit of its last digit.

    A plain integer matches only an integral value: `7` is not a rounding of 7.2. A percent
    matches v as a share (100·v), or as a value already in percent when v is not a count (a
    JSON integer): `57.0%` is not the count 57.
    """
    half = _half(num)
    if num.percent:
        in_percent = v.as_tuple().exponent != 0 and abs(num.value - v) <= half
        return abs(num.value - 100 * v) <= half or in_percent
    if num.decimals == 0:
        return v == v.to_integral_value() and v == num.value
    return abs(num.value - v) <= half


def _near(xs: list[tuple[Decimal, str]], x: Decimal, half: Decimal) -> list[tuple[Decimal, str]]:
    return xs[bisect_left(xs, x - half, key=_value):bisect_right(xs, x + half, key=_value)]


def _within(xs: list[tuple[Decimal, str]], x: Decimal, half: Decimal) -> bool:
    i = bisect_left(xs, x - half, key=_value)
    return i < len(xs) and xs[i][0] <= x + half


class Values:
    """Named results values indexed for `close`: `matches(num)` is
    `any(close(num, v) for v in values.values())` in logarithmic time."""

    def __init__(self, values: Mapping[str, Decimal]) -> None:
        self.plain = sorted((v, k) for k, v in values.items())
        self.shares = sorted((100 * v, k) for k, v in values.items())
        self.percents = sorted((v, k) for k, v in values.items() if v.as_tuple().exponent != 0)

    def _lists(self, num: Num) -> list[list[tuple[Decimal, str]]]:
        return [self.shares, self.percents] if num.percent else [self.plain]

    def matches(self, num: Num) -> bool:
        # A plain integer matches only an equal value: no half unit.
        half = Decimal(0) if num.decimals == 0 and not num.percent else _half(num)
        return any(_within(xs, num.value, half) for xs in self._lists(num))

    def names(self, num: Num) -> list[str]:
        """The names of the values that `num` matches, the closest first."""
        half = Decimal(0) if num.decimals == 0 and not num.percent else _half(num)
        near: dict[str, Decimal] = {}
        for xs in self._lists(num):
            for x, k in _near(xs, num.value, half):
                d = abs(x - num.value)
                near[k] = min(d, near.get(k, d))
        return sorted(near, key=lambda k: (near[k], k))

    def neighbours_matched(self, num: Num) -> int:
        """How many of the NEIGHBOURS numbers printed as `num` is (same decimals, same percent
        sign) nearest to it, and of its sign, match a value: the matches a printed number would
        get by chance. Near NEIGHBOURS, a match of `num` traces nothing."""
        step = Decimal(10) ** -num.decimals
        k = int(num.value / step)
        if num.value < 0:
            start = min(0, k + NEIGHBOURS // 2) - NEIGHBOURS
        else:
            start = max(0, k - NEIGHBOURS // 2)
        return sum(self.matches(replace(num, value=i * step))
                   for i in range(start, start + NEIGHBOURS + 1) if i != k)
