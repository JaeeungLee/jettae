"""공용 도우미 — 날짜(달력 월 계산)·금액 표시·근거 정렬·입력 검증. 표준 라이브러리만."""
from __future__ import annotations

import calendar as _cal
import datetime as dt
import math
import re
from typing import Iterable, Optional

WEEKDAYS = "월화수목금토일"


class InputError(Exception):
    """잘못된 입력 → api 가 {"error", "hint"} 로 바꾼다."""

    def __init__(self, error: str, hint: str):
        super().__init__(error)
        self.error = error
        self.hint = hint


# ── 날짜 ──────────────────────────────────────────────────────────────────────
def kst_today() -> dt.date:
    try:
        from zoneinfo import ZoneInfo

        tz = ZoneInfo("Asia/Seoul")
    except Exception:  # Windows 등 tzdata 없음 → UTC+9 고정
        tz = dt.timezone(dt.timedelta(hours=9))
    return dt.datetime.now(tz).date()


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_date(value, field: str, required: bool = False) -> Optional[dt.date]:
    if value is None or value == "":
        if required:
            raise InputError(f"{field} 가 필요합니다.", f"{field} 를 YYYY-MM-DD 로 넣어 다시 호출하세요.")
        return None
    if isinstance(value, dt.date):
        return value
    if not isinstance(value, str) or not _DATE_RE.match(value.strip()):
        raise InputError(f"{field} 형식이 잘못됐습니다: {value!r}", f"{field} 는 YYYY-MM-DD 형식(예: 2027-03-15)입니다.")
    try:
        return dt.date.fromisoformat(value.strip())
    except ValueError:
        raise InputError(f"{field} 가 없는 날짜입니다: {value!r}", f"{field} 는 실제 달력 날짜여야 합니다.")


def parse_partial_date(value, field: str) -> Optional[tuple[str, dt.date, dt.date]]:
    """'YYYY' | 'YYYY-MM' | 'YYYY-MM-DD' → (정규화 문자열, 가장 이른 날, 가장 늦은 날)."""
    if value is None or value == "":
        return None
    s = str(value).strip()
    try:
        if re.fullmatch(r"\d{4}", s):
            y = int(s)
            return s, dt.date(y, 1, 1), dt.date(y, 12, 31)
        if re.fullmatch(r"\d{4}-\d{2}", s):
            y, m = int(s[:4]), int(s[5:])
            return s, dt.date(y, m, 1), dt.date(y, m, _cal.monthrange(y, m)[1])
        if _DATE_RE.match(s):
            d = dt.date.fromisoformat(s)
            return s, d, d
    except ValueError:
        pass
    raise InputError(
        f"{field} 형식이 잘못됐습니다: {value!r}",
        f"{field} 는 YYYY-MM-DD, 날짜를 모르면 YYYY-MM 또는 YYYY 로 넣으세요.",
    )


def add_months(d: dt.date, n: int) -> dt.date:
    """달력 월 계산(같은 날짜). 그 달에 같은 날이 없으면 말일. 30일 환산 아님."""
    total = d.year * 12 + (d.month - 1) + n
    y, m = divmod(total, 12)
    m += 1
    return dt.date(y, m, min(d.day, _cal.monthrange(y, m)[1]))


def add_years(d: dt.date, n: int) -> dt.date:
    return add_months(d, 12 * n)


def add_offset(d: dt.date, value: int, unit: str, direction: str = "after") -> dt.date:
    sign = -1 if direction == "before" else 1
    if unit == "month":
        return add_months(d, sign * value)
    if unit == "year":
        return add_years(d, sign * value)
    if unit == "day":
        return d + dt.timedelta(days=sign * value)
    raise ValueError(f"unknown offset unit {unit}")


def iso(d: Optional[dt.date]) -> Optional[str]:
    return d.isoformat() if d else None


def weekday(d: dt.date) -> str:
    return WEEKDAYS[d.weekday()]


# ── 금액 ──────────────────────────────────────────────────────────────────────
def money(manwon: int) -> str:
    """만원 정수 → '1억 6,100만 원'."""
    if manwon == 0:
        return "0원"
    neg = manwon < 0
    v = abs(int(manwon))
    eok, rest = divmod(v, 10000)
    parts = []
    if eok:
        parts.append(f"{eok:,}억")
    if rest:
        parts.append(f"{rest:,}만")
    s = " ".join(parts) + " 원"
    return ("-" if neg else "") + s


def num(v) -> str:
    """계산식 안의 숫자 표시(천 단위 쉼표, 소수는 그대로)."""
    if isinstance(v, float) and not v.is_integer():
        return f"{v:,}"
    return f"{int(v):,}"


def pct(v: float) -> str:
    return f"{v:.2f}%"


def pctp(v: float) -> str:
    return f"{v:g}%p"


def r2(x: float) -> float:
    """금리 가감의 부동소수 꼬리 제거(3.8 - 0.2 → 3.6)."""
    return round(x + 0.0, 2)


# ── 원리금균등 ────────────────────────────────────────────────────────────────
def monthly_payment(principal: float, rate_pct: float, years: int) -> float:
    n = years * 12
    r = rate_pct / 100 / 12
    if r == 0:
        return principal / n
    return principal * r / (1 - (1 + r) ** -n)


def max_principal(annual_cap: float, rate_pct: float, years: int) -> int:
    n = years * 12
    r = rate_pct / 100 / 12
    m = annual_cap / 12
    if r == 0:
        return int(math.floor(m * n))
    return int(math.floor(m * (1 - (1 + r) ** -n) / r))


# ── 근거 id ───────────────────────────────────────────────────────────────────
def source_key(sid: str):
    if "#" in sid:
        head, _, tail = sid.partition("#")
        try:
            return (head, int(tail), "")
        except ValueError:
            return (head, 0, tail)
    return (sid, 0, "")


def sort_sources(ids: Iterable[str]) -> list[str]:
    return sorted({i for i in ids if i}, key=source_key)
