"""D37 prototype (draft issue B2, part): trading sessions for session-anchored indicators (VWAP, CVD).

A calendar says which session each bar belongs to, or None for a bar outside every session (VWAP has no value there).
- utc-day: continuous trading (crypto, the synthetic fixtures); the session is the UTC calendar day.
- us-equity-rth: US equities, regular hours 09:30-16:00 America/New_York on trading days; early closes at 13:00.
- us-equity-eth: the same days, 04:00-20:00 (extended hours).
Daily and longer bars are each their own session. The holiday and early-close lists are typed in for 2025-2026 only
(NYSE published schedules) and must be replaced by an exchange calendar before product use (Epic 03); outside
those years every weekday counts as a trading day and `holidays_known` says so.
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
NYSE_HOLIDAYS = {
    "2025-01-01", "2025-01-09", "2025-01-20", "2025-02-17", "2025-04-18", "2025-05-26", "2025-06-19", "2025-07-04",
    "2025-09-01", "2025-11-27", "2025-12-25",
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07",
    "2026-11-26", "2026-12-25",
}
NYSE_EARLY_CLOSE = {"2025-07-03", "2025-11-28", "2025-12-24", "2026-11-27", "2026-12-24"}   # 13:00 close
KNOWN_YEARS = (2025, 2026)
CALENDARS = {
    "utc-day": {"summary": "continuous trading; session = UTC calendar day"},
    "us-equity-rth": {"summary": "US equities regular hours 09:30-16:00 New York (13:00 on early-close days)",
                      "open": (9, 30), "close": (16, 0), "early_close": (13, 0)},
    "us-equity-eth": {"summary": "US equities extended hours 04:00-20:00 New York (13:00 close not applied)",
                      "open": (4, 0), "close": (20, 0)},
}


class CalendarError(ValueError):
    pass


def bar_seconds(t: list) -> int:
    gaps = [b - a for a, b in zip(t, t[1:]) if b > a]
    return min(gaps) if gaps else 60


def session_ids(t: list, calendar: str = "utc-day", bar_s: int | None = None) -> list:
    if calendar not in CALENDARS:
        raise CalendarError(f"unknown calendar {calendar!r}; known: {sorted(CALENDARS)}")
    bar_s = bar_s or bar_seconds(t)
    if calendar == "utc-day" or bar_s >= 86400:
        return [x // 86400 for x in t]
    cal = CALENDARS[calendar]
    out = []
    for x in t:
        local = dt.datetime.fromtimestamp(x, dt.timezone.utc).astimezone(NY)
        day = local.date().isoformat()
        if local.weekday() >= 5 or day in NYSE_HOLIDAYS:
            out.append(None)
            continue
        close = cal.get("early_close") if day in NYSE_EARLY_CLOSE and "early_close" in cal else cal["close"]
        mins = local.hour * 60 + local.minute
        # a bar belongs to the session it starts in (US feeds' hourly bars run 09:30 ... 15:30, the last one
        # a half hour); a bar starting before the open (an on-the-hour 09:00 bar) is outside it
        if cal["open"][0] * 60 + cal["open"][1] <= mins < close[0] * 60 + close[1]:
            out.append(day)
        else:
            out.append(None)
    return out


def describe(calendar: str, t: list | None = None) -> dict:
    d = {"calendar": calendar, **{k: v for k, v in CALENDARS[calendar].items() if k == "summary"}}
    if calendar.startswith("us-equity") and t:
        years = {dt.datetime.fromtimestamp(x, dt.timezone.utc).astimezone(NY).year for x in (t[0], t[-1])}
        d["holidays_known"] = all(y in KNOWN_YEARS for y in years)
    return d


def _ny_utc(day: dt.date, hm: tuple) -> int:
    return int(dt.datetime(day.year, day.month, day.day, hm[0], hm[1], tzinfo=NY).timestamp())


def session_days(calendar: str, t0: int, t1: int, regular: str | None = None) -> list:
    """Draft D5: the sessions of a calendar that overlap [t0, t1), from the calendar (not from the bars): each
    {"day", "open", "close"} in UTC seconds, and, with a regular calendar inside it (us-equity-eth with
    us-equity-rth), "regular_open" and "regular_close". The extended hours are [open, regular_open) (pre-market)
    and [regular_close, close) (after hours). Times come from America/New_York wall clock, so DST is applied."""
    if calendar not in CALENDARS or (regular is not None and regular not in CALENDARS):
        raise CalendarError(f"unknown calendar {calendar!r}; known: {sorted(CALENDARS)}")
    if t1 <= t0:
        return []
    if calendar == "utc-day":
        return [{"day": dt.datetime.fromtimestamp(d * 86400, dt.timezone.utc).date().isoformat(),
                 "open": d * 86400, "close": (d + 1) * 86400} for d in range(t0 // 86400, (t1 - 1) // 86400 + 1)]
    cal, reg = CALENDARS[calendar], CALENDARS.get(regular) if regular else None
    first = dt.datetime.fromtimestamp(t0, dt.timezone.utc).astimezone(NY).date() - dt.timedelta(days=1)
    last = dt.datetime.fromtimestamp(t1, dt.timezone.utc).astimezone(NY).date()
    out, day = [], first
    while day <= last:
        iso = day.isoformat()
        if day.weekday() < 5 and iso not in NYSE_HOLIDAYS:
            early = iso in NYSE_EARLY_CLOSE
            close = cal["early_close"] if early and "early_close" in cal else cal["close"]
            s = {"day": iso, "open": _ny_utc(day, cal["open"]), "close": _ny_utc(day, close)}
            if reg is not None:
                rclose = reg["early_close"] if early and "early_close" in reg else reg["close"]
                s["regular_open"], s["regular_close"] = _ny_utc(day, reg["open"]), _ny_utc(day, rclose)
            if s["close"] > t0 and s["open"] < t1:
                out.append(s)
        day += dt.timedelta(days=1)
    return out
