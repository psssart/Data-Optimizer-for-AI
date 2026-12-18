"""Excel number formats: expected texts are what Excel (en-US) shows in a wide enough column."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

import pytest

from dataopt.engine_sdk.numfmt import (
    BUILTIN_FORMATS,
    GENERAL,
    ISO_DATE,
    CellValue,
    Displayed,
    display,
    display_cell,
    format_code,
)


def shown(value: CellValue, code: str, *, date1904: bool = False) -> str:
    return display(value, code, date1904=date1904).text


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, "0"),
        (1200, "1200"),
        (-3, "-3"),
        (1234.5, "1234.5"),
        (0.1 + 0.2, "0.3"),  # 15 significant digits, as Excel keeps
        (1 / 3, "0.333333333333333"),
        (2.0, "2"),
        (0.000001, "0.000001"),
        (1e-10, "1E-10"),
        (123456789012345, "123456789012345"),
        (1.5e20, "1.5E+20"),
        (-2.5e-12, "-2.5E-12"),
    ],
)
def test_general(value: float, expected: str) -> None:
    assert shown(value, GENERAL) == expected
    assert shown(value, "general") == expected


def test_none_bool_text_and_errors() -> None:
    assert display(None, "0.00") == Displayed("")
    assert shown(True, GENERAL) == "TRUE"
    assert shown(False, "0.00") == "FALSE"
    assert shown("North", "0.00") == "North"
    assert shown("#DIV/0!", "0.00%") == "#DIV/0!"


@pytest.mark.parametrize(
    ("value", "code", "expected"),
    [
        (1234.5, "0", "1235"),
        (1234.5, "0.00", "1234.50"),
        (1234.5, "#,##0", "1,235"),
        (1234.5, "#,##0.00", "1,234.50"),
        (1234567.891, "#,##0.00", "1,234,567.89"),
        (0.5, "#.##", ".5"),
        (5, "#.##", "5."),
        (5, "0.0#", "5.0"),
        (5.25, "0.0#", "5.25"),
        (0, "#", ""),
        (7, "000", "007"),
        (1.005, "0.00", "1.01"),  # rounds the decimal value, half up
        (2.5, "0", "3"),
        (-2.5, "0", "-3"),
        (-1234.5, "#,##0.00", "-1,234.50"),
        (5.5, "0.0?", "5.5"),
        (1234567, "#,##0,", "1,235"),  # a trailing comma scales by 1,000
        (1234567, '0.0,,"M"', "1.2M"),
        (0.125, "0%", "13%"),
        (0.125, "0.00%", "12.50%"),
        (-0.05, "0.0%", "-5.0%"),
        (123456789, "000-00-0000", "123-45-6789"),
        (5551234567, "(###) ###-####", "(555) 123-4567"),
        (12, '0 "units"', "12 units"),
        (12, "0\\ \\k\\g", "12 kg"),
        (3, "General\\ \\x", "3 x"),
        (1234.5, '"Total: "General', "Total: 1234.5"),
    ],
)
def test_numbers(value: float, code: str, expected: str) -> None:
    assert shown(value, code) == expected


@pytest.mark.parametrize(
    ("value", "code", "expected"),
    [
        (1234.5, '"$"#,##0.00', "$1,234.50"),
        (-1234.5, '"$"#,##0.00', "-$1,234.50"),
        (1234.5, "[$€-407]#,##0.00", "€1,234.50"),
        (1234.5, "#,##0.00 [$€-407]", "1,234.50 €"),
        (1234.5, "[$-409]#,##0", "1,235"),
        (1234.5, "\\$#,##0", "$1,235"),
        (-1234.5, "#,##0.00;(#,##0.00)", "(1,234.50)"),
        (-1234.5, "#,##0.00;[Red]#,##0.00", "1,234.50"),  # the second section drops the sign
        (0, '#,##0;-#,##0;"zero"', "zero"),
        (-5, '#,##0;-#,##0;"zero"', "-5"),
        (1234.5, BUILTIN_FORMATS[44], "$ 1,234.50"),
        (-1234.5, BUILTIN_FORMATS[44], "$ (1,234.50)"),
        (0, BUILTIN_FORMATS[44], "$ -"),
        (1234, BUILTIN_FORMATS[41], "1,234"),
        (-1234, BUILTIN_FORMATS[37], "(1,234)"),
    ],
)
def test_currency_and_sections(value: float, code: str, expected: str) -> None:
    assert shown(value, code) == expected


@pytest.mark.parametrize(
    ("value", "code", "expected"),
    [
        (150, '[>100]"big";[<0]"negative";0', "big"),
        (-5, '[>100]"big";[<0]"negative";0', "negative"),
        (50, '[>100]"big";[<0]"negative";0', "50"),
        (1500, '[>=1000]#,##0,"K";0', "2K"),
        (999, '[>=1000]#,##0,"K";0', "999"),
    ],
)
def test_conditions(value: float, code: str, expected: str) -> None:
    assert shown(value, code) == expected


@pytest.mark.parametrize(
    ("value", "code", "expected"),
    [
        (12345.678, "0.00E+00", "1.23E+04"),
        (0.000123, "0.00E+00", "1.23E-04"),
        (0.000123, "0.00E-00", "1.23E-04"),
        (12345, "0.00E-00", "1.23E04"),
        (0, "0.00E+00", "0.00E+00"),
        (-12345.678, "0.0E+0", "-1.2E+4"),
        (9.999, "0.00E+00", "1.00E+01"),
        (12345, "##0.0E+0", "12.3E+3"),
        (123456, "##0.0E+0", "123.5E+3"),
    ],
)
def test_scientific(value: float, code: str, expected: str) -> None:
    assert shown(value, code) == expected


@pytest.mark.parametrize(
    ("value", "code", "expected"),
    [
        (1.5, "# ?/?", "1 1/2"),
        (0.75, "# ?/?", "3/4"),
        (5, "# ?/?", "5"),
        (0, "# ?/?", "0"),
        (3.14159, "# ??/??", "3 14/99"),
        (0.333, "# ?/?", "1/3"),
        (1.5, "?/?", "3/2"),
        (2.3, "# ?/8", "2 2/8"),
        (-1.25, "# ?/?", "-1 1/4"),
    ],
)
def test_fractions(value: float, code: str, expected: str) -> None:
    assert shown(value, code) == expected


@pytest.mark.parametrize(
    ("serial", "code", "expected"),
    [
        (45640, ISO_DATE, "2024-12-14"),
        (45640, "m/d/yyyy", "12/14/2024"),
        (45640, "dd.mm.yyyy", "14.12.2024"),
        (45640, "d-mmm-yy", "14-Dec-24"),
        (45640, "mmmm d, yyyy", "December 14, 2024"),
        (45640, "dddd", "Saturday"),
        (45640, "ddd d mmm", "Sat 14 Dec"),
        (45640, "mmmmm", "D"),
        (45640.75, "yyyy-mm-dd h:mm", "2024-12-14 18:00"),
        (45640.75, "h:mm AM/PM", "6:00 PM"),
        (45640.25, "h:mm a/p", "6:00 a"),
        (0.5, "hh:mm:ss", "12:00:00"),
        (0.5208333333333334, "h:mm", "12:30"),
        (1.5, "[h]:mm:ss", "36:00:00"),
        (0.0625, "[mm]:ss", "90:00"),
        (0.000011574, "mm:ss.0", "00:01.0"),
        (0.00001, "ss.00", "00.86"),
        (45640, "yyyy\\-mm\\-dd", "2024-12-14"),
        (45640, 'yyyy"年"', "2024年"),
        (45640, "[$-409]mmmm yyyy", "December 2024"),
    ],
)
def test_dates_and_times(serial: float, code: str, expected: str) -> None:
    assert shown(serial, code) == expected


def test_excel_1900_quirks() -> None:
    # Excel's 1900 date system has day 0 and a 29 February 1900.
    assert shown(0, ISO_DATE) == "1900-01-00"
    assert shown(1, ISO_DATE) == "1900-01-01"
    assert shown(59, ISO_DATE) == "1900-02-28"
    assert shown(60, ISO_DATE) == "1900-02-29"
    assert shown(61, ISO_DATE) == "1900-03-01"
    assert shown(1, "dddd") == "Sunday"  # as Excel's WEEKDAY(1) counts
    assert shown(61, "dddd") == "Thursday"


def test_1904_date_system() -> None:
    assert shown(0, ISO_DATE, date1904=True) == "1904-01-01"
    assert shown(44178, ISO_DATE, date1904=True) == "2024-12-14"
    assert shown(0, "dddd", date1904=True) == "Friday"


def test_dates_out_of_range_show_the_number() -> None:
    # Excel fills these cells with ####; the number is the useful text.
    assert shown(-1, ISO_DATE) == "-1"
    assert shown(3_000_000, ISO_DATE) == "3000000"


def test_python_dates_from_openpyxl() -> None:
    assert shown(datetime(2024, 12, 14), ISO_DATE) == "2024-12-14"
    assert shown(date(2024, 12, 14), "d-mmm-yy") == "14-Dec-24"
    assert shown(datetime(2024, 12, 14, 18, 30), "yyyy-mm-dd h:mm") == "2024-12-14 18:30"
    assert shown(time(6, 5, 4), "hh:mm:ss") == "06:05:04"
    assert shown(datetime(1900, 2, 28), ISO_DATE) == "1900-02-28"
    assert shown(datetime(1900, 3, 1), ISO_DATE) == "1900-03-01"
    assert shown(datetime(2024, 12, 14), ISO_DATE, date1904=True) == "2024-12-14"
    # A datetime under a number format shows its serial number.
    assert shown(datetime(2024, 12, 14, 12), "0.0") == "45640.5"


@pytest.mark.parametrize(
    ("value", "code"),
    [
        ("text", "@"),
        ("text", "0;0;0;@"),
    ],
)
def test_text_sections(value: str, code: str) -> None:
    assert shown(value, code) == "text"


def test_text_section_literals() -> None:
    assert shown("abc", '"Code: "@') == "Code: abc"
    assert shown("abc", '0;0;0;"<"@">"') == "<abc>"
    assert shown("abc", "0.00") == "abc"  # no text section: shown as is
    assert shown("abc", BUILTIN_FORMATS[44]) == "abc"


def test_rounded_flag() -> None:
    assert display(1234.5, "0.00") == Displayed("1234.50")
    assert display(1234.567, "0.00") == Displayed("1234.57", rounded=True)
    assert display(0.125, "0%") == Displayed("13%", rounded=True)
    assert display(0.1255, "0.0%").rounded
    assert not display(0.125, "0.00%").rounded
    assert display(1234567, "#,##0,").rounded
    assert not display(1234000, "#,##0,").rounded
    assert display(0.333, "# ?/?").rounded
    assert not display(1.5, "# ?/?").rounded
    assert display(12345.678, "0.00E+00").rounded
    assert not display(1234.5, GENERAL).rounded


def test_rounded_flag_dates() -> None:
    # A time behind a date-only format is not shown.
    assert display(45640.75, ISO_DATE).rounded
    assert not display(45640, ISO_DATE).rounded
    assert not display(45640.75, "yyyy-mm-dd h:mm").rounded
    # Seconds behind a format without them.
    assert display(45640.75 + 30 / 86400, "yyyy-mm-dd h:mm").rounded
    assert display(0.5 + 30 / 86400, "[h]:mm").rounded
    assert not display(0.5 + 30 / 86400, "[h]:mm:ss").rounded
    assert display(0.5 + 0.25 / 86400, "h:mm:ss").rounded
    assert not display(0.5 + 0.25 / 86400, "h:mm:ss.00").rounded
    # Float noise below Excel's millisecond is not a hidden value: 9:30 is not exact in binary.
    assert not display(45293 + 9.5 / 24, "yyyy-mm-dd h:mm").rounded
    assert not display(1 / 3, "h:mm").rounded


def test_literal_only_sections() -> None:
    # The value is behind the literal: rounded, because nothing of it is shown.
    assert display(0, BUILTIN_FORMATS[41]) == Displayed("-")
    assert display(5, '"yes";"no"') == Displayed("yes", rounded=True)


def test_hidden_values() -> None:
    assert display(1234, ";;;") == Displayed("", hidden=True)
    assert display(-5, '0;;"zero"') == Displayed("", hidden=True)
    assert display("text", ";;;") == Displayed("")


def test_format_code() -> None:
    custom = {164: '"$"#,##0.00', 14: "dd/mm/yyyy"}
    assert format_code(164, custom) == '"$"#,##0.00'
    assert format_code(14, custom) == "dd/mm/yyyy"  # the workbook's own code wins
    assert format_code(14, {}) == ISO_DATE
    assert format_code(22, {}) == "yyyy-mm-dd h:mm"
    assert format_code(31, {}) == ISO_DATE  # East Asian dates: ISO
    assert format_code(10, {}) == "0.00%"
    assert format_code(200, {}) == GENERAL
    assert format_code(23, {}) == GENERAL


def test_every_builtin_format_renders() -> None:
    for fmt_id, code in BUILTIN_FORMATS.items():
        for value in (0, 1, -1, 1234.5678, 45640.5):
            assert isinstance(display(value, code).text, str), (fmt_id, value)


def _cell(
    value: object, fmt_id: int = 0, number_format: str = "General", kind: str = "n"
) -> object:
    """A stand-in for an openpyxl cell: value, data type, style id and format code."""
    return SimpleNamespace(
        value=value,
        data_type=kind,
        _style=SimpleNamespace(numFmtId=fmt_id),
        number_format=number_format,
    )


def _cell_text(cell: object, *, date1904: bool = False) -> str | None:
    shown = display_cell(cell, date1904=date1904)
    return None if shown is None else shown.text


def test_display_cell() -> None:
    assert _cell_text(_cell(0.125, 10, "0.00%")) == "12.50%"
    assert _cell_text(_cell(1234.5, 165, '"$"#,##0.00')) == "$1,234.50"
    # The built-in short date (openpyxl: mm-dd-yy) is written as ISO, as in the baseline.
    assert _cell_text(_cell(datetime(2024, 12, 14), 14, "mm-dd-yy")) == "2024-12-14"
    assert _cell_text(_cell(datetime(2024, 12, 14), 14, "mm-dd-yy"), date1904=True) == (
        "2024-12-14"
    )
    assert _cell_text(_cell(timedelta(hours=36), 164, "[h]:mm")) == "36:00"
    assert _cell_text(_cell(True, kind="b")) == "TRUE"
    assert _cell_text(_cell(1 / 3)) == "0.333333333333333"
    assert _cell_text(_cell("ok", 164, '"Status: "@')) == "Status: ok"
    assert _cell_text(_cell("plain")) == "plain"
    hidden = display_cell(_cell(5, 164, ";;;"))
    assert hidden is not None and hidden.text == "" and hidden.hidden
    rounded = display_cell(_cell(1.2345, 2, "0.00"))
    assert rounded is not None and rounded.text == "1.23" and rounded.rounded


def test_display_cell_leaves_other_cells_to_the_caller() -> None:
    assert display_cell(_cell(None)) is None
    assert display_cell(_cell("#DIV/0!", 10, "0.00%", kind="e")) is None
    assert display_cell(_cell(["rich", "text"])) is None
