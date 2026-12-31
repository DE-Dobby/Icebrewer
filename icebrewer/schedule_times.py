"""When a timing of the schedule file is due. Instants go in and come out in UTC."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

UTC = timezone.utc
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# The fields of cron: minute, hour, day of month, month, day of week.
LIMITS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
# Far enough for the rarest day there is, 29 February around the year 2100.
REACH = 366 * 9


@dataclass(frozen=True)
class Every:
    seconds: int

    def latest(self, now):
        """The newest due instant which is not after ``now``."""
        step = timedelta(seconds=self.seconds)
        return EPOCH + (now - EPOCH) // step * step

    def after(self, instant):
        return self.latest(instant) + timedelta(seconds=self.seconds)

    def at_most_daily(self):
        return self.seconds >= 86400


@dataclass(frozen=True)
class Calendar:
    """Times of the day on the days which match, in a time zone."""

    minutes: tuple
    hours: tuple
    days: frozenset
    months: frozenset
    weekdays: frozenset  # 0 is Sunday, as in cron.
    # Cron takes a day which matches either field where both are limited.
    either: bool
    any_hour: bool
    zone: object

    def on(self, day):
        if day.month not in self.months:
            return False
        month_day = day.day in self.days
        week_day = day.isoweekday() % 7 in self.weekdays
        if self.either:
            return month_day or week_day
        return month_day and week_day

    def instants(self, day):
        """The due instants of one day of the zone, in order."""
        if not self.on(day):
            return []
        found = set()
        for hour in self.hours:
            for minute in self.minutes:
                naive = datetime(day.year, day.month, day.day, hour, minute)
                first, second = (
                    naive.replace(tzinfo=self.zone, fold=fold).astimezone(UTC)
                    for fold in (0, 1)
                )
                if first.astimezone(self.zone).replace(tzinfo=None) != naive:
                    # The clock skipped this time, so it is due at the jump.
                    found.add(jump(self.zone, second, first))
                    continue
                found.add(first)
                # A time which comes twice runs once, unless every hour runs.
                if self.any_hour and second != first:
                    found.add(second)
        return sorted(found)

    def latest(self, now):
        day = now.astimezone(self.zone).date() + timedelta(1)
        for _ in range(REACH):
            for instant in reversed(self.instants(day)):
                if instant <= now:
                    return instant
            day -= timedelta(1)

    def after(self, instant):
        day = instant.astimezone(self.zone).date() - timedelta(1)
        for _ in range(REACH):
            for found in self.instants(day):
                if found > instant:
                    return found
            day += timedelta(1)

    def at_most_daily(self):
        return len(self.hours) == 1 and len(self.minutes) == 1


def jump(zone, before, after):
    """The first minute at which the offset of ``after`` holds."""
    offset = after.astimezone(zone).utcoffset()
    while after - before > timedelta(minutes=1):
        half = (after - before) // 2
        middle = before + half - timedelta(seconds=half.seconds % 60)
        if middle.astimezone(zone).utcoffset() == offset:
            after = middle
        else:
            before = middle
    return after


def every(text):
    value = str(text).strip()
    number, unit = value[:-1], value[-1:]
    seconds = {"m": 60, "h": 3600}.get(unit)
    if not seconds or not (number.isascii() and number.isdecimal()):
        raise ValueError("every must be from 1m to 24h, such as 5m or 1h.")
    total = int(number) * seconds
    if not 60 <= total <= 86400:
        raise ValueError("every must be from 1m to 24h, such as 5m or 1h.")
    return Every(total)


def field(text, low, high):
    """The numbers which one field of cron names."""
    found = set()
    for item in text.split(","):
        base, slash, step = item.partition("/")
        start, dash, end = base.partition("-")
        numbers = [start, *([end] if dash else []), *([step] if slash else [])]
        if base == "*":
            numbers = [step] if slash else []
        elif slash and not dash:
            raise ValueError(f'cron needs five fields, such as "0 3 * * *". Problem: {item}')
        if not all(n.isascii() and n.isdecimal() for n in numbers):
            raise ValueError(f'cron needs five fields, such as "0 3 * * *". Problem: {item or text}')
        first, last = (
            (low, high) if base == "*" else (int(start), int(end if dash else start))
        )
        if not low <= first <= last <= high or slash and not int(step):
            raise ValueError(f'cron needs five fields, such as "0 3 * * *". Problem: {item}')
        found.update(range(first, last + 1, int(step) if slash else 1))
    return found


def cron(text, zone):
    parts = str(text).split()
    if len(parts) != 5:
        raise ValueError(f'cron needs five fields, such as "0 3 * * *". Problem: {text}')
    minutes, hours, days, months, weekdays = (
        field(part, *limits) for part, limits in zip(parts, LIMITS)
    )
    either = not (parts[2].startswith("*") or parts[4].startswith("*"))
    timing = Calendar(
        tuple(sorted(minutes)),
        tuple(sorted(hours)),
        frozenset(days),
        frozenset(months),
        frozenset(day % 7 for day in weekdays),
        either,
        parts[1] == "*",
        zone,
    )
    # A day such as 30 February never comes.
    if not either and not any(
        timing.on(date(2000, 1, 1) + timedelta(n)) for n in range(366 * 28)
    ):
        raise ValueError(f'cron needs five fields, such as "0 3 * * *". Problem: {" ".join(parts[2:4])}')
    return timing
