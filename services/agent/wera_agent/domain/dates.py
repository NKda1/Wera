"""6 Dec: CV dates as arithmetic sees them.

A CV date is stored as the person wrote it: "2025-03", or "2025" when the CV gives only a year
(`schemas.cv.YearMonth`). Sorting, durations and freshness need a month, so a year is read as its
first month when it starts something and its last when it ends something. That reading is for
arithmetic only; nothing writes it back, so no month the person never wrote reaches their CV.
"""


def ym_bounds(value: str | None, *, end: bool = False) -> str | None:
    """`YYYY-MM` for arithmetic: a month as written, a year as January (or December with `end`).
    None for a blank, "present" or anything unreadable — the caller decides what those mean."""
    v = (value or "").strip()
    if len(v) == 7 and v[4] == "-" and v[:4].isdigit() and v[5:].isdigit():
        return v
    if len(v) == 4 and v.isdigit():
        return f"{v}-12" if end else f"{v}-01"
    return None


def year_only(value: str | None) -> bool:
    """Is this a year written without a month ("2025")?"""
    v = (value or "").strip()
    return len(v) == 4 and v.isdigit()
