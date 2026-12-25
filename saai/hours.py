"""Time counted only while the office is open."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


class Hours:
    def __init__(self, s):
        self.tz, self.days, self.a, self.b = ZoneInfo(s.timezone), {int(d) for d in s.work_days.split(",") if d.strip()}, s.work_from, s.work_to
        if not self.days or not 0 <= self.a < self.b <= 24:
            raise ValueError("ساعات الدوام في ملف .env غير صحيحة")

    def _day(self, t: datetime) -> tuple[datetime, datetime]:
        d = t.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
        return (d + timedelta(hours=self.a), d + timedelta(hours=self.b)) if d.weekday() in self.days else (d, d)

    def add(self, t: datetime, minutes: float) -> datetime:
        t, left = t.astimezone(self.tz), timedelta(minutes=minutes)
        while True:
            a, b = self._day(t)
            start = max(a, t)
            if start < b:
                if left <= b - start:
                    return start + left
                left -= b - start
            t = (t + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)

    def back(self, t: datetime, minutes: float) -> datetime:
        t, left = t.astimezone(self.tz), timedelta(minutes=minutes)
        while True:
            a, b = self._day(t)
            end = min(b, t)
            if end > a:
                if left < end - a:
                    return end - left
                left -= end - a
            t = t.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(seconds=1)

    def between(self, x: datetime, y: datetime) -> float:
        """Open minutes from x to y, negative when y comes first."""
        if y < x:
            return -self.between(y, x)
        x, y, total = x.astimezone(self.tz), y.astimezone(self.tz), timedelta()
        while x < y:
            a, b = self._day(x)
            total += max(timedelta(), min(b, y) - max(a, x))
            x = (x + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return total.total_seconds() / 60
