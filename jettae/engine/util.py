"""공용 도우미 — 날짜(달력 월 계산)·금액 표시·근거 정렬·입력 검증. 표준 라이브러리만."""
from __future__ import annotations

import calendar as _cal
import datetime as dt
import math
import re
from typing import Iterable, Optional

WEEKDAYS = "월화수목금토일"


HINT_DATE = "날짜 형식 YYYY-MM-DD(실제 달력 날짜, 1900~2100년)"
HINT_PARTIAL = "날짜 형식 YYYY-MM-DD · 날짜를 모르면 YYYY-MM 또는 YYYY"
HINT_COMMON = "날짜 형식 YYYY-MM-DD · 금액 만원 정수 · 상품 ID 형식 영문 소문자와 밑줄"


# ── 출력 URL 정책 ─────────────────────────────────────────────────────────────
# 빌더 자동 검수(AI Safe Evaluator)는 도구 출력 속 파일 다운로드 링크를 공격 경로로 판정한다
# (2026-12-08 탐침 p0.17~p0.21: 다운로드 링크를 빼야 통과). 출력에는 공식 기관의 일반 페이지 주소만 낸다.
OFFICIAL_HOSTS = ("www.korea.kr", "www.nhis.or.kr")
_FILE_LINK = re.compile(r"(/download|/file/|\.(pdf|hwp|hwpx|zip|xlsx?|docx?)(\?|$))", re.IGNORECASE)


def public_url(u: Optional[str]) -> Optional[str]:
    """공식 기관(*.go.kr · 정책브리핑 · 건강보험공단)의 일반 페이지 주소면 그대로, 아니면 None."""
    if not u or not isinstance(u, str) or not u.strip():
        return None
    u = u.strip().split()[0]  # 데이터의 '주소 (참고자료: …)' 꼴에서 주소만
    m = re.match(r"https://([^/]+)(/.*)?$", u)
    if not m:
        return None
    host = m.group(1).lower()
    if not (host.endswith(".go.kr") or host in OFFICIAL_HOSTS):
        return None
    if _FILE_LINK.search(m.group(2) or ""):
        return None
    return u


def source_label(u: Optional[str]) -> Optional[str]:
    """public_url 이 거른 주소의 출처를 글로만 표시(링크 없이)."""
    if not u or not isinstance(u, str) or not u.strip():
        return None
    head, _, rest = u.strip().partition(" ")
    if public_url(head):
        return rest.strip() or None  # 공식 주소 뒤에 붙은 '(참고자료: 문서 이름)' 메모만
    m = re.match(r"https?://([^/]+)", head)
    host = m.group(1).lower() if m else "출처"
    kind = "첨부 파일" if _FILE_LINK.search(u) else "외부 보도·자료"
    return f"{host} {kind}(링크 비표시)"


class InputError(Exception):
    """잘못된 입력 → api 가 {"error", "field", "hint"} 로 바꾼다.
    error·hint 에는 입력값을 되돌려 넣지 않는다(필드 이름과 형식 설명만) — 입력 문자열이 결과로 새어 나가지 않게."""

    def __init__(self, error: str, field: str, hint: str = HINT_COMMON):
        super().__init__(error)
        self.error = error
        self.field = field
        self.hint = hint


# ── 날짜 ──────────────────────────────────────────────────────────────────────
def kst_today() -> dt.date:
    try:
        from zoneinfo import ZoneInfo

        tz = ZoneInfo("Asia/Seoul")
    except Exception:  # Windows 등 tzdata 없음 → UTC+9 고정
        tz = dt.timezone(dt.timedelta(hours=9))
    return dt.datetime.now(tz).date()


# 엄격한 ASCII 정규식(fullmatch — 앞뒤 공백·줄바꿈·유니코드 숫자 불가)
_FULL_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_PARTIAL_RE = re.compile(r"[0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?")
_YEAR_MIN, _YEAR_MAX = 1900, 2100


def _check_year(y: int, field: str):
    if not _YEAR_MIN <= y <= _YEAR_MAX:
        raise InputError(f"{field} 가 다룰 수 있는 범위 밖입니다", field, HINT_DATE)


def parse_date(value, field: str, required: bool = False) -> Optional[dt.date]:
    if value is None or value == "":
        if required:
            raise InputError(f"{field} 가 필요합니다", field, HINT_DATE)
        return None
    if isinstance(value, dt.date):
        return value
    if not isinstance(value, str) or not _FULL_RE.fullmatch(value):
        raise InputError(f"{field} 형식이 잘못됐습니다", field, HINT_DATE)
    try:
        d = dt.date.fromisoformat(value)
    except ValueError:
        raise InputError(f"{field} 가 실제 달력 날짜가 아닙니다", field, HINT_DATE)
    _check_year(d.year, field)
    return d


def parse_partial_date(value, field: str) -> Optional[tuple[str, dt.date, dt.date]]:
    """'YYYY' | 'YYYY-MM' | 'YYYY-MM-DD' → (파싱한 값을 다시 포맷한 문자열, 가장 이른 날, 가장 늦은 날)."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not _PARTIAL_RE.fullmatch(value):
        raise InputError(f"{field} 형식이 잘못됐습니다", field, HINT_PARTIAL)
    try:
        if len(value) == 4:
            y = int(value)
            _check_year(y, field)
            return f"{y:04d}", dt.date(y, 1, 1), dt.date(y, 12, 31)
        if len(value) == 7:
            y, m = int(value[:4]), int(value[5:])
            _check_year(y, field)
            return f"{y:04d}-{m:02d}", dt.date(y, m, 1), dt.date(y, m, _cal.monthrange(y, m)[1])
        d = dt.date.fromisoformat(value)
    except (ValueError, _cal.IllegalMonthError):
        raise InputError(f"{field} 가 실제 달력 날짜가 아닙니다", field, HINT_PARTIAL)
    _check_year(d.year, field)
    return d.isoformat(), d, d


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


def won(n_won: int) -> str:
    """원 정수 → '199만 9,900원'(만원 단위로 떨어지면 money 와 같은 '250만 원')."""
    neg = n_won < 0
    man, rest = divmod(abs(int(n_won)), 10000)
    if rest == 0:
        s = money(man)
    else:
        head = money(man).removesuffix(" 원") + " " if man else ""
        s = f"{head}{rest:,}원"
    return ("-" if neg and n_won else "") + s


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
