"""Day / month / year windows for the sales report."""
import calendar
from datetime import date, datetime, timedelta


def _parse(kind, text, today):
    try:
        if kind == "day":
            return datetime.strptime(text, "%Y-%m-%d").date()
        if kind == "month":
            return datetime.strptime(text, "%Y-%m").date().replace(day=1)
        return date(int(text), 1, 1)
    except (TypeError, ValueError):
        return {"day": today, "month": today.replace(day=1), "year": today.replace(month=1, day=1)}[kind]


def window(kind, text, today):
    """Return a dict: start, end, label, prev/next anchors, previous start/end, the trunc unit, input value."""
    a = _parse(kind, text, today)
    if kind == "day":
        start = end = a
        prev, nxt = a - timedelta(days=1), a + timedelta(days=1)
        pstart = pend = prev
        label, value, unit = f"{a:%A, %d %B %Y}", f"{a:%Y-%m-%d}", "hour"
        pval, nval = f"{prev:%Y-%m-%d}", f"{nxt:%Y-%m-%d}"
    elif kind == "month":
        start, end = a, a.replace(day=calendar.monthrange(a.year, a.month)[1])
        pend = start - timedelta(days=1)
        pstart = pend.replace(day=1)
        nstart = end + timedelta(days=1)
        label, value, unit = f"{a:%B %Y}", f"{a:%Y-%m}", "day"
        pval, nval = f"{pstart:%Y-%m}", f"{nstart:%Y-%m}"
    else:
        start, end = date(a.year, 1, 1), date(a.year, 12, 31)
        pstart, pend = date(a.year - 1, 1, 1), date(a.year - 1, 12, 31)
        label, value, unit = str(a.year), str(a.year), "month"
        pval, nval = str(a.year - 1), str(a.year + 1)
    return {"kind": kind, "start": start, "end": end, "prev_start": pstart, "prev_end": pend, "label": label,
            "value": value, "unit": unit, "prev": pval, "next": nval, "is_current": start <= today <= end}
