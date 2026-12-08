"""check_options · compare_marriage_timing — 상품군별 판정 처리기.

정책 숫자(한도·LTV·소득 상한·금리표·우대·면제 한도)는 모두 loader(data/*.json)에서 읽는다.
근거 id 는 rules.json sources[].supports 칸 경로로 찾는다(src) → 인용 순서가 바뀌어도 맞는 문장을 가리킨다.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import dataclass, field, replace
from typing import Optional

from . import loader
from .contacts import ask
from decimal import ROUND_HALF_UP, Decimal

from .util import (
    InputError,
    add_months,
    add_years,
    iso,
    kst_today,
    max_principal,
    money,
    monthly_payment,
    num,
    parse_date,
    parse_partial_date,
    pct,
    pctp,
    r2,
    sort_sources,
    won,
)

RATE_TABLE_MAX = 60000  # rates.standard_rate_pct_upto_6eok 의 '6억 이하'(만원) — 그 위 세율은 규칙표 범위 밖


def man_round(n_won: int) -> int:
    """원 → 만원(반올림)."""
    return int((Decimal(n_won) / 10000).quantize(Decimal(1), rounding=ROUND_HALF_UP))

PURCHASE_ORDER = [
    "didimdol_general",
    "didimdol_first_time",
    "didimdol_newlywed",
    "didimdol_single",
    "didimdol_newlywed_dedicated",
    "bogeumjari",
    "youth_future_bogeumjari",
    "first_home_acquisition_tax",
    "marriage_tax_credit",
]
JEONSE_ORDER = [
    "beotimok",
    "beotimok_newlywed",
    "beotimok_youth",
    "seoul_newlywed_deposit_interest",
    "marriage_tax_credit",
]
LOAN_CATEGORIES = ("purchase", "jeonse")
HOUSE_TYPES = ("apartment", "villa", "multi_household", "detached", "officetel")
HOUSE_KO = {
    "apartment": "아파트",
    "villa": "연립·다세대(빌라)",
    "multi_household": "다가구",
    "detached": "단독주택",
    "officetel": "오피스텔",
}
REG = "seoul_regulation_status"


def src(pid: str, fld: str) -> str:
    """rules.json 에서 그 칸(fld)을 뒷받침하는 첫 인용의 source_id."""
    for i, s in enumerate(loader.product(pid)["sources"], 1):
        if fld in s.get("supports", []):
            return f"{pid}#{i}"
    raise KeyError(f"{pid}: '{fld}' 를 뒷받침하는 인용이 없음")


def src_any(*pairs: tuple[str, str]) -> str:
    """앞 상품에 그 칸의 인용이 없으면 다음 상품(같은 원문 문장)으로."""
    for pid, fld in pairs:
        try:
            return src(pid, fld)
        except KeyError:
            continue
    raise KeyError(f"인용 없음: {pairs}")


def src_quote(fld: str, must_contain: str, *pids: str) -> str:
    """그 칸을 뒷받침한다고 표시된 인용 가운데 실제 문장에 must_contain 이 든 첫 인용(상품 순서대로)."""
    for pid in pids:
        for i, s in enumerate(loader.product(pid)["sources"], 1):
            if fld in s.get("supports", []) and must_contain in (s.get("quote") or ""):
                return f"{pid}#{i}"
    raise KeyError(f"'{must_contain}' 를 담은 {fld} 인용 없음: {pids}")


def change_sid(pid: str, keyword: str) -> str:
    """changes.json 에서 그 상품에 영향을 준, what 에 keyword 가 든 첫 기록의 source_id."""
    for i, ch in enumerate(loader.changes(), 1):
        if pid in ch.get("affects", []) and keyword in ch.get("what", ""):
            return f"change#{i}"
    raise KeyError(f"변경 기록 없음: {pid} / {keyword}")


# ── 입력 ──────────────────────────────────────────────────────────────────────
@dataclass
class Ctx:
    tx: str
    ms: str
    reg: Optional[tuple]          # (정규화 문자열, 가장 이른 날, 가장 늦은 날)
    wedding: Optional[dt.date]
    app: dt.date
    basis: dt.date
    app_given: bool
    inc_c: Optional[int]
    inc_a: Optional[int]
    age: Optional[int]
    net_assets: Optional[int]
    homeless: bool
    first_time: bool
    house_type: Optional[str]
    price: Optional[int]
    appraisal: Optional[int]
    deposit: Optional[int]
    area: Optional[float]
    years: int
    inputs: dict = field(default_factory=dict)


def _int(v, name, minimum=0):
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or (isinstance(v, float) and not v.is_integer()):
        raise InputError(f"{name} 는 만원 단위 정수여야 합니다", name, "금액 만원 정수(예: 2억 5천만 원 → 25000)")
    v = int(v)
    if v < minimum:
        raise InputError(f"{name} 가 {minimum}보다 작습니다", name, f"{minimum} 이상의 정수")
    return v


def _bool(v, name):
    if isinstance(v, bool):
        return v
    raise InputError(f"{name} 는 true/false 여야 합니다", name, "true 또는 false")


def make_ctx(
    transaction,
    marital_status,
    marriage_registration_date=None,
    wedding_date=None,
    application_date=None,
    income_couple=None,
    income_applicant=None,
    applicant_age=None,
    net_assets=None,
    homeless=True,
    first_time_buyer=False,
    house_type=None,
    price=None,
    appraisal=None,
    deposit=None,
    area_m2=None,
    loan_years=30,
    basis_date=None,
) -> Ctx:
    if transaction not in LOAN_CATEGORIES:
        raise InputError("transaction 이 잘못됐습니다", "transaction", "purchase(구입) 또는 jeonse(전세)")
    if marital_status not in ("married", "engaged", "single"):
        raise InputError("marital_status 가 잘못됐습니다", "marital_status",
                         "married(혼인신고 완료) · engaged(결혼 예정) · single(미혼)")
    if house_type is not None and house_type not in HOUSE_TYPES:
        raise InputError("house_type 이 잘못됐습니다", "house_type", " · ".join(HOUSE_TYPES))
    basis = parse_date(basis_date, "basis_date") or kst_today()
    app = parse_date(application_date, "application_date")
    reg = parse_partial_date(marriage_registration_date, "marriage_registration_date")
    if reg is not None and marital_status == "married" and reg[1] <= basis < reg[2]:
        # '혼인신고 완료'라고 했으므로 신고일은 기준일 이전 — 기간을 기준일까지로 좁힌다(예정 신고일이면 좁히지 않음)
        reg = (reg[0], reg[1], basis)
    wedding = parse_date(wedding_date, "wedding_date")
    years = _int(loan_years, "loan_years", 1)
    age = _int(applicant_age, "applicant_age")
    if area_m2 is not None:
        if isinstance(area_m2, bool) or not isinstance(area_m2, (int, float)) or not math.isfinite(area_m2) or area_m2 <= 0:
            raise InputError("area_m2 가 잘못됐습니다", "area_m2", "전용면적(㎡) 양수(예: 59)")
        area_m2 = float(area_m2)
    c = Ctx(
        tx=transaction,
        ms=marital_status,
        reg=reg,
        wedding=wedding,
        app=app or basis,
        basis=basis,
        app_given=app is not None,
        inc_c=_int(income_couple, "income_couple"),
        inc_a=_int(income_applicant, "income_applicant"),
        age=age,
        net_assets=_int(net_assets, "net_assets"),
        homeless=_bool(homeless, "homeless"),
        first_time=_bool(first_time_buyer, "first_time_buyer"),
        house_type=house_type,
        price=_int(price, "price"),
        appraisal=_int(appraisal, "appraisal"),
        deposit=_int(deposit, "deposit"),
        area=area_m2,
        years=years,
    )
    c.inputs = {
        "transaction": c.tx,
        "marital_status": c.ms,
        "marriage_registration_date": reg[0] if reg else None,
        "wedding_date": iso(wedding),
        "application_date": iso(c.app),
        "income_couple": c.inc_c,
        "income_applicant": c.inc_a,
        "applicant_age": c.age,
        "net_assets": c.net_assets,
        "homeless": c.homeless,
        "first_time_buyer": c.first_time,
        "house_type": c.house_type,
        "price": c.price,
        "appraisal": c.appraisal,
        "deposit": c.deposit,
        "area_m2": c.area,
        "loan_years": c.years,
    }
    return c


# ── 가구 판정(신혼 7년 / 결혼예정 N개월) ─────────────────────────────────────
@dataclass
class HH:
    kind: str                    # "newlywed" | "single" | "married_old"
    known: bool                  # False → 입력이 없어 conditions 로 둔 상태
    text: str
    engaged: bool = False        # 결혼예정자로 인정됨(신고 전)
    window_start: Optional[dt.date] = None
    missing: str = ""            # known=False 일 때 조건 문장


def household(c: Ctx, years_max: int, window_months: int) -> HH:
    if c.ms == "single":
        return HH("single", True, "미혼(결혼 계획 없음)")
    if c.ms == "married":
        if c.reg is None:
            return HH("newlywed", False, "혼인신고 완료(신고일 입력 없음)",
                      missing=f"혼인신고일이 신청일부터 {years_max}년 이내여야 함(혼인신고일 입력 없음)")
        s, lo, hi = c.reg
        if lo > c.app:
            h = _engaged(c, window_months)
            h.text = f"혼인신고일({s})이 신청일({iso(c.app)}) 뒤라 신청일 현재는 결혼예정자로 봄 — " + h.text
            return h
        if lo == hi and add_years(lo, years_max) == c.app:
            return HH("newlywed", False,
                      f"혼인신고 {s} → 신청일 {iso(c.app)}이 혼인 {years_max}년이 되는 날(경계일 포함 여부는 원문에 없음 — 포함으로 판정)",
                      missing=f"신청일이 혼인 {years_max}년이 되는 날 — '{years_max}년 이내'에 그날이 들어가는지 원문에 없음(확인 필요)")
        if add_years(lo, years_max) >= c.app:
            return HH("newlywed", True, f"혼인신고 {s} → 신청일 {iso(c.app)} 현재 혼인 {years_max}년 이내")
        if add_years(hi, years_max) < c.app:
            return HH("married_old", True, f"혼인신고 {s} → 신청일 {iso(c.app)} 현재 혼인 {years_max}년 초과")
        return HH("newlywed", False, f"혼인신고 {s}",
                  missing=f"혼인신고일이 신청일({iso(c.app)})부터 {years_max}년 이내여야 함(날짜로 확인 필요)")
    return _engaged(c, window_months)


def _engaged(c: Ctx, n: int) -> HH:
    if c.wedding is None:
        return HH("newlywed", False, "결혼예정(예식일 입력 없음)", engaged=True,
                  missing=f"결혼예정일이 신청일부터 {n}개월 이내여야 함(예식일 입력 없음)")
    start = add_months(c.wedding, -n)
    w, a = iso(c.wedding), iso(c.app)
    if c.app < start:
        return HH("single", True,
                  f"예식일 {w}이 신청일 {a}부터 {n}개월 밖이라 결혼예정자로 인정되지 않음(인정은 신청일이 {iso(start)} 이후일 때)",
                  window_start=start)
    if c.app > c.wedding:
        return HH("single", True, f"예식일 {w}이 신청일 {a}보다 앞섬 — 결혼예정자가 아니므로 혼인신고 후 신혼가구로 신청해야 함",
                  window_start=start)
    return HH("newlywed", True,
              f"예식일 {w}이 신청일 {a}부터 {n}개월 이내 → 결혼예정자로 신혼가구 인정(인정 시작 {iso(start)}, 경계일 포함 여부는 원문에 없음)",
              engaged=True, window_start=start)


def incomes(c: Ctx, hh: HH) -> tuple[Optional[int], Optional[int], str]:
    """(판정 소득, 신청인 소득, 소득 이름). 신혼·기혼은 부부합산, 미혼(결혼예정 창 밖 포함)은 본인."""
    if hh.kind in ("newlywed", "married_old"):
        return c.inc_c, c.inc_a, "부부합산 연소득"
    if c.ms == "single":
        own = c.inc_c if c.inc_c is not None else c.inc_a
    else:  # 결혼예정이지만 창 밖 → 신청인 본인
        own = c.inc_a
    return own, own, "본인 연소득"


# ── 결과 꾸러미 ───────────────────────────────────────────────────────────────
ORDER = {"가능": 0, "확인 필요": 1, "불가": 2}
# 조건 문장의 '(○○ 입력 없음)' → 요약에 드러낼 핵심 입력 이름. 세대주 여부·순자산처럼 늘 비는 칸은 conditions 에만 둔다.
_MISS_RE = re.compile(r"([가-힣·]+(?: [가-힣·]+)*) 입력 없음")
KEY_INPUTS = {
    "소득": "소득", "신청인 소득": "신청인 소득", "가격": "주택 가격", "매매가": "매매가", "주택 평가액·매매가": "주택 가격",
    "보증금": "보증금", "나이": "나이", "면적": "면적", "주택 종류": "주택 종류", "예식일": "예식일",
    "혼인신고일": "혼인신고일", "신고일": "혼인신고일",
}


class R:
    def __init__(self, pid: str):
        self.pid = pid
        self.p = loader.product(pid)
        self.verdict = "가능"
        self.reasons: list[dict] = []
        self.conditions: list[str] = []
        self.limit = None
        self.rate = None
        self.benefit = None
        self.confidence = self.p["confidence"] if self.p["confidence"] in ("상", "중", "하") else "하"
        self.summary_override: Optional[str] = None
        self.first_fail: Optional[str] = None
        self.first_check: Optional[str] = None
        self.missing: list[str] = []   # 판정·한도에 쓰는 입력 중 빠진 것(요약에 '조건부'로 드러낸다)

    def ok(self, text: str, sid: str):
        self.reasons.append({"text": text, "source_id": sid})

    def calc(self, text: str, sid: str):
        """한도·금리·혜택 계산 근거 — 판정이 '가능'일 때만 내보낸다(불가 상품에 적용 안 된 우대가 보이지 않게)."""
        self.reasons.append({"text": text, "source_id": sid, "_calc": True})

    def fail(self, text: str, sid: str):
        self.reasons.append({"text": text, "source_id": sid})
        if self.first_fail is None:
            self.first_fail = text
        self.verdict = "불가"

    def check(self, text: str, sid: str):
        self.reasons.append({"text": text, "source_id": sid})
        if self.first_check is None:
            self.first_check = text
        if self.verdict == "가능":
            self.verdict = "확인 필요"

    def cond(self, text: str):
        if text not in self.conditions:
            self.conditions.append(text)
        m = _MISS_RE.search(text)
        if m and m.group(1) in KEY_INPUTS and KEY_INPUTS[m.group(1)] not in self.missing:
            self.missing.append(KEY_INPUTS[m.group(1)])

    def ambiguous(self, text: str, sid: str):
        """입력 기간(연도·연월) 양 끝에서 판정이 갈림 → 불가·가능과 무관하게 '확인 필요'."""
        self.reasons.append({"text": text, "source_id": sid})
        self.verdict = "확인 필요"
        self.summary_override = f"확인 필요 — {text}"
        self.cond("혼인신고 날짜(YYYY-MM-DD)가 있으면 판정 가능")

    def lower_confidence(self, level: str):
        rank = {"상": 0, "중": 1, "하": 2}
        if rank[level] > rank[self.confidence]:
            self.confidence = level

    def out(self) -> dict:
        if self.summary_override:
            summary = self.summary_override
        elif self.verdict == "불가":
            summary = f"불가 — {self.first_fail}"
        elif self.verdict == "확인 필요":
            summary = f"확인 필요 — {self.first_check}"
        else:
            bits = []
            if self.limit:
                bits.append(f"한도 {self.limit['display']}({self.limit['binding']})")
            if self.rate:
                label = "이자지원금리" if self.p["category"] == "subsidy" else "금리"
                bits.append(f"{label} {pct(self.rate['pct'])}")
            if self.benefit:
                bits.append(f"혜택 {self.benefit['display']}")
            if self.missing:
                unc = []
                if self.p["category"] in ("purchase", "jeonse", "subsidy"):
                    unc += [x for x, v in (("한도", self.limit), ("금리", self.rate)) if not v]
                elif not self.benefit:
                    unc.append("혜택액")
                summary = f"가능(조건부) — 입력 없음: {'·'.join(self.missing)}. 아래 조건을 충족하면 가능"
                if bits:
                    summary += " — " + ", ".join(bits)
                if unc:
                    summary += f" · {'·'.join(unc)}: 입력이 없어 셀 수 없음"
            else:
                summary = "가능" + (" — " + ", ".join(bits) if bits else "")
        if self.verdict != "가능":
            # 불가·확인 필요에는 숫자를 붙이지 않는다(지어낸 숫자로 읽히지 않게)
            limit, rate, benefit = None, None, None
            reasons = [{"text": x["text"], "source_id": x["source_id"]} for x in self.reasons if not x.get("_calc")]
        else:
            limit, rate, benefit = self.limit, self.rate, self.benefit
            reasons = [{"text": x["text"], "source_id": x["source_id"]} for x in self.reasons]
        return {
            "product_id": self.pid,
            "name": self.p["name"],
            "category": self.p["category"],
            "verdict": self.verdict,
            "summary": summary,
            "reasons": reasons,
            "limit": limit,
            "rate": rate,
            "benefit": benefit,
            "conditions": self.conditions,
            "confidence": self.confidence,
            "source_ids": sort_sources(r["source_id"] for r in reasons),
        }


# ── 공용 조각 ─────────────────────────────────────────────────────────────────
def _homeless(r: R, c: Ctx, sid: str):
    if not c.homeless:
        r.fail("세대원 전원이 무주택이어야 함 — 입력: 주택 있음", sid)
    else:
        r.ok("무주택(입력)", sid)


def _net_assets(r: R, c: Ctx, label_basis: str = "부부합산"):
    na = r.p["net_assets"].get("net_assets_max")
    if na is None:
        return
    sid = src(r.pid, "net_assets.net_assets_max")
    if c.net_assets is None:
        r.cond(f"{label_basis} 순자산 {money(na)} 이하여야 함(순자산 입력 없음)")
    elif c.net_assets > na:
        r.fail(f"{label_basis} 순자산 {num(c.net_assets)} > 상한 {num(na)}", sid)
    else:
        r.ok(f"{label_basis} 순자산 {num(c.net_assets)} ≤ {num(na)}", sid)


def _grid_rate(grid: dict, income: Optional[int], col_val, col_kind: str):
    """금리표(행=소득 상한, 열=만기 또는 보증금 상한). (금리, 행 설명, 열 설명) 또는 None."""
    cols = grid["cols"]
    if col_kind == "term":
        if col_val not in cols:
            return None
        ci = cols.index(col_val)
        col_txt = f"{col_val}년"
    else:  # 보증금 상한(이하), None = 초과
        ci = None
        for i, cv in enumerate(cols):
            if cv is None or col_val <= cv:
                ci = i
                break
        prev = cols[ci - 1] if ci > 0 else None
        if cols[ci] is None:
            col_txt = f"보증금 {num(prev)} 초과"
        else:
            col_txt = f"보증금 {num(prev) + ' 초과 ~ ' if prev else ''}{num(cols[ci])} 이하"
    if income is None:
        return None
    rows = grid["rows"]
    for ri, rv in enumerate(rows):
        if income <= rv:
            prev = rows[ri - 1] if ri > 0 else None
            row_txt = f"소득 {num(prev) + ' 초과 ~ ' if prev else ''}{num(rv)} 이하"
            return grid["values_pct"][ri][ci], row_txt, col_txt
    return None


def _grid_max(grid: dict, col_val, col_kind: str):
    """만기(또는 보증금) 열의 최고금리(1인 소득 특례 가산의 기준)."""
    cols = grid["cols"]
    if col_kind == "term":
        if col_val not in cols:
            return None
        ci = cols.index(col_val)
    else:
        ci = next(i for i, cv in enumerate(cols) if cv is None or col_val <= cv)
    return max(row[ci] for row in grid["values_pct"])


def _limit(r: R, c: Ctx, *, limit_max: int, limit_sid: str, ltv: Optional[int], ltv_sid: Optional[str],
           value: Optional[int], value_label: str, price_cap: bool, price_sid: Optional[str],
           dti_pct: Optional[int], dti_sid: Optional[str], dti_income: Optional[int], dti_income_label: str,
           rate_pct: Optional[float], room_deduction: bool):
    """한도 = min(평가액 × LTV, 매매가, 상품 한도) → DTI 원리금균등 검산."""
    cands = []
    parts = []
    if value is not None and ltv is not None:
        v = value * ltv // 100
        cands.append((v, f"{value_label} × LTV {ltv}%"))
        parts.append(f"{value_label} {num(value)} × {ltv}% = {num(v)}")
        r.calc(f"LTV {ltv}%(수도권·규제지역)", ltv_sid)
    if price_cap and c.price is not None:
        cands.append((c.price, "매매가"))
        parts.append(f"매매가 {num(c.price)}")
        r.calc("매매가 이내", price_sid)
    cands.append((limit_max, "상품 한도"))
    parts.append(f"상품 한도 {num(limit_max)}")
    r.calc(f"상품 한도 {money(limit_max)} 이내", limit_sid)
    if value is None:
        r.cond(f"주택 평가액·매매가 입력 없음 — 한도는 상품 한도 {money(limit_max)} 이내에서 평가액 × LTV로 정해짐")
        return
    amount, binding = min(cands, key=lambda t: t[0])  # 같은 값이면 앞(LTV → 매매가 → 상품 한도)
    calc = f"min({', '.join(parts)}) = {num(amount)}만 원"
    if dti_pct is not None:
        if rate_pct is None or dti_income is None:
            r.cond(f"DTI {dti_pct}% 이내여야 함({'소득' if dti_income is None else '금리'} 입력 없음으로 검산 못 함)")
        else:
            r.calc(f"DTI {dti_pct}% 이내", dti_sid)
            cap = dti_income * dti_pct / 100
            m = monthly_payment(amount, rate_pct, c.years)
            if m * 12 > cap:
                new = max_principal(cap, rate_pct, c.years)
                calc += (f" · DTI 검산: {dti_income_label} {num(dti_income)} × {dti_pct}% = 연 {num(round(cap))} < 연 상환액 "
                         f"{num(round(m * 12))}({pct(rate_pct)}·{c.years}년 원리금균등) → DTI가 한도를 {num(new)}로 묶음")
                amount, binding = new, f"DTI {dti_pct}%"
            else:
                calc += (f" · DTI 검산: {dti_income_label} {num(dti_income)} × {dti_pct}% = 연 {num(round(cap))} ≥ 연 상환액 "
                         f"{num(round(m * 12))}(월 {m:.1f}, {pct(rate_pct)}·{c.years}년 원리금균등) → DTI는 한도를 묶지 않음")
    if room_deduction:
        calc += " · 방공제(최우선변제소액임차보증금)를 차감하면 그만큼 줄어듦(차감액 확인 필요)"
        r.cond("방공제(최우선변제소액임차보증금) 차감 시 한도 감액 — 차감액은 수탁은행 심사로 정해짐(확인 필요)")
    r.limit = {"amount": int(amount), "display": money(int(amount)), "binding": binding, "calc": calc}


def _house_purchase(r: R, c: Ctx, *, area_max: Optional[float], value_max: Optional[int], value: Optional[int],
                    allowed_sid: str, area_sid: Optional[str], value_sid: Optional[str]):
    house = r.p["house"]
    ht = c.house_type
    if ht is None:
        r.cond("주택(아파트·연립·다세대·다가구·단독)이어야 함(주택 종류 입력 없음)")
    elif ht == "officetel":
        if house.get("officetel_allowed") is False and r.p["family"] == "didimdol":
            r.fail("대상은 '주택'(공부상 주거 전용면적 85㎡ 이하 주택)으로 한정 — 오피스텔을 명시적으로 빼는 문장은 없으나 "
                   "기금에 오피스텔구입자금이 별도 상품으로 있어 불가로 봄(해석, 신뢰도 중). "
                   f"오피스텔은 기금 오피스텔구입자금 별도 — 확인 필요({ask('hug')})", allowed_sid)
            r.lower_confidence("중")
        else:
            r.fail("오피스텔은 대상 주택이 아님", allowed_sid)
    elif ht not in house.get("allowed_types", []):
        r.fail(f"{HOUSE_KO[ht]}는 대상 주택 유형이 아님", allowed_sid)
    else:
        r.ok(f"주택 유형: {HOUSE_KO[ht]}", allowed_sid)
    if area_max is not None:
        if c.area is None:
            if area_max < 85:
                r.cond(f"전용면적 {area_max:g}㎡ 이하여야 함(면적 입력 없음)")
        elif c.area > area_max:
            r.fail(f"전용면적 {c.area:g}㎡ > 상한 {area_max:g}㎡", area_sid)
        else:
            r.ok(f"전용면적 {c.area:g}㎡ ≤ {area_max:g}㎡", area_sid)
    if value_max is not None:
        if value is None:
            r.cond(f"담보주택 평가액 {money(value_max)} 이하여야 함(가격 입력 없음)")
        elif value > value_max:
            r.fail(f"담보주택 평가액 {num(value)} > 상한 {num(value_max)}", value_sid)
        else:
            r.ok(f"담보주택 평가액 {num(value)} ≤ {num(value_max)}", value_sid)


def _contradiction(r: R, c: Ctx, sid: str):
    """생애최초라고 했는데 지금 주택이 있다고 함 → 두 입력이 함께 성립할 수 없다."""
    if c.first_time and not c.homeless:
        r.check("입력이 모순(주택 보유 중이면 생애최초 아님) — 확인 필요", sid)


def _age_adult(r: R, c: Ctx, sid: str):
    if c.age is not None and c.age < 19:
        r.fail(f"민법상 성년이어야 함 — 입력: 만 {c.age}세", sid)


# ── 디딤돌 4트랙 + 신혼부부전용 구입자금 ─────────────────────────────────────
def assess_didimdol(pid: str, c: Ctx) -> R:
    r = R(pid)
    p = r.p
    gen = "didimdol_general"
    nl = loader.product("didimdol_newlywed")["eligibility"]
    hh = household(c, nl["newlywed_marriage_years_max"], nl["engaged_window_months"])
    inc, inc_app, inc_label = incomes(c, hh)
    unmarried_single = hh.kind == "single"  # 미혼(결혼예정 창 밖 포함) → 미혼 단독세대주로 본다
    elig = p["eligibility"]
    gen_p = loader.product(gen)

    _homeless(r, c, src(gen, "eligibility.homeless_household_required"))
    r.cond("세대주여야 함(세대주 여부 입력 없음)")
    _age_adult(r, c, src(gen, "eligibility.adult_required"))

    exception = False
    newly = hh.kind == "newlywed"
    # ── 가구 요건
    if pid in ("didimdol_newlywed", "didimdol_newlywed_dedicated"):
        nsid = src(pid, "eligibility.newlywed_marriage_years_max")
        if not newly:
            extra = ""
            if c.ms == "engaged" and hh.window_start and c.app < hh.window_start:
                extra = f" — 혼인신고를 먼저 하거나, {iso(hh.window_start)} 이후 결혼예정자로 접수"
            r.fail(f"신혼가구(혼인 7년 이내 또는 3개월 이내 결혼예정)가 아님: {hh.text}{extra}", nsid)
        else:
            r.ok(f"신혼가구: {hh.text}", nsid)
            if not hh.known:
                r.cond(hh.missing)
        if pid == "didimdol_newlywed_dedicated":
            fsid = src(pid, "eligibility.first_time_buyer_required")
            if not c.first_time:
                r.fail("생애최초 주택구입자(세대원 전원 최초 구입 + 기금 구입·중도금대출 이력 없음)여야 함 — 입력: 생애최초 아님", fsid)
            else:
                r.ok("생애최초 주택구입자(입력)", fsid)
                _contradiction(r, c, fsid)
                r.cond("기금 구입·중도금대출 이용 이력(상환 포함)이 없어야 함")
    elif pid == "didimdol_single":
        msid = src(pid, "eligibility.marital_status")
        if c.ms == "married" and hh.kind != "single":
            r.fail("미혼 단독세대주 전용 조항 — 입력: 혼인신고 완료(기혼)", msid)
        else:
            if c.ms == "engaged" and newly:
                r.ok("혼인신고 전이라 가족관계증명서상 배우자 없음(미혼)으로 봄 — 결혼예정 신혼가구로는 디딤돌(신혼가구)도 판정", msid)
            else:
                r.ok("미혼(가족관계증명서상 배우자 없음) 단독세대주로 봄", msid)
            min_age = elig["single_householder_min_age"]
            if c.age is None:
                r.cond(f"대출접수일 현재 만 {min_age}세 이상이어야 함(나이 입력 없음)")
            elif c.age < min_age:
                r.fail(f"만 {min_age}세 이상의 미혼 단독세대주만 — 입력: 만 {c.age}세", msid)
            else:
                r.ok(f"대출접수일 현재 만 {c.age}세 ≥ {min_age}세", msid)
            r.cond("단독세대주여야 함(직계존속·미성년 형제자매 부양 6개월 미만 포함)")
    else:  # 일반 · 생애최초
        if unmarried_single:
            min_age = p["eligibility"]["single_householder_min_age"]
            age_sid = src(pid, "eligibility.single_householder_min_age")
            if c.age is not None and c.age < min_age:
                r.fail(f"만 {min_age}세 미만 단독세대주는 대출 제외(미성년 형제·자매 또는 직계존·비속과 6개월 이상 동일세대 부양 예외) — 입력: 만 {c.age}세, {hh.text}", age_sid)
            else:
                r.fail("미혼 단독세대주는 '만 30세 이상 미혼 단독세대주' 조항으로 판정 → 디딤돌(만 30세 이상 미혼 단독세대주) 결과 참조",
                       src("didimdol_single", "eligibility.marital_status"))
                if c.age is None:
                    r.cond(f"미혼 단독세대주는 만 {min_age}세 이상이어야 함(나이 입력 없음)")
        if pid == "didimdol_first_time":
            fsid = src(pid, "eligibility.first_time_buyer_required")
            if not c.first_time:
                r.fail("생애최초 주택구입자여야 함 — 입력: 생애최초 아님", fsid)
            else:
                r.ok("생애최초 주택구입자(입력)", fsid)
                _contradiction(r, c, fsid)
                r.cond("기금 구입·중도금대출 이용 이력(상환 포함)이 없어야 함")
        elif newly:
            r.ok(f"신혼가구: {hh.text}", src("didimdol_newlywed", "eligibility.newlywed_marriage_years_max"))

    # ── 소득
    income = p["income"]
    if pid == "didimdol_single":
        cap = income["income_couple_max_first_time"] if c.first_time else income["income_couple_max"]
        cap_sid = src(pid, "income.income_couple_max_first_time" if c.first_time else "income.income_couple_max")
        label = "본인 연소득"
        if c.ms == "engaged":
            inc = c.inc_a
        elif c.ms == "single":
            inc = c.inc_c if c.inc_c is not None else c.inc_a
        else:  # 기혼 → 이 조항은 이미 불가, 본인 소득 판정은 의미 없음
            inc, cap = None, None
    else:
        cap = income["income_couple_max"]
        cap_sid = src(pid, "income.income_couple_max")
        label = inc_label
    exc_max = income.get("income_applicant_exception_max")
    if cap is None:
        pass
    elif inc is None:
        r.cond(f"{label} {num(cap)} 이하여야 함(소득 입력 없음)")
    elif inc <= cap:
        r.ok(f"{label} {num(inc)} ≤ {num(cap)}", cap_sid)
    elif exc_max is not None and newly and c.ms != "single":
        esid = src(pid, "income.income_applicant_exception_max")
        if inc_app is None:
            r.check(f"{label} {num(inc)} > {num(cap)} — 신청인 1인 소득이 {num(exc_max)} 이하면 1인 소득 특례로 가능(신청인 소득 입력 없음)", esid)
        elif inc_app <= exc_max:
            exception = True
            r.ok(f"{label} {num(inc)} > {num(cap)}이지만 신청인 1인 소득 {num(inc_app)} ≤ {num(exc_max)} → 1인 소득 특례", esid)
            r.ok("특례 적용자(대출신청인)가 매매계약의 매수인인 경우에만 신청 가능(기금 공지 136)",
                 src_any((pid, "eligibility.applicant_must_be_buyer_when_exception"),
                         ("didimdol_newlywed", "eligibility.applicant_must_be_buyer_when_exception")))
            r.cond("1인 소득 특례 적용자(대출신청인)가 매매계약의 매수인이어야 함")
        else:
            r.fail(f"{label} {num(inc)} > {num(cap)}이고 신청인 1인 소득 {num(inc_app)} > {num(exc_max)}", esid)
    else:
        extra = ""
        if pid == "didimdol_general" and c.first_time:
            extra = " — 생애최초는 디딤돌(생애최초 주택구입자) 결과 참조"
        if pid == "didimdol_general" and newly:
            extra = " — 신혼가구는 디딤돌(신혼가구) 결과 참조"
        r.fail(f"{label} {num(inc)} > 상한 {num(cap)}{extra}", cap_sid)
    _net_assets(r, c)

    # ── 주택
    value = c.appraisal if c.appraisal is not None else c.price
    house = p["house"]
    _house_purchase(r, c, area_max=house.get("area_max_m2"), value_max=house.get("value_max"), value=value,
                    allowed_sid=src(pid, "house.allowed_types"), area_sid=src(pid, "house.area_max_m2"),
                    value_sid=src(pid, "house.value_max"))

    # ── 금리
    rates = p["rates"]
    grid_pid = gen if "grid_ref" in rates else pid
    grid = loader.product(grid_pid)["rates"]["grid"]
    grid_sid = src(grid_pid, "rates.grid")
    rate_val = None
    if exception:
        mx = _grid_max(grid, c.years, "term")
        if mx is not None:
            add = income["exception_rate_add_pctp"]
            rate_val = r2(mx + add)
            rate_calc = f"1인 소득 특례: {c.years}년 최고금리 {pct(mx)} + {pctp(add)} = {pct(rate_val)}"
            r.calc(f"1인 소득 특례 금리: 만기별 최고금리 + {pctp(add)}", src(pid, "income.exception_rate_add_pctp"))
    else:
        g = _grid_rate(grid, inc, c.years, "term")
        if g is not None:
            rate_val = g[0]
            rate_calc = f"금리표 {g[1]} · {g[2]} = {pct(g[0])}"
    if rate_val is not None:
        r.calc("금리표(소득 구간 × 만기)", grid_sid)
        pref, pref_name, pref_sid = 0.0, None, None
        if pid == "didimdol_newlywed":
            pref, pref_name, pref_sid = rates["newlywed_pref_pctp"], "신혼", src(pid, "rates.newlywed_pref_pctp")
        elif pid in ("didimdol_first_time", "didimdol_single") and c.first_time:
            pref, pref_name, pref_sid = rates["first_time_pref_pctp"], "생애최초", src(pid, "rates.first_time_pref_pctp")
        elif pid == "didimdol_general" and (newly or c.first_time):
            names = {x["name"]: x["pctp"] for x in rates["preferential_exclusive"]}
            pref_name = "신혼" if newly else "생애최초"
            pref = names["신혼가구" if newly else "생애최초주택구입자"]
            pref_sid = src(pid, "rates.preferential_exclusive")
        if pref:
            pref = min(pref, rates.get("preferential_cap_pctp", pref))
            rate_val = r2(rate_val - pref)
            rate_calc += f" − {pref_name} 우대 {pctp(pref)}(중복 불가) = {pct(rate_val)}"
            r.calc(f"{pref_name} 우대 {pctp(pref)}(우대 중복 적용 불가)", pref_sid)
        elif pid == "didimdol_newlywed_dedicated":
            rate_calc += "(신혼·생애최초 우대 없음 — 우대는 자녀 수·청약·전자계약만)"
            r.calc("금리우대는 자녀 수 기준(신혼·생애최초 우대 없음)", src(pid, "rates.newlywed_or_first_time_pref"))
        floor = rates.get("floor_pct")
        if floor is not None and rate_val < floor:
            rate_val = floor
            rate_calc += f" → 하한 {pct(floor)}"
        r.rate = {"pct": rate_val, "calc": rate_calc}
    elif inc is not None and c.years not in grid["cols"]:
        r.cond(f"대출기간 {c.years}년은 금리표 칸({'·'.join(str(x) for x in grid['cols'])}년)에 없음 — 금리 확인 필요")

    # ── 한도
    lim = p["limit"]
    if pid == "didimdol_single" and c.first_time:
        limit_max, limit_sid = lim["limit_max_first_time"], src(pid, "limit.limit_max_first_time")
    else:
        limit_max, limit_sid = lim["limit_max"], src(pid, "limit.limit_max")
    ld = p["ltv_dti"]
    if "ltv_pct_capital_or_regulated" in ld:
        ltv, ltv_fld = ld["ltv_pct_capital_or_regulated"], "ltv_dti.ltv_pct_capital_or_regulated"
    elif c.first_time and "ltv_pct_if_first_time_capital_or_regulated" in ld:
        ltv, ltv_fld = ld["ltv_pct_if_first_time_capital_or_regulated"], "ltv_dti.ltv_pct_if_first_time_capital_or_regulated"
    else:
        ltv, ltv_fld = ld["ltv_pct"], "ltv_dti.ltv_pct"
    dti_income = inc_app if exception else inc
    dti_label = "신청인 1인 연소득" if exception else label
    if exception:
        r.calc("1인 소득 특례 적용자는 신청인 1인 소득·부채로 DTI 산정",
             src_any((pid, "income.exception_dti_basis"), ("didimdol_newlywed", "income.exception_dti_basis")))
    _limit(r, c, limit_max=limit_max, limit_sid=limit_sid, ltv=ltv, ltv_sid=src(pid, ltv_fld), value=value,
           value_label="평가액", price_cap=lim.get("capped_by_purchase_price", False),
           # 신혼부부전용 구입자금 #8 은 supports 에 capped_by_purchase_price 가 있으나 인용은 대출금액 산식뿐 → '매매가' 문장을 인용
           price_sid=src_quote("limit.capped_by_purchase_price", "매매", pid, "didimdol_newlywed", gen),
           dti_pct=ld.get("dti_pct"),
           # didimdol_single#7 은 supports 에 dti_pct 가 있으나 인용이 LTV 문장뿐 → 일반 페이지의 "DTI : 60% 이내"를 인용
           dti_sid=src(gen if pid == "didimdol_single" else pid, "ltv_dti.dti_pct"), dti_income=dti_income, dti_income_label=dti_label,
           rate_pct=rate_val, room_deduction=True)
    return r


# ── 보금자리론 ────────────────────────────────────────────────────────────────
def assess_bogeumjari(c: Ctx) -> R:
    pid = "bogeumjari"
    r = R(pid)
    p = r.p
    el = p["eligibility"]
    hh = household(c, el["newlywed_marriage_years_max"], el["engaged_window_months"])
    inc, inc_app, label = incomes(c, hh)
    newly = hh.kind == "newlywed"
    _age_adult(r, c, src(pid, "eligibility.adult_required"))
    if not c.homeless:
        r.check("본건 담보주택 제외 무주택 또는 1주택(일시적 2주택은 처분 조건) — 주택이 있으면 보유 수·처분 조건 확인 필요", src(pid, "eligibility.house_count_rule"))
    else:
        r.ok("무주택(본건 제외 무주택 또는 1주택까지 가능)", src(pid, "eligibility.house_count_rule"))
    # 소득
    inc_d = p["income"]
    if newly:
        cap, cap_sid = inc_d["income_newlywed_max"], src(pid, "income.income_newlywed_max")
        r.ok(f"신혼가구(혼인 7년 이내 또는 결혼예정 3개월 이내): {hh.text}", src(pid, "eligibility.engaged_window_months") if hh.engaged else src(pid, "eligibility.newlywed_marriage_years_max"))
        if not hh.known:
            r.cond(hh.missing)
    else:
        cap, cap_sid = inc_d["income_couple_max"], src(pid, "income.income_couple_max")
    exc = inc_d.get("income_applicant_exception_max")
    if inc is None:
        r.cond(f"{label} {num(cap)} 이하여야 함(소득 입력 없음)")
    elif inc <= cap:
        r.ok(f"{label} {num(inc)} ≤ {num(cap)}", cap_sid)
    elif newly and exc is not None:
        esid = src(pid, "income.income_applicant_exception_max")
        if inc_app is None:
            r.check(f"{label} {num(inc)} > {num(cap)} — 채무자 1인 소득 {num(exc)} 이하면 신혼소득특례로 가능(신청인 소득 입력 없음)", esid)
        elif inc_app <= exc:
            r.ok(f"{label} {num(inc)} > {num(cap)}이지만 채무자 1인 소득 {num(inc_app)} ≤ {num(exc)} → 신혼소득특례", esid)
        else:
            r.fail(f"{label} {num(inc)} > {num(cap)}이고 채무자 1인 소득 {num(inc_app)} > {num(exc)}", esid)
    else:
        r.fail(f"{label} {num(inc)} > 상한 {num(cap)}", cap_sid)
    # 주택
    house = p["house"]
    ht = c.house_type
    if ht == "officetel":
        r.fail("공부상 주택이 아닌 경우(주거용 오피스텔 등)는 취급 불가", src(pid, "house.officetel_allowed"))
    elif ht is None:
        r.cond("공부상 주택(아파트·연립·다세대·단독)이어야 함(주택 종류 입력 없음)")
    elif ht in house["allowed_types"]:
        r.ok(f"주택 유형: {HOUSE_KO[ht]}", src(pid, "house.allowed_types"))
    vmax = house["value_max"]
    vals = [v for v in (c.price, c.appraisal) if v is not None]
    if not vals:
        r.cond(f"시세·감정가·매매가 모두 {money(vmax)} 이하여야 함(가격 입력 없음)")
    elif max(vals) > vmax:
        r.fail(f"시세·감정가·매매가 중 하나라도 {num(vmax)} 초과면 취급 불가 — 입력 최대 {num(max(vals))}", src(pid, "house.value_max"))
    else:
        r.ok(f"시세·감정가·매매가 ≤ {num(vmax)}", src(pid, "house.value_max"))
    value = min(vals) if vals else None
    value_label = "평가액" if c.appraisal is not None and c.appraisal == value else "매매가"
    if c.appraisal is not None and c.price is not None:
        r.calc("구입용도는 가격정보와 매매가 중 낮은 금액을 평가액으로", src(pid, "house.valuation_rule"))
    # LTV
    ld = p["ltv_dti"]
    if c.first_time:
        ltv = ld["ltv_pct_first_time_capital_or_regulated"]
        ltv_sid = src(pid, "ltv_dti.ltv_pct_first_time_capital_or_regulated")
        r.calc("생애최초 주택구입자(채무자·배우자가 주택을 소유한 사실 없음) — 생애최초 LTV 적용", src(pid, "eligibility.first_time_definition"))
        _contradiction(r, c, src(pid, "eligibility.first_time_definition"))
        base = ld["ltv_pct_apartment"] if ht == "apartment" else ld["ltv_pct_other_housing"]
        if base < ltv and value is not None:
            r.calc("제7장 LTV 초과분은 생애최초 특례구입자금보증으로", src(pid, "formula"))
            r.cond(f"생애최초 특례구입자금보증(HF) 승인 전제 — 미승인이면 {'아파트' if ht == 'apartment' else '기타주택'} {base}%로 "
                   f"{money(min(value * base // 100, p['limit']['limit_max_first_time']))}(보증 심사 필요)")
        r.cond("생애최초 LTV는 실행일 현재 임대차 없는 구입용도에만")
    else:
        if ht is None:
            base = ld["ltv_pct_other_housing"]
            r.cond(f"주택 종류 입력 없음 → 기타주택 LTV {base}%로 계산(아파트면 {ld['ltv_pct_apartment']}%)")
        else:
            base = ld["ltv_pct_apartment"] if ht == "apartment" else ld["ltv_pct_other_housing"]
        ltv_sid = src(pid, "ltv_dti.ltv_pct_apartment")
        real_demand = c.homeless and value is not None and value <= vmax and inc is not None and inc <= inc_d["income_couple_max"]
        if real_demand:
            ltv = base
            r.calc("규제지역이어도 실수요자(구입용도·무주택·6억 이하·부부합산 7천 이하)는 LTV 미차감", src(pid, "ltv_dti.regulated_deduction_exempt"))
        else:
            ltv = base - ld["regulated_area_deduction_pctp"]
            r.calc(f"규제지역 LTV {pctp(ld['regulated_area_deduction_pctp'])} 차감", src(pid, "ltv_dti.regulated_area_deduction_pctp"))
    limit_max = p["limit"]["limit_max_first_time"] if c.first_time else p["limit"]["limit_max"]
    limit_sid = src(pid, "limit.limit_max_first_time" if c.first_time else "limit.limit_max")
    # 금리
    rates = p["rates"]
    base_tbl = rates["base_by_term_pct"]["아낌e"]
    rate_val = None
    if str(c.years) in base_tbl:
        b = base_tbl[str(c.years)]
        sur = rates["regulated_area_surcharge_pctp"]
        rate_val = r2(b + sur)
        calc = f"아낌e {c.years}년 {pct(b)}[{rates['as_of']} 공시] + 규제지역 가산 {pctp(sur)}"
        r.calc(f"금리: 아낌e 만기별 금리 — {rates['as_of']}", src(pid, "rates.base_by_term_pct"))
        tsid = src(pid, "rates.base_by_term_pct")
        m = re.search(r"((?:\d+년,?\s*)+)은 특정요건 충족 필요", loader.product(pid)["sources"][int(tsid.split("#")[1]) - 1]["quote"])
        if m and f"{c.years}년" in m.group(1):  # 금리표 원문 문장에서 읽는다(현재 '40년, 50년은 특정요건 충족 필요')
            r.cond(f"{c.years}년 만기는 특정요건 충족 필요(보금자리론 금리표 원문: '{m.group(0)}')")
        r.calc(f"규제지역 담보 {pctp(sur)} 가산", src(pid, "rates.regulated_area_surcharge_pctp"))
        nw = next(x for x in rates["preferential"] if x["name"] == "신혼가구")
        pref_cap = inc_d["income_couple_max"]  # 원문: 우대금리 7천만원 이하(대출신청 8,500만원 이하)
        if newly and inc is not None and inc <= pref_cap:
            rate_val = r2(rate_val - nw["pctp"])
            calc += f" − 신혼 우대 {pctp(nw['pctp'])}"
            r.calc(f"신혼 우대 {pctp(nw['pctp'])}(부부합산 {num(pref_cap)} 이하)", src(pid, "rates.preferential"))
        elif newly and inc is not None:
            calc += f"(신혼 우대 {pctp(nw['pctp'])}는 부부합산 {num(pref_cap)} 이하만 — 미적용)"
            r.calc(f"신혼 우대는 부부합산 {num(pref_cap)} 이하만(대출 신청은 {num(inc_d['income_newlywed_max'])}까지)", src(pid, "rates.preferential"))
        calc += f" = {pct(rate_val)} (저소득청년·전자약정 우대 미반영)"
        r.rate = {"pct": rate_val, "calc": calc}
    else:
        r.cond(f"대출기간 {c.years}년은 금리표({'·'.join(base_tbl)}년)에 없음 — 금리 확인 필요")
    dti = ld["dti_pct"] - ld["dti_regulated_deduction_pctp"]
    r.calc(f"DTI {ld['dti_pct']}%, 규제지역 {pctp(ld['dti_regulated_deduction_pctp'])} 차감", src(pid, "ltv_dti.dti_regulated_deduction_pctp"))
    _limit(r, c, limit_max=limit_max, limit_sid=limit_sid, ltv=ltv, ltv_sid=ltv_sid, value=value, value_label=value_label,
           price_cap=False, price_sid=None, dti_pct=dti, dti_sid=src(pid, "ltv_dti.dti_pct"), dti_income=inc,
           dti_income_label=label, rate_pct=rate_val, room_deduction=False)
    if r.limit:
        r.limit["calc"] += " · 선순위채권·지역별 소액보증금 차감 전"
    r.cond("수도권·규제지역 구입용도는 실행 후 6개월 이내 전입(토지거래허가증 제출 시 면제)")
    return r


def assess_youth_future(c: Ctx) -> R:
    pid = "youth_future_bogeumjari"
    r = R(pid)
    status = r.p["eligibility"]["status"]
    r.check(f"{status} — 금리·한도 미정. 판정하지 않음", src(pid, "eligibility.status"))
    r.lower_confidence("하")
    r.cond("출시 공고 후 한국주택금융공사 원문으로 다시 판정(보도 기준: 만 39세 이하 생애최초 · 4억 이하 · 85㎡ 이하 비아파트 · 소득 7천 이하 — 미확정)")
    r.summary_override = f"확인 필요 — 2027년 1월 출시 예정(잠정)이며 금리·한도 미정. {ask('hf')}에 출시 공고 확인"
    return r


# ── 세제 ──────────────────────────────────────────────────────────────────────
def assess_acq_tax(c: Ctx) -> R:
    pid = "first_home_acquisition_tax"
    r = R(pid)
    p = r.p
    el, house, lim = p["eligibility"], p["house"], p["limit"]
    s1 = src(pid, "eligibility.first_time_both_spouses")
    acq = c.app
    if not c.first_time:
        r.fail("취득일 현재 본인·배우자 모두 주택을 소유한 사실이 없어야 함 — 입력: 생애최초 아님", s1)
    else:
        r.ok("본인·배우자 주택 소유 사실 없음(생애최초, 입력)", s1)
        _contradiction(r, c, s1)
    if c.age is not None and c.age < 19:
        r.fail(f"취득자가 미성년자면 제외 — 입력: 만 {c.age}세", src(pid, "eligibility.minor_excluded"))
    sunset = dt.date.fromisoformat(el["sunset_acquisition_date"])
    if acq > sunset:
        r.check(f"감면은 {el['sunset_acquisition_date']} 취득분까지 — 그 뒤 연장 여부 확인 필요", src(pid, "eligibility.sunset_acquisition_date"))
    if c.house_type == "officetel":
        sid = src(pid, "house.officetel_allowed")
        if acq.year >= 2027:
            r.check("현행 조문의 '주택'에 주거용 오피스텔은 들어가지 않음. 2026 지방세제 개편안이 주거용 오피스텔 포함을 추진하지만 국회 통과 미확인 — "
                    f"2027년 취득분은 확인 필요({ask('gu_tax')})", sid)
            r.ok("2026 지방세제 개편안: 주거용 오피스텔 감면 대상 포함 추진(국회 미확인)", change_sid(pid, "오피스텔"))
        else:
            r.fail("현행 조문의 '주택'(지방세법 제11조제1항제8호)에 주거용 오피스텔은 들어가지 않음(현행 불가)", sid)
            r.ok("2026 지방세제 개편안이 주거용 오피스텔 포함을 추진하나 국회 통과 미확인 — 2027년 취득분은 확인 필요", change_sid(pid, "오피스텔"))
    pmax = el["acquisition_price_max"]
    if c.price is None:
        r.cond(f"취득당시가액 {money(pmax)} 이하여야 함(매매가 입력 없음)")
    elif c.price > pmax:
        r.fail(f"취득당시가액 {num(c.price)} > {num(pmax)}", src(pid, "eligibility.acquisition_price_max"))
    else:
        r.ok(f"취득당시가액 {num(c.price)} ≤ {num(pmax)}", src(pid, "eligibility.acquisition_price_max"))
    r.cond("본인 거주 목적 · 유상거래(부담부증여 제외) · 대한민국 국적")
    r.cond("취득일부터 3년 이내 매각·증여(배우자 지분 제외)하거나 임대 등 다른 용도로 쓰면 감면액 추징")
    r.cond("취득일부터 60일 이내 취득세 신고 때 감면 신청(취득일 = 잔금일로 가정, 확인 필요)")
    if c.price is not None and r.verdict != "불가":
        # 계산은 원 단위 정수로(만원 소수점 버림 방지). amount 는 반올림한 만원, display 는 원 단위까지.
        rate = p["rates"]["standard_rate_pct_upto_6eok"]
        small_cap, other_cap = lim["exemption_cap_small_house"], lim["exemption_cap_other"]
        small_area, small_price = house["small_house_area_max_m2"], house["small_house_price_max_capital"]
        if c.price <= RATE_TABLE_MAX:
            tax = int(Decimal(c.price) * 10000 * Decimal(str(rate)) / 100)  # 원
            tax_txt = f"산출세액 = {num(c.price)}만 원 × {rate:g}% = {won(tax)}"
            r.calc(f"표준세율: 6억 이하 {rate:g}%", src(pid, "rates.standard_rate_pct_upto_6eok"))
        else:
            tax = None
            tax_txt = f"취득가 6억 초과 → 산출세액이 {money(small_cap)}을 넘음(6억 초과 세율은 규칙표 범위 밖)"

        def ben(cap):
            cap_w = cap * 10000
            if tax is None:
                return cap_w, f"{won(cap_w)} 공제"
            if tax <= cap_w:
                return tax, f"{won(tax)} 전액 면제"
            return cap_w, f"{won(cap_w)} 공제 후 {won(tax - cap_w)} 납부"

        small_possible = c.house_type in (None, "villa") and c.price <= small_price
        r.calc(f"그 밖의 주택: 산출세액 {num(other_cap)}만 원 이하 면제, 초과 시 {num(other_cap)}만 원 공제", src(pid, "limit.exemption_cap_other"))
        if small_possible:
            r.calc(f"전용 {small_area:g}㎡ 이하 · 수도권 {money(small_price)} 이하 공동주택(아파트 제외): {num(small_cap)}만 원 한도", src(pid, "house.small_house_rule"))
            r.calc(f"소형주택 한도 {num(small_cap)}만 원", src(pid, "limit.exemption_cap_small_house"))
        if small_possible and c.area is None:
            a_w, a_txt = ben(small_cap)
            b_w, b_txt = ben(other_cap)
            if c.house_type is None:
                r.cond("소형주택(300 한도)은 아파트가 아닌 공동주택(연립·다세대)만 — 주택 종류 입력 없음")
            r.benefit = {
                "amount": man_round(min(a_w, b_w)),
                "display": f"{small_area:g}㎡ 이하 {won(a_w)} / {small_area:g}㎡ 초과 {won(b_w)}",
                "calc": f"{tax_txt}. {small_area:g}㎡ 이하: {a_txt}(한도 {money(small_cap)}) / {small_area:g}㎡ 초과: {b_txt}(한도 {money(other_cap)}) — 면적 입력이 없어 둘 다 표시, amount 는 작은 쪽(만원 반올림)",
            }
        else:
            is_small = small_possible and c.area is not None and c.area <= small_area
            cap = small_cap if is_small else other_cap
            amt_w, txt = ben(cap)
            why = f"전용 {c.area:g}㎡ ≤ {small_area:g}㎡ 연립·다세대 → 한도 {money(small_cap)}" if is_small else f"그 밖의 주택 → 한도 {money(other_cap)}"
            if c.house_type == "multi_household":
                r.cond("다가구 구분 호수는 소형주택(300 한도)일 수 있음 — 원문 미대조(확인 필요)")
            r.benefit = {"amount": man_round(amt_w), "display": f"{won(amt_w)} 감면", "calc": f"{tax_txt}. {why}: {txt}(amount 는 만원 반올림)"}
    return r


def assess_marriage_credit(c: Ctx) -> R:
    pid = "marriage_tax_credit"
    r = R(pid)
    p = r.p
    sid = src(pid, "eligibility.marriage_registration_deadline")
    sid_from = src(pid, "eligibility.marriage_registration_from")
    deadline = dt.date.fromisoformat(p["eligibility"]["marriage_registration_deadline"])
    start = dt.date.fromisoformat(p["eligibility"]["marriage_registration_from"])
    per = p["limit"]["credit_per_person"]
    if c.ms == "single":
        r.fail("혼인신고(예정)가 없음 — 해당 없음", sid)
        return r
    if c.reg is not None:
        s, lo, hi = c.reg
        label = f"혼인신고 {s}"
    elif c.ms == "married":
        lo, hi = None, c.basis
        label = f"혼인신고 완료(기준일 {iso(c.basis)} 이전)"
    else:  # 결혼예정: 신청일 현재 미신고 → 신고는 신청일 뒤
        lo, hi = c.app, None
        label = f"신청일 {iso(c.app)} 현재 혼인신고 전"
    dl, st = iso(deadline), iso(start)
    # 하한: 부칙(2025-01-01 시행, 시행 이후 확정신고·연말정산분부터) → 2024-01-01 이후 혼인신고분부터
    if hi is not None and hi < start:
        r.fail(f"{label} — {st} 이전 혼인신고분은 공제 대상이 아님(국세청 안내: 적용기간 2024~2026년 혼인신고분)", sid_from)
        return r
    if c.ms == "married" and c.reg is None:
        r.check(f"혼인신고일 입력 없음 — {st}~{dl}에 혼인신고했으면 1인 {money(per)}(부부 각자 최대 {money(per * 2)}), "
                f"그 전 신고분은 대상 아님", sid_from)
        r.cond("혼인신고일 입력 없음 — 날짜(연도만도 가능)가 있으면 판정 가능")
        return r
    if hi is not None and hi <= deadline:
        r.ok(f"{label} → 현행법 {dl} 이전 혼인신고분 공제", sid)
        disp = f"1인 {money(per)}(부부 각자 받으면 최대 {money(per * 2)})"
        if c.reg is not None and hi.year < c.basis.year:
            # 이미 지난 과세기간 — 「다음 연말정산에서 받는다」로 읽히지 않게
            y = hi.year if lo is None or lo.year == hi.year else f"{lo.year}~{hi.year}"
            disp = f"1인 {money(per)}({y}년 귀속분 — 그해 연말정산·종합소득세 신고에서 공제)"
            r.cond(f"{y}년 귀속 공제 — 그해 연말정산·종합소득세 신고에서 받았는지 확인. 못 받았으면 경정청구로 받을 수 있는지 {ask('nts')}에 확인")
        r.benefit = {
            "amount": per,
            "display": disp,
            "calc": f"1인당 min({num(per)}, 혼인신고한 해의 종합소득산출세액) — 평생 1회",
        }
        r.cond("혼인신고한 해의 종합소득산출세액이 있어야 함(산출세액 한도)")
        r.cond("평생 1회 · 혼인관계증명서 제출(근로자는 다음 해 2월 급여일까지 회사, 아니면 5월 종합소득 신고)")
    elif lo is not None and lo > deadline:
        r.check(f"{label} — 현행 조문은 {dl} 이전 혼인신고분만. 2027년 신고분 연장 여부는 국회 개정 미확인({ask('nts')})", sid)
        r.ok("정부 2026 세제개편안: 혼인세액공제 폐지 후 재정지원 전환(국회 결론 미확인)", change_sid(pid, "세제개편안"))
    elif c.ms == "engaged" and c.reg is None and lo is not None and lo <= deadline:
        r.ok(f"{label} — {dl}까지 혼인신고하면 공제 대상(현행법)", sid)
        r.cond(f"{dl}까지 혼인신고해야 함(2027년 신고분은 국회 개정 미확인 — 확인 필요)")
        r.benefit = {
            "amount": per,
            "display": f"1인 {money(per)}({dl}까지 신고 시, 부부 각자 최대 {money(per * 2)})",
            "calc": f"1인당 min({num(per)}, 종합소득산출세액) — 평생 1회",
        }
    else:
        r.check(f"{label} — {dl} 이전 신고면 가능, 그 뒤면 국회 개정 미확인(신고일 확인 필요, {ask('nts')})", sid)
    return r


# ── 전세: 버팀목 · 신혼부부전용 전세 · 청년전용 버팀목 · 서울시 이자지원 ────────
def _jeonse_common(r: R, c: Ctx, *, homeless_sid: str, lease_sid: str):
    _homeless(r, c, homeless_sid)
    r.ok("주택임대차계약 체결 + 임차보증금 5% 이상 지급 후 신청", lease_sid)
    r.cond("임대차계약 체결 + 보증금 5% 이상 지급")
    r.cond("세대주(예비 세대주 포함)여야 함(세대주 여부 입력 없음)")


def _jeonse_house(r: R, c: Ctx, *, deposit_max: int, deposit_sid: str, area_max: Optional[float] = 85):
    house = r.p["house"]
    sid = src(r.pid, "house.allowed_types")
    ht = c.house_type
    if ht == "officetel":
        if house.get("officetel_allowed"):
            r.ok("주거용 오피스텔도 대상(85㎡ 이하)" if r.pid != "seoul_newlywed_deposit_interest" else "주거용 오피스텔도 대상", sid)
            r.cond("주거용 오피스텔이어야 함(업무용 제외)")
        else:
            r.fail("오피스텔은 대상 아님", sid)
    elif ht is None:
        r.cond("대상 주택(주택 또는 주거용 오피스텔)이어야 함(주택 종류 입력 없음)")
    else:
        r.ok(f"주택 유형: {HOUSE_KO[ht]}", sid)
    if area_max is not None:
        if c.area is not None and c.area > area_max:
            r.fail(f"임차 전용면적 {c.area:g}㎡ > {area_max:g}㎡", src(r.pid, "house.area_max_m2"))
        elif c.area is not None:
            r.ok(f"임차 전용면적 {c.area:g}㎡ ≤ {area_max:g}㎡", src(r.pid, "house.area_max_m2"))
    if c.deposit is None:
        r.cond(f"임차보증금 {money(deposit_max)} 이하여야 함(보증금 입력 없음)")
    elif c.deposit > deposit_max:
        r.fail(f"임차보증금 {num(c.deposit)} > 상한 {num(deposit_max)}", deposit_sid)
    else:
        r.ok(f"임차보증금 {num(c.deposit)} ≤ {num(deposit_max)}", deposit_sid)


def _jeonse_limit(r: R, c: Ctx, limit_max: int, limit_sid: str, ratio: int, ratio_sid: str, guarantee_text: str):
    r.calc(f"호당 한도 {money(limit_max)}", limit_sid)
    r.calc(f"보증금의 {ratio}% 이내", ratio_sid)
    if c.deposit is None:
        r.cond(f"한도는 min({money(limit_max)}, 보증금 × {ratio}%)(보증금 입력 없음)")
        return
    v = c.deposit * ratio // 100
    amount, binding = min([(v, f"보증금 × {ratio}%"), (limit_max, "호당 한도")], key=lambda t: t[0])
    r.limit = {"amount": amount, "display": money(amount), "binding": binding,
               "calc": f"min(보증금 {num(c.deposit)} × {ratio}% = {num(v)}, 호당 한도 {num(limit_max)}) = {num(amount)}만 원 · {guarantee_text}"}
    r.cond(guarantee_text)


def _jeonse_rate(r: R, grid: dict, inc: Optional[int], c: Ctx, exception_add: Optional[float] = None, exc_sid=None):
    if c.deposit is None or inc is None:
        return
    if exception_add is not None:
        mx = _grid_max(grid, c.deposit, "deposit")
        val = r2(mx + exception_add)
        r.calc(f"1인 소득 특례 금리: 보증금별 최고금리 + {pctp(exception_add)}(최초 신규 시)", exc_sid)
        r.rate = {"pct": val, "calc": f"1인 소득 특례: 보증금 구간 최고금리 {pct(mx)} + {pctp(exception_add)} = {pct(val)}(최초 신규 시에만)"}
        return
    g = _grid_rate(grid, inc, c.deposit, "deposit")
    if g is None:
        return
    r.calc("금리표(소득 구간 × 보증금 구간)", src(r.pid, "rates.grid"))
    r.rate = {"pct": g[0], "calc": f"금리표 {g[1]} · {g[2]} = {pct(g[0])}(변동금리, 전자계약 우대 미반영)"}


def assess_beotimok(c: Ctx) -> R:
    pid = "beotimok"
    r = R(pid)
    p = r.p
    nl = loader.product("beotimok_newlywed")["eligibility"]
    hh = household(c, nl["newlywed_marriage_years_max"], nl["engaged_window_months"])
    inc, inc_app, label = incomes(c, hh)
    newly = hh.kind == "newlywed"
    _jeonse_common(r, c, homeless_sid=src(pid, "eligibility.homeless_household_required"),
                   lease_sid=src(pid, "eligibility.lease_contract_and_5pct_paid"))
    _age_adult(r, c, src(pid, "eligibility.householder_includes_prospective"))
    r.cond("대출접수일 현재 공공임대주택 입주 중이 아니어야 함")
    if newly:
        r.ok(f"신혼가구(기금 FAQ: 혼인신고 7년 이내 또는 결혼예정 3개월 이내): {hh.text}", src(pid, "eligibility.newlywed_definition_ref"))
        r.lower_confidence("중")
        if not hh.known:
            r.cond(hh.missing)
        cap, cap_sid = p["income"]["income_couple_max_newlywed"], src(pid, "income.income_couple_max_newlywed")
        dmax, dsid = p["house"]["deposit_max_capital_newlywed"], src(pid, "house.deposit_max_capital_newlywed")
        lmax, lsid = p["limit"]["limit_max_capital_newlywed"], src(pid, "limit.limit_max_capital_newlywed")
        ratio, rsid = p["limit"]["ratio_pct_newlywed"], src(pid, "limit.ratio_pct_newlywed")
    else:
        if c.ms != "single":
            r.ok(f"신혼가구 아님 → 일반가구(본인 단독): {hh.text}", src(pid, "eligibility.newlywed_definition_ref"))
        cap, cap_sid = p["income"]["income_couple_max"], src(pid, "income.income_couple_max")
        dmax, dsid = p["house"]["deposit_max_capital"], src(pid, "house.deposit_max_capital")
        lmax, lsid = p["limit"]["limit_max_capital"], src(pid, "limit.limit_max_capital")
        ratio, rsid = p["limit"]["ratio_pct"], src(pid, "limit.ratio_pct")
    if inc is None:
        r.cond(f"{label} {num(cap)} 이하여야 함(소득 입력 없음)")
    elif inc <= cap:
        r.ok(f"{label} {num(inc)} ≤ {num(cap)}", cap_sid)
    else:
        extra = " — 버팀목 일반에는 1인 소득 특례가 없음" if newly else ""
        r.fail(f"{label} {num(inc)} > 상한 {num(cap)}{extra}", cap_sid)
    _net_assets(r, c)
    _jeonse_house(r, c, deposit_max=dmax, deposit_sid=dsid, area_max=p["house"]["area_max_m2"])
    _jeonse_limit(r, c, lmax, lsid, ratio, rsid, "보증기관(HF·HUG) 보증한도 이내")
    _jeonse_rate(r, p["rates"]["grid"], inc, c)
    return r


def assess_beotimok_newlywed(c: Ctx) -> R:
    pid = "beotimok_newlywed"
    r = R(pid)
    p = r.p
    el = p["eligibility"]
    hh = household(c, el["newlywed_marriage_years_max"], el["engaged_window_months"])
    inc, inc_app, label = incomes(c, hh)
    _jeonse_common(r, c, homeless_sid=src(pid, "eligibility.homeless_household_required"),
                   lease_sid=src(pid, "eligibility.lease_contract_and_5pct_paid"))
    r.cond("대출접수일 현재 공공임대주택 입주 중이 아니어야 함")
    nsid = src(pid, "eligibility.newlywed_marriage_years_max")
    exception = False
    if hh.kind != "newlywed":
        extra = ""
        if c.ms == "engaged" and hh.window_start and c.app < hh.window_start:
            extra = f" — 혼인신고를 접수 전에 하거나, {iso(hh.window_start)}(예식 − {el['engaged_window_months']}개월) 이후 결혼예정자로 접수"
        r.fail(f"신혼가구(혼인 7년 이내 또는 3개월 이내 결혼예정)가 아님: {hh.text}{extra}", nsid)
    else:
        r.ok(f"신혼가구: {hh.text}", nsid)
        if not hh.known:
            r.cond(hh.missing)
        if hh.engaged:
            r.cond("결혼예정자로 받으면 대출 후 3개월(사유서 시 실행일부터 최장 6개월) 안에 배우자 등재 주민등록등본 제출 — 미제출 시 기한이익상실")
        inc_d = p["income"]
        cap, exc = inc_d["income_couple_max"], inc_d["income_applicant_exception_max"]
        isid = src(pid, "income.income_couple_max")
        if inc is None:
            r.cond(f"부부합산 연소득 {num(cap)} 이하(또는 신청인 1인 {num(exc)} 이하)여야 함(소득 입력 없음)")
        elif inc <= cap:
            r.ok(f"부부합산 연소득 {num(inc)} ≤ {num(cap)}", isid)
        elif inc_app is None:
            r.check(f"부부합산 연소득 {num(inc)} > {num(cap)} — 신청인 1인 소득이 {num(exc)} 이하면 특례로 가능(신청인 소득 입력 없음)", isid)
        elif inc_app <= exc:
            exception = True
            r.ok(f"부부합산 {num(inc)} > {num(cap)}이지만 신청인 1인 소득 {num(inc_app)} ≤ {num(exc)} → 1인 소득 특례", isid)
            r.ok("특례 적용자(대출신청인)가 임대차계약의 임차인이어야 함", src(pid, "eligibility.applicant_must_be_tenant_when_exception"))
            r.cond("1인 소득 특례 적용자(대출신청인)가 임대차계약의 임차인이어야 함")
        else:
            r.fail(f"부부합산 연소득 {num(inc)} > {num(cap)}이고 신청인 1인 소득 {num(inc_app)} > {num(exc)}", isid)
    _net_assets(r, c)
    _jeonse_house(r, c, deposit_max=p["house"]["deposit_max_capital"], deposit_sid=src(pid, "house.deposit_max_capital"),
                  area_max=p["house"]["area_max_m2"])
    _jeonse_limit(r, c, p["limit"]["limit_max_capital"], src(pid, "limit.limit_max_capital"), p["limit"]["ratio_pct"],
                  src(pid, "limit.ratio_pct"), "보증기관(HF·HUG) 보증한도 이내")
    _jeonse_rate(r, p["rates"]["grid"], inc, c,
                 exception_add=p["income"]["exception_rate_add_pctp"] if exception else None,
                 exc_sid=src(pid, "income.exception_rate_add_pctp"))
    return r


def assess_beotimok_youth(c: Ctx) -> R:
    pid = "beotimok_youth"
    r = R(pid)
    p = r.p
    el = p["eligibility"]
    nl = loader.product("beotimok_newlywed")["eligibility"]
    hh = household(c, nl["newlywed_marriage_years_max"], nl["engaged_window_months"])
    inc, inc_app, label = incomes(c, hh)
    newly = hh.kind == "newlywed"
    _jeonse_common(r, c, homeless_sid=src(pid, "eligibility.homeless_household_required"),
                   lease_sid=src(pid, "eligibility.lease_contract_and_5pct_paid"))
    asid = src(pid, "eligibility.age_min")
    lo, hi = el["age_min"], el["age_max"]
    if c.age is None:
        r.cond(f"대출접수일 현재 만 {lo}~{hi}세(나이 입력 없음)")
    elif c.age < lo or c.age > hi:
        r.fail(f"대출접수일 현재 만 {lo}~{hi}세 세대주만 — 입력: 만 {c.age}세(중소·중견기업 재직 등은 병역기간만큼 최대 만 39세까지 연장 — 해당하면 확인 필요)", asid)
    else:
        r.ok(f"대출접수일 현재 만 {c.age}세(만 {lo}~{hi}세)", asid)
    inc_d = p["income"]
    if newly:
        cap, cap_sid = inc_d["income_couple_max_newlywed"], src(pid, "income.income_couple_max_newlywed")
        r.ok(f"신혼가구: {hh.text}", src("beotimok", "eligibility.newlywed_definition_ref"))
        r.lower_confidence("중")
    else:
        cap, cap_sid = inc_d["income_couple_max"], src(pid, "income.income_couple_max")
    if inc is None:
        r.cond(f"{label} {num(cap)} 이하여야 함(소득 입력 없음)")
    elif inc <= cap:
        r.ok(f"{label} {num(inc)} ≤ {num(cap)}", cap_sid)
    else:
        r.fail(f"{label} {num(inc)} > 상한 {num(cap)}", cap_sid)
    _net_assets(r, c)
    under25_single = (not newly) and c.age is not None and c.age < 25
    area_max = p["house"]["area_max_m2_single_under25"] if under25_single else p["house"]["area_max_m2"]
    _jeonse_house(r, c, deposit_max=p["house"]["deposit_max"], deposit_sid=src(pid, "house.deposit_max"), area_max=area_max)
    if under25_single:
        lmax, lsid = p["limit"]["limit_max_single_under25"], src(pid, "limit.limit_max_single_under25")
        r.cond(f"만 25세 미만 단독세대주는 전용 {area_max:g}㎡ 이하")
    else:
        lmax, lsid = p["limit"]["limit_max"], src(pid, "limit.limit_max")
    _jeonse_limit(r, c, lmax, lsid, p["limit"]["ratio_pct"], src(pid, "limit.ratio_pct"), "보증기관(HF·HUG) 보증한도 이내")
    if inc is not None:
        by = p["rates"]["by_income_pct"]
        for k in sorted(by, key=int):
            if inc <= int(k):
                r.calc("금리(소득 구간, 보증금 3억 이하 단일 열)", src(pid, "rates.by_income_pct"))
                r.rate = {"pct": by[k], "calc": f"{label} {num(inc)} → {num(int(k))} 이하 구간 {pct(by[k])}(변동금리) · "
                                                "금리표 구간 경계는 원문 금리표 이미지 기준(인용은 금리 값만) — 확인 필요"}
                break
    return r


def assess_seoul(c: Ctx) -> R:
    pid = "seoul_newlywed_deposit_interest"
    r = R(pid)
    p = r.p
    el = p["eligibility"]
    hh = household(c, el["newlywed_marriage_years_max"], el["engaged_window_months"])
    inc = c.inc_c if hh.kind == "newlywed" else incomes(c, hh)[0]
    nsid = src(pid, "eligibility.engaged_window_months")
    if hh.kind != "newlywed":
        extra = ""
        if c.ms == "engaged" and hh.window_start and c.app < hh.window_start:
            extra = f" — 대출신청일이 {iso(hh.window_start)}(예식 − {el['engaged_window_months']}개월) 이후면 예비신혼부부로 인정"
        r.fail(f"혼인신고 7년 이내 신혼부부 또는 6개월 이내 결혼식 예정 예비신혼부부만: {hh.text}{extra}", nsid)
    else:
        r.ok(f"신혼부부(혼인신고 7년 이내) 또는 예비신혼부부(대출신청일부터 6개월 이내 결혼식): {hh.text}", nsid)
        if not hh.known:
            r.cond(hh.missing)
        if hh.engaged:
            r.ok("대출신청일 = 은행이 대출신청을 접수하고 보증서 발급신청한 날", src(pid, "eligibility.engaged_window_anchor"))
            r.cond("예비신혼부부는 대출실행일부터 6개월 이내 혼인관계증명서 제출(미제출 시 이자지원 중단·즉시 상환)")
    isid = src(pid, "income.income_couple_max")
    cap = p["income"]["income_couple_max"]
    if inc is None:
        r.cond(f"부부합산 연소득 {num(cap)} 이하여야 함(소득 입력 없음)")
    elif inc <= cap:
        r.ok(f"부부합산 연소득 {num(inc)} ≤ {num(cap)}", isid)
    else:
        r.fail(f"부부합산 연소득 {num(inc)} > 상한 {num(cap)}", isid)
    if not c.homeless:
        r.fail("본인 및 배우자 무주택이어야 함 — 입력: 주택 있음", src(pid, "eligibility.homeless_both_required"))
    else:
        r.ok("본인 및 배우자 무주택(입력)", src(pid, "eligibility.homeless_both_required"))
    r.cond("대출명의자(임차인·추천서 신청자)가 세대주여야 함(입력 없음)")
    r.cond("서울시민이거나 최초 대출 실행일 기준 1개월 이내 서울 전입")
    r.cond("본인·배우자 모두 생애 최초 1회만 · 서울시 다른 임차보증금 지원 수혜 중이면 종료 후")
    r.cond("기금 전세대출(버팀목류)과 같은 집에 함께 받을 수 없음(택1)")
    _jeonse_house(r, c, deposit_max=p["house"]["deposit_max"], deposit_sid=src(pid, "house.deposit_max"), area_max=None)
    _jeonse_limit(r, c, p["limit"]["limit_max"], src(pid, "limit.limit_max"), p["limit"]["ratio_pct"], src(pid, "limit.ratio_pct"),
                  "한국주택금융공사 보증서 발급 가능 금액 이내(협약은행 사전상담)")
    if inc is not None and inc <= cap:
        rates = p["rates"]
        table = rates["subsidy_by_income_pct"]
        keys = sorted(table, key=int)
        sub, prev = None, None
        for k in keys:
            if inc <= int(k):
                sub = table[k]
                band = f"{num(int(prev)) + ' 초과 ~ ' if prev else '0 ~ '}{num(int(k))} 이하"
                break
            prev = k
        calc = f"이자지원금리 {pct(sub)}(부부합산 {num(inc)} → {band} 구간)"
        r.calc("이자지원금리 표(소득 구간)", src(pid, "rates.subsidy_by_income_pct"))
        if hh.engaged and hh.kind == "newlywed":
            extra = next(x for x in rates["extra_choose_one"] if "예비신혼" in x["name"])
            sub = r2(min(sub + extra["pctp"], rates["subsidy_max_pct"]))
            calc += f" + 예비신혼부부 추가 {pctp(extra['pctp'])}(최초 대출 시만) = {pct(sub)}"
            r.calc(f"예비신혼부부 추가 이자지원 {pctp(extra['pctp'])}", src(pid, "rates.extra_choose_one"))
        calc += (f". 본인부담금리 = 대출금리({rates['loan_rate_formula']}) − 이자지원금리, 최저 {pct(rates['borrower_floor_pct'])}"
                 f" — rate.pct 는 내는 금리가 아니라 서울시가 대신 내 주는 이자지원금리")
        r.calc(f"본인부담 최저 {pct(rates['borrower_floor_pct'])}", src(pid, "rates.borrower_floor_pct"))
        r.rate = {"pct": sub, "calc": calc}
    return r


HANDLERS = {
    "didimdol_general": lambda c: assess_didimdol("didimdol_general", c),
    "didimdol_first_time": lambda c: assess_didimdol("didimdol_first_time", c),
    "didimdol_newlywed": lambda c: assess_didimdol("didimdol_newlywed", c),
    "didimdol_single": lambda c: assess_didimdol("didimdol_single", c),
    "didimdol_newlywed_dedicated": lambda c: assess_didimdol("didimdol_newlywed_dedicated", c),
    "bogeumjari": assess_bogeumjari,
    "youth_future_bogeumjari": assess_youth_future,
    "first_home_acquisition_tax": assess_acq_tax,
    "marriage_tax_credit": assess_marriage_credit,
    "beotimok": assess_beotimok,
    "beotimok_newlywed": assess_beotimok_newlywed,
    "beotimok_youth": assess_beotimok_youth,
    "seoul_newlywed_deposit_interest": assess_seoul,
}


# ── 가정 · 강조 ──────────────────────────────────────────────────────────────
def assumptions(c: Ctx) -> list[str]:
    a = [f"대출기간 {c.years}년" + ("(기본값)" if c.years == 30 else "(입력값)")]
    if c.area is None:
        a.append("전용면적 85㎡ 이하로 가정(면적 입력 없음). 취득세 감면은 60㎡ 이하·초과 두 경우를 함께 표시")
    else:
        a.append(f"전용면적 {c.area:g}㎡(입력값)")
    a.append("기존 부채 없음(선순위채권·임대보증금 0, DTI에 다른 대출 상환액 없음)")
    if c.tx == "purchase":
        a.append("방공제(최우선변제소액임차보증금) 미차감 — 은행이 차감하면 한도가 그만큼 줄어듦(차감액 확인 필요)")
        if c.appraisal is None and c.price is not None:
            a.append("평가액 입력 없음 → 매매가를 평가액으로 봄")
        a.append("보금자리론 금리는 아낌e(인터넷 신청) 기준")
    a.append("우대금리는 신혼·생애최초 우대만 반영(청약·전자계약·자녀·저소득청년 우대 미반영)")
    a.append("지역: 서울(수도권, 25개 구 전체 규제지역) · 자녀 없음(출산 전) · 계약은 2025-06-27 이후")
    if not c.app_given:
        a.append(f"대출 신청일 입력 없음 → 기준일 {iso(c.basis)}을 신청일로 봄(결혼예정 인정 기간·나이 판정 기준)")
    if c.tx == "purchase":
        a.append("취득세 감면의 취득일은 신청일 연도로 봄(취득일 입력 없음)")
    if c.reg is not None and c.reg[1] != c.reg[2]:
        a.append(f"혼인신고일이 '{c.reg[0]}'로만 주어짐 → 기간 양 끝({iso(c.reg[1])}·{iso(c.reg[2])})으로 각각 판정해 "
                 "같으면 그 판정, 다르면 '확인 필요'(혼인신고 날짜가 있으면 판정 가능)")
    return a


def highlights(results: list[dict], c: Ctx) -> list[str]:
    h = []
    loans = [x for x in results if x["verdict"] == "가능" and x["category"] in LOAN_CATEGORIES and x["rate"]]
    if loans:
        best = min(loans, key=lambda x: (x["rate"]["pct"], PURCHASE_ORDER.index(x["product_id"]) if x["product_id"] in PURCHASE_ORDER else JEONSE_ORDER.index(x["product_id"])))
        h.append(f"가능한 대출 중 금리가 가장 낮은 것: {best['name']} {pct(best['rate']['pct'])}")
    groups: dict[str, list[dict]] = {}
    for x in results:
        if x["verdict"] == "가능" and x["limit"]:
            groups.setdefault(x["limit"]["binding"], []).append(x)
    for binding, xs in groups.items():
        names = " · ".join(f"{x['name']} {x['limit']['display']}" for x in xs)
        h.append(f"한도를 묶는 요인 '{binding}': {names}")
    for x in results:
        if x["verdict"] == "가능" and x["benefit"]:
            h.append(f"세제 혜택: {x['name']} — {x['benefit']['display']}")
    seoul = [x for x in results if x["product_id"] == "seoul_newlywed_deposit_interest" and x["verdict"] == "가능"]
    if seoul and any(x["verdict"] == "가능" and x["product_id"].startswith("beotimok") for x in results):
        h.append("서울시 이자지원과 기금 전세대출(버팀목류)은 같은 집에 택1")
    for x in results:
        if x["verdict"] == "확인 필요":
            h.append(f"확인 필요: {x['name']}")
    return h


def _key(x: dict):
    return (x["verdict"], x["limit"] and x["limit"]["amount"], x["rate"] and x["rate"]["pct"],
            x["benefit"] and x["benefit"]["amount"])


_ANCHOR_FIELDS = ("eligibility.newlywed_marriage_years_max", "eligibility.newlywed_definition_ref",
                  "eligibility.marriage_registration_deadline", "eligibility.engaged_window_months")
_FAMILY_ANCHOR = {"didimdol": "didimdol_newlywed", "beotimok": "beotimok_newlywed", "bogeumjari": "bogeumjari"}


def _anchor_sid(pid: str, fallback: dict) -> str:
    """혼인신고일 판정을 뒷받침하는 인용(그 상품 → 같은 상품군의 신혼 상품 → 첫 이유)."""
    cands = [pid]
    fam = _FAMILY_ANCHOR.get(loader.product(pid)["family"])
    if fam:
        cands.append(fam)
    for q in cands:
        for fld in _ANCHOR_FIELDS:
            try:
                return src(q, fld)
            except KeyError:
                continue
    return fallback["reasons"][0]["source_id"]


def assess_one(pid: str, c: Ctx) -> dict:
    """혼인신고일이 연도·연월로만 주어지면 기간 양 끝 날짜로 각각 판정해 보고, 갈리면 '확인 필요'."""
    r = HANDLERS[pid](c)
    if c.reg is not None and c.reg[1] != c.reg[2]:
        s, lo, hi = c.reg
        a = HANDLERS[pid](replace(c, reg=(iso(lo), lo, lo))).out()
        b = HANDLERS[pid](replace(c, reg=(iso(hi), hi, hi))).out()
        if _key(a) != _key(b):
            r.ambiguous(f"혼인신고일이 '{s}'로만 주어져 판정이 갈림: {iso(lo)}이면 {_state(a)}, {iso(hi)}이면 {_state(b)} — "
                        "혼인신고 날짜가 있으면 판정 가능", _anchor_sid(pid, a))
    return r.out()


def check_options_core(**kw) -> dict:
    c = make_ctx(**kw)
    order = PURCHASE_ORDER if c.tx == "purchase" else JEONSE_ORDER
    results = [assess_one(pid, c) for pid in order]
    return {
        "basis_date": iso(c.basis),
        "application_date": iso(c.app),
        "inputs": c.inputs,
        "assumptions": assumptions(c),
        "results": results,
        "highlights": highlights(results, c),
    }


# ── 혼인신고 전/후 비교 ───────────────────────────────────────────────────────
CHECK_KEYS = (
    "transaction", "marriage_registration_date", "wedding_date", "application_date", "income_couple",
    "income_applicant", "applicant_age", "net_assets", "homeless", "first_time_buyer", "house_type", "price",
    "appraisal", "deposit", "area_m2", "loan_years", "basis_date",
)


def _brief(x: dict) -> dict:
    return {
        "product_id": x["product_id"],
        "name": x["name"],
        "verdict": x["verdict"],
        "summary": x["summary"],
        "limit": x["limit"],
        "rate": x["rate"],
        "benefit": x["benefit"],
        "source_ids": x["source_ids"],
    }


def _state(x: dict) -> str:
    s = x["verdict"]
    if x["limit"]:
        s += f" · 한도 {x['limit']['display']}"
    if x["rate"]:
        s += f" · {'이자지원' if x['category'] == 'subsidy' else '금리'} {pct(x['rate']['pct'])}"
    if x["benefit"]:
        s += f" · {x['benefit']['display']}"
    return s


def compare_core(profile: dict) -> dict:
    unknown = sorted(set(profile) - set(CHECK_KEYS) - {"marital_status"})
    if unknown:
        raise InputError("알 수 없는 입력 이름이 있습니다", "profile", "판정 입력과 같은 항목 이름(혼인 상태는 비교에서 두 경우를 모두 계산)")
    if "transaction" not in profile:
        raise InputError("transaction 이 필요합니다", "transaction", "purchase(구입) 또는 jeonse(전세)")
    base = {k: v for k, v in profile.items() if k in CHECK_KEYS}
    before_kw = dict(base, marital_status="engaged")
    before_kw.pop("marriage_registration_date", None)  # '신고 전' 칸: 신청일 현재 미신고
    after_kw = dict(base, marital_status="married")
    before = check_options_core(**before_kw)
    after = check_options_core(**after_kw)
    diff = []
    for b, a in zip(before["results"], after["results"]):
        sb, sa = _state(b), _state(a)
        if sb != sa:
            why_b = b["summary"]
            why_a = a["summary"]
            diff.append({
                "product_id": b["product_id"],
                "name": b["name"],
                "before": sb,
                "after": sa,
                "why": f"신고 전: {why_b} / 신고 후: {why_a}",
                "source_ids": sort_sources(b["source_ids"] + a["source_ids"]),
            })
    c = make_ctx(**before_kw)
    notes = [
        "'혼인신고 전' 칸은 신청일 현재 결혼예정자(혼인신고 안 함)로, 소득은 기금 결혼예정 인정 기간 밖이면 신청인 본인 소득으로 판정",
        "'혼인신고 후' 칸은 신청일 전에 혼인신고를 마친 신혼가구(부부합산 소득)로 판정",
    ]
    if c.wedding is not None:
        fund_n = loader.product("beotimok_newlywed")["eligibility"]["engaged_window_months"]
        seoul_n = loader.product("seoul_newlywed_deposit_interest")["eligibility"]["engaged_window_months"]
        notes.append(f"결혼예정자 인정: 기금 대출은 예식 {fund_n}개월 전({iso(add_months(c.wedding, -fund_n))})부터, "
                     f"서울시 이자지원은 {seoul_n}개월 전({iso(add_months(c.wedding, -seoul_n))})부터 신청일이면 인정(경계일 포함 여부는 원문에 없음)")
    else:
        notes.insert(0, "예식일(결혼 예정일)을 알려 주면 혼인신고 전/후를 비교할 수 있음 — 예식일이 없어 결혼예정자 인정 기간"
                        "(기금 3개월·서울시 6개월)을 날짜로 판정하지 못해 '신고 전' 칸은 인정 기간 안이라고 가정함")
    ca = make_ctx(**after_kw)
    if ca.reg is not None and ca.reg[1] > ca.app:
        notes.append(f"입력한 혼인신고일({ca.reg[0]})이 신청일({iso(ca.app)}) 뒤라 '혼인신고 후' 칸도 신청일 현재 결혼예정자로 판정됨 — "
                     "신청일 전에 신고하는 경우를 보려면 혼인신고일을 신청일 이전으로 넣으세요")
    return {
        "basis_date": before["basis_date"],
        "application_date": before["application_date"],
        "before": [_brief(x) for x in before["results"]],
        "after": [_brief(x) for x in after["results"]],
        "diff": diff,
        "notes": notes,
    }
