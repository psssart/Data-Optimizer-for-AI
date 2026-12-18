"""Excel number formats: a spreadsheet cell's value as Excel shows it.

Shared by the core's XLSX inspector, which reads the stored values from the XML, and the engine
adapters that read workbooks with openpyxl. Engines can't import the core, so the shared code
lives in the SDK. Standard library only, and deterministic: names of months and days are always
English and nothing depends on the machine's locale.

``display(value, code)`` applies a format code to a value. ``format_code(fmt_id, custom)`` finds
the code of a cell's ``numFmtId``: the built-in codes that depend on the locale (the short date,
14, and the East Asian date formats) give ISO dates, so the same file always gives the same
text. Behaviour and limits are in docs/formats/xlsx.md.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext
from fractions import Fraction
from typing import Any

CellValue = None | bool | int | float | str | datetime | date | time

GENERAL = "General"
ISO_DATE = "yyyy-mm-dd"
ISO_DATE_TIME = "yyyy-mm-dd h:mm"

# ECMA-376 Part 1, 18.8.30. 5-8 are locale currency formats; like openpyxl and Excel in en-US
# they use the dollar. 14 and 22 are the locale's short date (and time); 27-36 and 50-58 are
# East Asian date formats: all of them are written as ISO dates.
BUILTIN_FORMATS: Mapping[int, str] = {
    0: GENERAL,
    1: "0",
    2: "0.00",
    3: "#,##0",
    4: "#,##0.00",
    5: '"$"#,##0_);("$"#,##0)',
    6: '"$"#,##0_);[Red]("$"#,##0)',
    7: '"$"#,##0.00_);("$"#,##0.00)',
    8: '"$"#,##0.00_);[Red]("$"#,##0.00)',
    9: "0%",
    10: "0.00%",
    11: "0.00E+00",
    12: "# ?/?",
    13: "# ??/??",
    14: ISO_DATE,
    15: "d-mmm-yy",
    16: "d-mmm",
    17: "mmm-yy",
    18: "h:mm AM/PM",
    19: "h:mm:ss AM/PM",
    20: "h:mm",
    21: "h:mm:ss",
    22: ISO_DATE_TIME,
    **{fmt_id: ISO_DATE for fmt_id in (*range(27, 37), *range(50, 59))},
    37: "#,##0 ;(#,##0)",
    38: "#,##0 ;[Red](#,##0)",
    39: "#,##0.00;(#,##0.00)",
    40: "#,##0.00;[Red](#,##0.00)",
    41: '_(* #,##0_);_(* \\(#,##0\\);_(* "-"_);_(@_)',
    42: '_("$"* #,##0_);_("$"* \\(#,##0\\);_("$"* "-"_);_(@_)',
    43: '_(* #,##0.00_);_(* \\(#,##0.00\\);_(* "-"??_);_(@_)',
    44: '_("$"* #,##0.00_);_("$"* \\(#,##0.00\\);_("$"* "-"??_);_(@_)',
    45: "mm:ss",
    46: "[h]:mm:ss",
    47: "mm:ss.0",
    48: "##0.0E+0",
    49: "@",
}

_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
_DAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")

# Excel keeps 15 significant digits; a float's last digits beyond that are not shown anywhere.
_PRECISION = 15
_SECONDS_PER_DAY = 86400
_MS_PER_DAY = _SECONDS_PER_DAY * 1000
# Excel's last date, 9999-12-31, in the 1900 date system.
_MAX_SERIAL = 2958466


@dataclass(frozen=True)
class Displayed:
    """A cell's text as Excel shows it."""

    text: str
    rounded: bool = False
    """The text shows less than the stored value: digits rounded away, a time behind a date-only
    format, a fraction approximated."""
    hidden: bool = False
    """The format shows nothing for this value (an empty section, such as ``;;;``), so ``text``
    is empty although the cell holds a value."""


def format_code(fmt_id: int, custom: Mapping[int, str]) -> str:
    """The format code of a ``numFmtId``: the workbook's own (``numFmts``) before a built-in.

    An id that is neither is shown as General, as Excel does.
    """
    if fmt_id in custom:
        return custom[fmt_id]
    return BUILTIN_FORMATS.get(fmt_id, GENERAL)


def display(value: CellValue, code: str, *, date1904: bool = False) -> Displayed:
    """``value`` as Excel shows it with the format ``code``.

    Numbers are the stored ``float``/``int`` (dates as serial numbers, in the 1904 date system
    when ``date1904``); ``datetime``, ``date`` and ``time``, as openpyxl reads them, are turned
    back into serial numbers. Strings, including error values such as ``#DIV/0!``, are text.
    """
    if value is None:
        return Displayed("")
    if isinstance(value, bool):
        return Displayed("TRUE" if value else "FALSE")
    sections = _sections(code)
    if isinstance(value, str):
        return _display_text(value, sections)
    serial = _to_serial(value, date1904) if isinstance(value, (datetime, date, time)) else value
    if not math.isfinite(serial):
        return Displayed(str(serial))
    section, signed = _pick_section(sections, serial)
    if section is None:
        return Displayed(_general(serial))
    if not section.tokens:
        return Displayed("", hidden=True)
    if section.is_date:
        return _display_date(serial, section, date1904)
    shown = serial if signed else abs(serial)
    return _display_number(shown, section)


FIRST_CUSTOM_FORMAT = 164
"""Ids below this are built-in formats; a workbook's own formats start here."""


def display_cell(cell: Any, *, date1904: bool = False) -> Displayed | None:
    """An openpyxl cell's plain value as Excel shows it, or ``None`` for other cells.

    Duck-typed (``value``, ``data_type``, ``number_format`` and the style's ``numFmtId``), so the
    SDK needs no openpyxl. ``None`` for an empty cell, an error value (``data_type`` ``e``, shown
    as stored) and a value that is not plain, such as rich text: the caller writes those itself.
    """
    value = cell.value
    if value is None or getattr(cell, "data_type", None) == "e":
        return None
    if isinstance(value, timedelta):  # openpyxl's reading of elapsed-time formats ([h]:mm)
        value = value.total_seconds() / _SECONDS_PER_DAY
    elif not isinstance(value, (bool, int, float, str, datetime, date, time)):
        return None
    style = getattr(cell, "_style", None)
    fmt_id = getattr(style, "numFmtId", 0) if style is not None else 0
    # A built-in id gets the SDK's code (the short date 14 as ISO; openpyxl names it mm-dd-yy).
    # openpyxl gives a workbook format whose code is a built-in's text that built-in's id, so
    # such a format is shown as the built-in.
    if fmt_id < FIRST_CUSTOM_FORMAT:
        code = format_code(fmt_id, {})
    else:
        code = str(getattr(cell, "number_format", GENERAL) or GENERAL)
    return display(value, code, date1904=date1904)


# --- Lexing ---------------------------------------------------------------------------------

# A token: ("lit", text), ("gen", ""), ("elapsed", "h"|"m"|"s" letter run), ("ch", one char).
_Token = tuple[str, str]

_CONDITION = re.compile(r"(<=|>=|<>|<|>|=)\s*(-?[0-9.]+(?:[eE][+-]?[0-9]+)?)")
_ELAPSED = re.compile(r"(h+|m+|s+)", re.IGNORECASE)
_DATE_LETTERS = frozenset("ymdhs")


@dataclass(frozen=True)
class _Section:
    tokens: tuple[_Token, ...]
    condition: tuple[str, Decimal] | None
    is_date: bool


def _split_sections(code: str) -> list[str]:
    """Split at ``;`` outside quotes, escapes and brackets."""
    sections: list[str] = []
    current: list[str] = []
    i = 0
    while i < len(code):
        char = code[i]
        if char == '"':
            end = code.find('"', i + 1)
            end = len(code) - 1 if end < 0 else end
            current.append(code[i : end + 1])
            i = end + 1
            continue
        if char in "\\_*" and i + 1 < len(code):
            current.append(code[i : i + 2])
            i += 2
            continue
        if char == "[":
            end = code.find("]", i + 1)
            end = len(code) - 1 if end < 0 else end
            current.append(code[i : end + 1])
            i = end + 1
            continue
        if char == ";":
            sections.append("".join(current))
            current = []
        else:
            current.append(char)
        i += 1
    sections.append("".join(current))
    return sections


def _lex(section: str) -> _Section:
    tokens: list[_Token] = []
    condition: tuple[str, Decimal] | None = None
    i = 0
    while i < len(section):
        char = section[i]
        if char == '"':
            end = section.find('"', i + 1)
            end = len(section) if end < 0 else end
            tokens.append(("lit", section[i + 1 : end]))
            i = end + 1
        elif char == "\\" and i + 1 < len(section):
            tokens.append(("lit", section[i + 1]))
            i += 2
        elif char == "_" and i + 1 < len(section):
            tokens.append(("lit", " "))  # a space as wide as the next character
            i += 2
        elif char == "*" and i + 1 < len(section):
            # Repeats the next character to fill the column's width; the width is layout, so
            # it stands for the gap it makes, one space.
            tokens.append(("lit", " "))
            i += 2
        elif char == "[":
            end = section.find("]", i + 1)
            end = len(section) if end < 0 else end
            inner = section[i + 1 : end]
            i = end + 1
            if _ELAPSED.fullmatch(inner):
                tokens.append(("elapsed", inner.lower()))
            elif inner.startswith("$"):
                # [$€-407]: a currency symbol and a locale; [$-409]: only a locale.
                symbol = inner[1:].split("-", 1)[0]
                if symbol:
                    tokens.append(("lit", symbol))
            elif match := _CONDITION.fullmatch(inner.strip()):
                condition = (match.group(1), Decimal(match.group(2)))
            # Colours ([Red], [Color10]) and other modifiers change no text.
        elif section[i : i + 7].lower() == "general":
            tokens.append(("gen", ""))
            i += 7
        else:
            tokens.append(("ch", char))
            i += 1
    is_date = any(
        kind == "elapsed" or (kind == "ch" and text.lower() in _DATE_LETTERS)
        for kind, text in tokens
    )
    return _Section(tuple(tokens), condition, is_date)


def _sections(code: str) -> list[_Section]:
    return [_lex(section) for section in _split_sections(code or GENERAL)]


def _pick_section(sections: list[_Section], value: float) -> tuple[_Section | None, bool]:
    """The section for a number, and whether it shows the value's minus sign itself.

    Without conditions: positive and zero use the first section (zero the third, when there is
    one), negative numbers the second, which shows the value without its sign. With conditions
    the first section whose condition holds is used, else the next one without a condition.
    """
    numeric = sections[:3]
    if any(section.condition for section in numeric):
        for section in numeric:
            if section.condition and _holds(section.condition, value):
                return section, not (value < 0 and section is not numeric[0])
        for section in numeric:
            if section.condition is None:
                return section, True
        return None, True
    if value < 0 and len(numeric) >= 2:
        return numeric[1], False
    if value == 0 and len(numeric) >= 3:
        return numeric[2], True
    return numeric[0], True


def _holds(condition: tuple[str, Decimal], value: float) -> bool:
    operator, bound = condition
    number = _decimal(value)
    return {
        "<": number < bound,
        ">": number > bound,
        "=": number == bound,
        "<=": number <= bound,
        ">=": number >= bound,
        "<>": number != bound,
    }[operator]


# --- Text -----------------------------------------------------------------------------------


def _display_text(value: str, sections: list[_Section]) -> Displayed:
    """Text uses the fourth section, or a single section with ``@``; otherwise it is shown as is."""
    if len(sections) >= 4:
        section = sections[3]
    elif len(sections) == 1 and ("ch", "@") in sections[0].tokens:
        section = sections[0]
    else:
        return Displayed(value)
    parts: list[str] = []
    for kind, text in section.tokens:
        if kind == "ch" and text == "@":
            parts.append(value)
        elif kind == "lit" or kind == "ch":
            parts.append(text)
    return Displayed("".join(parts).strip())


# --- General --------------------------------------------------------------------------------


def _decimal(value: float) -> Decimal:
    """The value with Excel's 15 significant digits, so float noise (0.1 + 0.2) is not shown."""
    if isinstance(value, int):
        return Decimal(value)
    return Decimal(f"{value:.{_PRECISION}g}")


def _general(value: float) -> str:
    """General: up to 15 significant digits, scientific notation outside 1E-9 .. 1E+15.

    Excel also cuts General to the column's width; a width is layout, so it is not applied.
    """
    number = _decimal(value)
    if number == 0:
        return "0"
    magnitude = abs(number)
    if Decimal("1e-9") <= magnitude < Decimal("1e15"):
        text = f"{number.normalize():f}"
        return text
    mantissa, exponent = f"{number.normalize():E}".split("E")
    sign = "-" if exponent.startswith("-") else "+"
    return f"{mantissa}E{sign}{abs(int(exponent)):02d}"


# --- Numbers --------------------------------------------------------------------------------

_DIGIT_PLACEHOLDERS = frozenset("0#?")


def _display_number(value: float, section: _Section) -> Displayed:
    tokens = list(section.tokens)
    chars = [text for kind, text in tokens if kind == "ch"]
    if "/" in chars and _fraction_layout(tokens) is not None:
        return _display_fraction(value, tokens)
    exponent_at = next(
        (
            i
            for i, (kind, text) in enumerate(tokens)
            if kind == "ch"
            and text in "Ee"
            and i + 1 < len(tokens)
            and tokens[i + 1] in (("ch", "+"), ("ch", "-"))
        ),
        None,
    )
    if exponent_at is not None:
        return _display_scientific(value, tokens, exponent_at)
    return _display_plain(value, tokens)


def _number_parts(tokens: list[_Token]) -> tuple[list[_Token], list[_Token], bool, int, int]:
    """Split a plain number section into integer and decimal tokens.

    Returns the integer tokens, the decimal tokens (``None`` decimal point means none), whether
    a decimal point is there, the thousands scaling (commas right after the last integer digit)
    and the count of ``%``.
    """
    integer: list[_Token] = []
    decimals: list[_Token] = []
    point = False
    percent = 0
    for token in tokens:
        kind, text = token
        if kind == "ch" and text == "%":
            percent += 1
            (decimals if point else integer).append(("lit", "%"))
        elif kind == "ch" and text == "." and not point:
            point = True
        else:
            (decimals if point else integer).append(token)
    # Commas after the last digit placeholder scale by 1,000 each: at the end of the integer
    # part without a decimal point ("#,##0,"), else after the decimals ("0.0,,").
    part = decimals if point else integer
    last_digit = max(
        (i for i, (kind, text) in enumerate(part) if kind == "ch" and text in "0#?"),
        default=-1,
    )
    scaling = 0
    for j in range(last_digit + 1, len(part)):
        if part[j] == ("ch", ","):
            scaling += 1
            part[j] = ("lit", "")
    return integer, decimals, point, scaling, percent


def _display_plain(value: float, tokens: list[_Token]) -> Displayed:
    integer, decimal_tokens, point, scaling, percent = _number_parts(tokens)
    has_placeholder = any(
        kind == "ch" and text in _DIGIT_PLACEHOLDERS for kind, text in integer + decimal_tokens
    )
    has_general = any(kind == "gen" for kind, _ in tokens)
    if not has_placeholder and not has_general:
        # Only literals: a section such as "-" shows its text for any value.
        text = "".join(text for kind, text in tokens if kind in ("lit", "ch"))
        return Displayed(text.strip(), rounded=value != 0)
    if has_general and not has_placeholder:
        parts = [
            _general(value) if kind == "gen" else text
            for kind, text in tokens
            if kind in ("lit", "ch", "gen")
        ]
        return Displayed("".join(parts).strip())

    number = _decimal(value) * (Decimal(100) ** percent) / (Decimal(1000) ** scaling)
    places = sum(1 for kind, text in decimal_tokens if kind == "ch" and text in "0#?")
    rounded_number = _round(number, places)
    negative = rounded_number < 0 or (rounded_number == 0 and number < 0)
    magnitude = abs(rounded_number)
    whole = int(magnitude)
    fraction_digits = f"{magnitude - whole:.{places}f}"[2:] if places else ""

    grouping = any(
        token == ("ch", ",") and _between_placeholders(integer, i)
        for i, token in enumerate(integer)
    )
    integer_text = _fill_integer(integer, whole, grouping)
    decimal_text = _fill_decimals(decimal_tokens, fraction_digits)
    text = integer_text + ("." if point else "") + decimal_text
    sign = "-" if negative else ""
    return Displayed((sign + text).strip(), rounded=rounded_number != number)


def _between_placeholders(tokens: list[_Token], index: int) -> bool:
    before = any(kind == "ch" and text in "0#?" for kind, text in tokens[:index])
    after = any(kind == "ch" and text in "0#?" for kind, text in tokens[index + 1 :])
    return before and after


def _round(number: Decimal, places: int) -> Decimal:
    with localcontext() as context:
        context.prec = max(_PRECISION + 2, number.adjusted() + places + 2)
        return number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _fill_integer(tokens: list[_Token], whole: int, grouping: bool) -> str:
    """Put the integer's digits into its placeholders, right to left, keeping literals.

    Digits that don't fit go to the first placeholder. ``0`` shows a zero where there is no
    digit, ``?`` a space and ``#`` nothing.
    """
    slots = [i for i, (kind, text) in enumerate(tokens) if kind == "ch" and text in "0#?"]
    digits = str(whole) if whole else ""
    if grouping:
        # The digits form one block where the placeholders are, with thousands separators.
        minimum = sum(1 for i in slots if tokens[i][1] == "0")
        padded = digits.rjust(minimum, "0")
        block = _group(padded) if padded else ""
        spaces = sum(1 for i in slots if tokens[i][1] == "?") - max(0, len(padded) - minimum)
        block = " " * max(0, spaces) + block
        out: list[str] = []
        placed = False
        for i, (kind, text) in enumerate(tokens):
            if i in slots:
                if not placed:
                    out.append(block)
                    placed = True
            elif kind in ("lit",) or (kind == "ch" and text != ","):
                out.append(text)
        return "".join(out)
    filled: dict[int, str] = {}
    remaining = digits
    for i in reversed(slots):
        if remaining:
            filled[i] = remaining[-1]
            remaining = remaining[:-1]
        else:
            filled[i] = {"0": "0", "?": " ", "#": ""}[tokens[i][1]]
    if remaining and slots:
        filled[slots[0]] = remaining + filled[slots[0]]
    out = []
    for i, (kind, text) in enumerate(tokens):
        if i in filled:
            out.append(filled[i])
        elif kind == "lit" or (kind == "ch" and text != ","):
            out.append(text)
    return "".join(out)


def _group(digits: str) -> str:
    head = len(digits) % 3 or 3
    groups = [digits[:head]] + [digits[i : i + 3] for i in range(head, len(digits), 3)]
    return ",".join(groups)


def _fill_decimals(tokens: list[_Token], digits: str) -> str:
    """Decimal digits left to right.

    Trailing zeros vanish under ``#`` and become spaces under ``?``.
    """
    slots = [i for i, (kind, text) in enumerate(tokens) if kind == "ch" and text in "0#?"]
    shown = list(digits)
    for position in range(len(slots) - 1, -1, -1):
        placeholder = tokens[slots[position]][1]
        if shown[position] != "0" or placeholder == "0":
            break
        shown[position] = "" if placeholder == "#" else " "
    out: list[str] = []
    for i, (kind, text) in enumerate(tokens):
        if i in slots:
            out.append(shown[slots.index(i)])
        elif kind == "lit" or (kind == "ch" and text != ","):
            out.append(text)
    return "".join(out)


def _display_scientific(value: float, tokens: list[_Token], exponent_at: int) -> Displayed:
    mantissa_tokens = tokens[:exponent_at]
    letter = tokens[exponent_at][1]
    plus = tokens[exponent_at + 1][1] == "+"
    exponent_tokens = tokens[exponent_at + 2 :]
    integer, decimal_tokens, point, _, _ = _number_parts(mantissa_tokens)
    integer_slots = [text for kind, text in integer if kind == "ch" and text in "0#?"]
    places = sum(1 for kind, text in decimal_tokens if kind == "ch" and text in "0#?")
    number = _decimal(value)
    if number == 0:
        exponent = 0
    else:
        exponent = number.adjusted()
        width = len(integer_slots) or 1
        if width > 1 and "#" in integer_slots:
            # Engineering notation (##0.0E+0): the exponent is a multiple of the integer width.
            exponent = (exponent // width) * width
    mantissa = number.scaleb(-exponent)
    rounded_mantissa = _round(mantissa, places)
    if number != 0 and abs(rounded_mantissa) >= Decimal(10) ** (len(integer_slots) or 1):
        exponent += len(integer_slots) or 1
        mantissa = number.scaleb(-exponent)
        rounded_mantissa = _round(mantissa, places)
    magnitude = abs(rounded_mantissa)
    whole = int(magnitude)
    fraction_digits = f"{magnitude - whole:.{places}f}"[2:] if places else ""
    text = _fill_integer(integer, whole, grouping=False)
    if not text and "0" not in integer_slots and integer_slots:
        text = ""
    text += ("." if point else "") + _fill_decimals(decimal_tokens, fraction_digits)
    exponent_slots = sum(1 for kind, t in exponent_tokens if kind == "ch" and t in "0#?")
    exponent_sign = "-" if exponent < 0 else ("+" if plus else "")
    exponent_digits = str(abs(exponent)).rjust(exponent_slots, "0")
    trailing = "".join(t for kind, t in exponent_tokens if kind == "lit")
    sign = "-" if number < 0 else ""
    shown = f"{sign}{text}{letter}{exponent_sign}{exponent_digits}{trailing}"
    return Displayed(shown.strip(), rounded=rounded_mantissa != mantissa)


def _fraction_layout(tokens: list[_Token]) -> tuple[int, int, int] | None:
    """Where a fraction's parts are: the end of the integer part, the slash, the denominator.

    ``# ?/?``: integer ``#``, a space, numerator ``?``, ``/``, denominator ``?``. Without the
    integer part (``?/?``) the fraction is improper. Returns ``None`` when the section is no
    fraction (a slash between literals).
    """
    slash = next(i for i, token in enumerate(tokens) if token == ("ch", "/"))
    numerator_end = slash
    numerator_start = numerator_end
    while (
        numerator_start > 0
        and tokens[numerator_start - 1][0] == "ch"
        and tokens[numerator_start - 1][1] in "0#?"
    ):
        numerator_start -= 1
    if numerator_start == numerator_end:
        return None
    after = tokens[slash + 1 :]
    if not after or after[0][0] != "ch" or not (after[0][1] in "0#?" or after[0][1].isdigit()):
        return None
    return numerator_start, slash, len(tokens)


def _display_fraction(value: float, tokens: list[_Token]) -> Displayed:
    layout = _fraction_layout(tokens)
    assert layout is not None
    numerator_start, slash, _ = layout
    before = tokens[:numerator_start]
    denominator_tokens: list[_Token] = []
    rest: list[_Token] = []
    for token in tokens[slash + 1 :]:
        if not rest and token[0] == "ch" and (token[1] in "0#?" or token[1].isdigit()):
            denominator_tokens.append(token)
        else:
            rest.append(token)
    has_integer = any(kind == "ch" and text in "0#?" for kind, text in before)
    number = _decimal(value)
    magnitude = abs(number)
    whole = int(magnitude) if has_integer else 0
    remainder = Fraction(magnitude - whole)
    fixed = "".join(text for _, text in denominator_tokens)
    if fixed.isdigit():
        denominator = int(fixed)
        scaled = Decimal(remainder.numerator * denominator) / remainder.denominator
        numerator = int(_round(scaled, 0))
        approx = Fraction(numerator, denominator)
    else:
        approx = remainder.limit_denominator(10 ** len(denominator_tokens) - 1)
        numerator, denominator = approx.numerator, approx.denominator
    if has_integer and numerator == denominator and numerator:
        whole, numerator = whole + 1, 0
    sign = "-" if number < 0 else ""
    integer_tokens = [t for t in before if not (t[0] == "lit" and t[1].strip() == "")]
    separator = "".join(t[1] for t in before if t[0] == "lit" and t[1].strip() == "") or (
        " " if any(t == ("ch", " ") for t in before) else ""
    )
    integer_part = (
        _fill_integer([t for t in integer_tokens if t != ("ch", " ")], whole, grouping=False)
        if has_integer
        else ""
    )
    if numerator == 0 and has_integer:
        text = integer_part if whole else "0"
    else:
        fraction_text = f"{numerator}/{denominator}"
        if has_integer and whole:
            text = f"{integer_part}{separator or ' '}{fraction_text}"
        else:
            text = fraction_text
    trailing = "".join(t[1] for t in rest if t[0] in ("lit", "ch"))
    exact = Fraction(magnitude) - whole if has_integer else Fraction(magnitude)
    return Displayed(f"{sign}{text}{trailing}".strip(), rounded=approx != exact)


# --- Dates and times ------------------------------------------------------------------------


def _to_serial(value: datetime | date | time, date1904: bool) -> float:
    """A date or time as Excel's serial number (days, the time as the fraction of a day)."""
    if isinstance(value, time):
        return (
            value.hour * 3600 + value.minute * 60 + value.second + value.microsecond / 1e6
        ) / _SECONDS_PER_DAY
    moment = value if isinstance(value, datetime) else datetime.combine(value, time())
    moment = moment.replace(tzinfo=None)
    if date1904:
        delta = moment - datetime(1904, 1, 1)
    else:
        # Excel's 1900 system counts a 29 February 1900 that never was (serial 60).
        delta = moment - datetime(1899, 12, 30)
        if moment < datetime(1900, 3, 1):
            delta += timedelta(days=-1)
    return delta.days + delta.seconds / _SECONDS_PER_DAY + delta.microseconds / 1e6 / 86400


@dataclass(frozen=True)
class _Moment:
    year: int
    month: int
    day: int
    weekday: int  # 0 = Sunday, as Excel counts
    hour: int
    minute: int
    second: int
    subsecond: int  # in units of the shown decimal places of seconds
    total_units: int  # since serial 0, in those units (elapsed [h], [m], [s])


def _date_parts(days: int, date1904: bool) -> tuple[int, int, int, int]:
    if date1904:
        day = date(1904, 1, 1) + timedelta(days=days)
        return day.year, day.month, day.day, (days + 5) % 7
    weekday = (days + 6) % 7
    if days == 0:
        return 1900, 1, 0, weekday
    if days == 60:
        return 1900, 2, 29, weekday
    base = date(1899, 12, 31) if days < 60 else date(1899, 12, 30)
    day = base + timedelta(days=days)
    return day.year, day.month, day.day, weekday


def _display_date(serial: float, section: _Section, date1904: bool) -> Displayed:
    if serial < 0 or serial >= (_MAX_SERIAL - (1462 if date1904 else 0)):
        # Excel fills the cell with #### for these: the number is the useful text.
        return Displayed(_general(serial), rounded=False)
    tokens = _date_tokens(section.tokens)
    places = max((len(text) - 1 for kind, text in tokens if kind == "subsec"), default=0)
    per_day = _SECONDS_PER_DAY * 10**places
    exact = _decimal(serial) * per_day
    units = int(exact.to_integral_value(rounding=ROUND_HALF_UP))
    days, rest = divmod(units, per_day)
    seconds, subsecond = divmod(rest, 10**places)
    year, month, day, weekday = _date_parts(days, date1904)
    moment = _Moment(
        year,
        month,
        day,
        weekday,
        seconds // 3600,
        seconds // 60 % 60,
        seconds % 60,
        subsecond,
        units,
    )
    # Excel keeps times to the millisecond: finer digits are float noise (9:30 is not
    # exactly 0.395833... days), not a value the format hides.
    milliseconds = int((_decimal(serial) * _MS_PER_DAY).to_integral_value(rounding=ROUND_HALF_UP))
    rounded = milliseconds % _shown_step_ms(tokens, places) != 0
    twelve_hour = any(kind == "ampm" for kind, _ in tokens)
    parts = [
        _render_date_token(kind, text, moment, twelve_hour, 10**places) for kind, text in tokens
    ]
    return Displayed("".join(parts).strip(), rounded=rounded)


def _shown_step_ms(tokens: list[_Token], places: int) -> int:
    """The smallest time step a date format shows, in milliseconds (a day for a date only)."""
    steps = [_MS_PER_DAY]
    for kind, text in tokens:
        if kind == "subsec":
            steps.append(max(1, 1000 // 10**places))
        elif kind == "s" or (kind == "elapsed" and text.startswith("s")):
            steps.append(1000)
        elif kind == "mi" or (kind == "elapsed" and text.startswith("m")):
            steps.append(60_000)
        elif kind == "h" or (kind == "elapsed" and text.startswith("h")):
            steps.append(3_600_000)
    return min(steps)


def _date_tokens(raw: tuple[_Token, ...]) -> list[_Token]:
    """Group a date section's characters into codes: ``y``, ``mo``, ``mi``, ``d``, ``h``,
    ``s``, ``subsec`` (``.00`` after seconds), ``ampm``, ``elapsed`` and literals."""
    tokens: list[_Token] = []
    i = 0
    while i < len(raw):
        kind, text = raw[i]
        if kind == "elapsed":
            tokens.append(("elapsed", text))
            i += 1
            continue
        if kind != "ch":
            if kind == "lit":
                tokens.append(("lit", text))
            i += 1
            continue
        letters = "".join(t for k, t in raw[i : i + 5] if k == "ch")
        upper = letters.upper()
        if upper.startswith("AM/PM"):
            tokens.append(("ampm", letters[:5]))
            i += 5
            continue
        if upper.startswith("A/P"):
            tokens.append(("ampm", letters[:3]))
            i += 3
            continue
        lower = text.lower()
        if lower in _DATE_LETTERS:
            j = i
            while j < len(raw) and raw[j][0] == "ch" and raw[j][1].lower() == lower:
                j += 1
            run = lower * (j - i)
            i = j
            kind_name = {"y": "y", "d": "d", "h": "h", "s": "s", "m": "m"}[lower]
            tokens.append((kind_name, run))
            if lower == "s" and i < len(raw) and raw[i] == ("ch", "."):
                k = i + 1
                while k < len(raw) and raw[k] == ("ch", "0"):
                    k += 1
                if k > i + 1:
                    tokens.append(("subsec", "." + "0" * (k - i - 1)))
                    i = k
            continue
        tokens.append(("lit", text))
        i += 1
    # m after an hour or before a second is minutes.
    codes = [k for k, _ in tokens]
    for index, (kind, text) in enumerate(tokens):
        if kind != "m":
            continue
        previous = next((k for k in reversed(codes[:index]) if k not in ("lit",)), None)
        following = next((k for k in codes[index + 1 :] if k not in ("lit",)), None)
        is_minute = len(text) <= 2 and (
            previous in ("h", "elapsed") or following in ("s", "elapsed")
        )
        tokens[index] = ("mi" if is_minute else "mo", text)
        codes[index] = tokens[index][0]
    return tokens


def _render_date_token(
    kind: str, text: str, moment: _Moment, twelve_hour: bool, sub_units: int
) -> str:
    if kind == "lit":
        return text
    if kind == "y":
        return f"{moment.year % 100:02d}" if len(text) <= 2 else f"{moment.year:04d}"
    if kind == "mo":
        if len(text) == 1:
            return str(moment.month)
        if len(text) == 2:
            return f"{moment.month:02d}"
        name = _MONTHS[moment.month - 1]
        return name[:3] if len(text) == 3 else name[:1] if len(text) >= 5 else name
    if kind == "d":
        if len(text) == 1:
            return str(moment.day)
        if len(text) == 2:
            return f"{moment.day:02d}"
        name = _DAYS[moment.weekday]
        return name[:3] if len(text) == 3 else name
    if kind == "h":
        hour = (moment.hour % 12 or 12) if twelve_hour else moment.hour
        return f"{hour:0{min(len(text), 2)}d}"
    if kind == "mi":
        return f"{moment.minute:0{min(len(text), 2)}d}"
    if kind == "s":
        return f"{moment.second:0{min(len(text), 2)}d}"
    if kind == "subsec":
        return "." + f"{moment.subsecond:0{len(text) - 1}d}"
    if kind == "ampm":
        morning = moment.hour < 12
        if len(text) == 5:
            return text[:2] if morning else text[3:]
        return text[0] if morning else text[2]
    if kind == "elapsed":
        seconds = moment.total_units // sub_units
        unit = text[0]
        amount = seconds // 3600 if unit == "h" else seconds // 60 if unit == "m" else seconds
        return f"{amount:0{len(text)}d}"
    return text


__all__ = [
    "BUILTIN_FORMATS",
    "CellValue",
    "Displayed",
    "display",
    "format_code",
]
