"""US holidays, and how close a date is to one, for judging when mail lands.

The people he writes to are almost all at US finance firms, so the calendar
that matters is theirs: the eleven federal holidays (on the day they are
observed), plus Good Friday, when the stock and bond markets close although
the government does not. A holiday's effect on email reaches past the day
itself — the Friday after Thanksgiving, Christmas Eve, the week between
Christmas and New Year — so this answers three questions about a date, not
one:

  nearest(d)        which holiday is closest, and how many days away
  holiday_week(d)   whether the Monday-Friday week holds one
  in_season(d)      Thanksgiving through New Year's Day, the stretch when
                    offices thin out for weeks at a time

Rules, not a table, so it does not run out in a year.
"""

import datetime

Date = datetime.date


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> Date:
    """The nth `weekday` (Mon=0) of the month; n=-1 is the last."""
    if n > 0:
        first = Date(year, month, 1)
        return first + datetime.timedelta(
            days=(weekday - first.weekday()) % 7 + 7 * (n - 1))
    nxt = Date(year + month // 12, month % 12 + 1, 1)
    last = nxt - datetime.timedelta(days=1)
    return last - datetime.timedelta(days=(last.weekday() - weekday) % 7)


def _observed(day: Date) -> Date:
    """A Saturday holiday is observed Friday, a Sunday one Monday."""
    if day.weekday() == 5:
        return day - datetime.timedelta(days=1)
    if day.weekday() == 6:
        return day + datetime.timedelta(days=1)
    return day


def _easter(year: int) -> Date:
    """Western Easter (the anonymous Gregorian computus)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return Date(year, month, day)


def thanksgiving(year: int) -> Date:
    return _nth_weekday(year, 11, 3, 4)


def holidays(year: int) -> dict[Date, str]:
    """{observed date: name} for one year."""
    out = {
        _observed(Date(year, 1, 1)): "New Year's Day",
        _nth_weekday(year, 1, 0, 3): "Martin Luther King Jr. Day",
        _nth_weekday(year, 2, 0, 3): "Presidents' Day",
        _easter(year) - datetime.timedelta(days=2): "Good Friday (markets)",
        _nth_weekday(year, 5, 0, -1): "Memorial Day",
        _observed(Date(year, 6, 19)): "Juneteenth",
        _observed(Date(year, 7, 4)): "Independence Day",
        _nth_weekday(year, 9, 0, 1): "Labor Day",
        _nth_weekday(year, 10, 0, 2): "Columbus Day",
        _observed(Date(year, 11, 11)): "Veterans Day",
        thanksgiving(year): "Thanksgiving",
        _observed(Date(year, 12, 25)): "Christmas Day",
    }
    # New Year's Day falling on a Saturday is observed on 31 December of the
    # year before, so the next year's can land in this one.
    nxt = _observed(Date(year + 1, 1, 1))
    if nxt.year == year:
        out[nxt] = "New Year's Day"
    return out


def _around(day: Date) -> list[tuple[Date, str]]:
    seen = {}
    for year in (day.year - 1, day.year, day.year + 1):
        seen.update(holidays(year))
    return sorted(seen.items())


def nearest(day: Date) -> tuple[str, int]:
    """(holiday name, signed days from it): -2 is two days before."""
    when, name = min(_around(day), key=lambda p: (abs((day - p[0]).days),
                                                  (day - p[0]).days))
    return name, (day - when).days


def is_holiday(day: Date) -> bool:
    return day in dict(_around(day))


def holiday_week(day: Date) -> bool:
    """Whether the Monday-Friday week containing `day` has a holiday in it."""
    monday = day - datetime.timedelta(days=day.weekday())
    days = {monday + datetime.timedelta(days=i) for i in range(5)}
    return any(d in days for d, _ in _around(day))


def in_season(day: Date) -> bool:
    """Thanksgiving through New Year's Day, inclusive."""
    start = thanksgiving(day.year)
    if day.month == 1 and day.day <= 1:
        return True
    return day >= start


def bridge_day(day: Date) -> bool:
    """A working day that many take off: the Friday after Thanksgiving,
    Christmas Eve, New Year's Eve, and a Monday or Friday wedged between a
    weekend and a holiday."""
    if day.weekday() >= 5 or is_holiday(day):
        return False
    if day == thanksgiving(day.year) + datetime.timedelta(days=1):
        return True
    if (day.month, day.day) in ((12, 24), (12, 31)):
        return True
    one = datetime.timedelta(days=1)
    if day.weekday() == 4 and is_holiday(day - one):
        return True                     # Friday after a Thursday holiday
    if day.weekday() == 0 and is_holiday(day + one):
        return True                     # Monday before a Tuesday holiday
    return False


def business_day(day: Date) -> bool:
    return day.weekday() < 5 and not is_holiday(day) and not bridge_day(day)


def context(day: Date) -> dict:
    """Everything above for one date, as plain values for a record."""
    name, offset = nearest(day)
    return {
        "nearest_holiday": name,
        "days_from_holiday": offset,
        "within_2_days": abs(offset) <= 2,
        "holiday_week": holiday_week(day),
        "holiday_season": in_season(day),
        "bridge_day": bridge_day(day),
        "holiday": is_holiday(day),
    }
