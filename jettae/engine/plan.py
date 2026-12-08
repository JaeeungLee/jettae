"""build_plan — 잔금일·예식일에서 거꾸로 센 할 일과 날짜.

기한 숫자(개월·일)는 deadlines.json 의 offset_value/offset_unit 에서 읽고, 월 단위는 달력 같은 날짜로 센다(30일 환산 아님).
경로 내용(paths)은 basis_date 와 무관하다 → 같은 계획은 날이 바뀌어도 같은 일정·같은 plan_id. basis_date 는 warnings 에만 쓴다.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Optional

from . import loader
from .contacts import ask
from .util import (
    InputError,
    add_months,
    add_offset,
    iso,
    kst_today,
    parse_date,
    parse_partial_date,
    sort_sources,
    weekday,
)

FUND_JEONSE = ("beotimok", "beotimok_newlywed", "beotimok_youth")
DIDIMDOL = ("didimdol_general", "didimdol_first_time", "didimdol_newlywed", "didimdol_single", "didimdol_newlywed_dedicated")
SEOUL = "seoul_newlywed_deposit_interest"
NEWLYWED_ONLY = ("didimdol_newlywed", "didimdol_newlywed_dedicated", "beotimok_newlywed", SEOUL)


def _dl(did: str) -> dict:
    return loader.deadline(did)


def _offset(did: str, base: dt.date, direction: Optional[str] = None) -> dt.date:
    d = _dl(did)
    unit = d.get("offset_unit")
    value = d.get("offset_value")
    if value is None and d.get("offset_days") is not None:
        value, unit = d["offset_days"], "day"
    return add_offset(base, int(value), unit, direction or d["direction"])


def _validate_products(product_ids) -> list[str]:
    if not isinstance(product_ids, (list, tuple)) or not product_ids or not all(isinstance(x, str) for x in product_ids):
        raise InputError("product_ids 는 상품 ID 문자열 목록이어야 합니다", "product_ids", "상품 ID 형식: 영문 소문자와 밑줄(예: beotimok_newlywed)")
    prods = loader.products()
    bad = [x for x in product_ids if x not in prods or prods[x]["category"] == "regulation"]
    if bad:
        raise InputError("알 수 없는 상품 ID가 있습니다", "product_ids",
                         "상품 ID 형식: 영문 소문자와 밑줄(예: beotimok_newlywed)")
    return sorted(set(product_ids))


class Path:
    def __init__(self, key: str, title: str):
        self.key = key
        self.title = title
        self.items: list[dict] = []

    def add(self, title: str, *, date: Optional[dt.date] = None, date_end: Optional[dt.date] = None,
            label: Optional[str] = None, detail: str = "", hard: bool = True, sources=(), anchor: str = ""):
        if label is None:
            if date and date_end:
                label = f"{iso(date)} ~ {iso(date_end)}"
            elif date_end:
                label = f"{anchor + ' ' if anchor else ''}~ {iso(date_end)}".strip()
            elif date:
                label = iso(date)
            else:
                label = anchor or "날짜 미정"
        if date and date_end:
            wd = f"{weekday(date)}~{weekday(date_end)}"
        elif date_end:
            wd = f"~{weekday(date_end)}"
        elif date:
            wd = weekday(date)
        else:
            wd = "—"
        self.items.append({
            "id": f"{self.key}{len(self.items) + 1}",
            "date": iso(date),
            "date_end": iso(date_end),
            "date_label": label,
            "weekday": wd,
            "title": title,
            "detail": detail,
            "hard": hard,
            "source_ids": sort_sources(sources),
        })

    def out(self) -> dict:
        return {"path": self.key, "title": self.title, "items": self.items}


def _doc_ids(pids: list[str], engaged: bool) -> list[str]:
    out = []
    for d in loader.documents():
        if not set(d["applies_to"]) & set(pids):
            continue
        wedding_doc = "결혼예정" in d.get("condition", "")
        if wedding_doc and not engaged:
            continue
        out.append(d["id"])
    return out


def _doc_names(ids: list[str]) -> str:
    by = {d["id"]: d for d in loader.documents()}
    return ", ".join(by[i]["doc"].split("(")[0].strip() for i in ids)


def build_plan_core(product_ids, balance_date, wedding_date=None, move_in_date=None, contract_date=None,
                    marriage_registration_date=None, basis_date=None) -> dict:
    pids = _validate_products(product_ids)
    balance = parse_date(balance_date, "balance_date", required=True)
    wedding = parse_date(wedding_date, "wedding_date")
    move_in = parse_date(move_in_date, "move_in_date") or balance
    contract = parse_date(contract_date, "contract_date")
    reg = parse_partial_date(marriage_registration_date, "marriage_registration_date")
    basis = parse_date(basis_date, "basis_date") or kst_today()
    if contract and contract > balance:
        raise InputError("계약일이 잔금일보다 늦습니다", "contract_date", "계약일 ≤ 잔금일")

    norm = {
        "product_ids": pids,
        "balance_date": iso(balance),
        "wedding_date": iso(wedding),
        "move_in_date": iso(move_in),
        "contract_date": iso(contract),
        "marriage_registration_date": reg[0] if reg else None,
    }
    digest = hashlib.sha256(json.dumps(norm, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    plan_id = "JT-" + digest[:8]

    fund_j = [p for p in pids if p in FUND_JEONSE]
    didim = [p for p in pids if p in DIDIMDOL]
    bgj = "bogeumjari" in pids
    seoul = SEOUL in pids
    acq = "first_home_acquisition_tax" in pids
    credit = "marriage_tax_credit" in pids
    purchase = bool(didim or bgj or acq)
    jeonse = bool(fund_j or seoul)
    anchor = min(balance, move_in)  # 잔금일과 전입일 중 빠른 날
    newly_needed = any(p in NEWLYWED_ONLY for p in pids) or credit
    unknowns: list[str] = []
    warnings: list[dict] = []

    # ── 경로 A: 혼인신고 먼저 ────────────────────────────────────────────────
    if reg is not None:
        a_title = f"혼인신고({reg[0]}) 후 신혼가구로 신청"
    elif newly_needed or wedding:
        a_title = "혼인신고 먼저 — 대출 접수 전에 혼인신고(권장)"
    else:
        a_title = "일정"
    A = Path("A", a_title)
    credit_dl = _dl("dl_marriage_credit_registration")
    credit_deadline = dt.date.fromisoformat(credit_dl["deadline_date"])
    newly_src = []
    for p in ("beotimok_newlywed", "didimdol_newlywed_dedicated", "didimdol_newlywed", SEOUL):
        if p in pids:
            from .assess import src  # 순환 import 회피

            newly_src.append(src(p, "eligibility.newlywed_marriage_years_max"))
            break
    if newly_needed or wedding:
        if reg is None:
            A.add("혼인신고(권장일)", date_end=credit_deadline, hard=False,
                  detail=f"이날까지 신고하면 혼인세액공제(1인 50만 원) 대상(현행법)이고, 대출 접수 때 '혼인 7년 이내' 신혼가구가 된다",
                  sources=["dl_marriage_credit_registration"] + newly_src)
            A.add("(늦어도) 대출 접수일 전 혼인신고", label="대출 접수일 전", hard=False,
                  detail=f"{credit_deadline.year + 1}년에 신고한다면 대출 접수 전에 혼인관계증명서가 나오도록 한다(그 해 신고분 혼인세액공제는 국회 개정 미확인 — 확인 필요)",
                  sources=["dl_marriage_credit_registration"])
        else:
            s, lo, hi = reg
            ok = hi <= credit_deadline
            A.add("혼인신고", date=lo if lo == hi else None, label=None if lo == hi else s, hard=False,
                  detail=("혼인세액공제 대상(현행법, " + iso(credit_deadline) + " 이전 신고)" if ok else
                          f"혼인세액공제는 {iso(credit_deadline)} 이전 신고분만(현행법) — 이 신고일은 확인 필요") + ". 대출 접수 전에 마쳐야 신혼가구로 신청",
                  sources=["dl_marriage_credit_registration"] + newly_src)
    if jeonse:
        did = "dl_beotimok_apply_earliest"
        A.add("임대차계약 + 계약금(보증금 5% 이상) 지급 — 이때부터 대출 신청 가능", date=contract, label=None if contract else "계약일",
              sources=[did] if fund_j else [], detail="")
        if seoul and not fund_j:
            A.items[-1]["source_ids"] = sort_sources(["doc_seoul_rec_lease"])
        A.add("확정일자 받기(대출 서류가 확정일자부 임대차계약서)", label="계약일 직후", hard=False,
              detail="법정 기한은 없다. 기금·서울시 대출 서류가 '확정일자부 임대차계약서'라 신청 전에 받아 둔다. 대항요건 + 확정일자가 있어야 경매·공매 때 우선변제",
              sources=["dl_fixed_date"] + (["doc_jeonse_house"] if fund_j else []))
        unknowns.append("주택임대차 신고(전월세 신고) 기한 — 원문을 받지 않아 날짜를 만들지 않음(부동산거래신고법 확인 필요)")
    if purchase and (didim or bgj):
        A.add("매매계약 체결 — 이때부터 대출 신청 가능", date=contract, label=None if contract else "계약일",
              sources=["dl_didimdol_apply_earliest"] if didim else [])
    if seoul:
        rec = _offset("dl_seoul_recommendation_earliest", balance)
        bank = _offset("dl_seoul_bank_application_earliest", balance)
        sdl = _offset("dl_seoul_application_deadline", anchor)
        A.add("서울시 대출추천서 신청 가능 시작(서울주거포털)", date=rec, label=f"{iso(rec)} ~",
              detail="잔금일 2개월 전부터. 추천서 발급은 근무일 기준 3일 내외", sources=["dl_seoul_recommendation_earliest"])
        A.add("서울시 이자지원 협약은행 대출 신청 기간(신규 마감)", date=bank, date_end=sdl,
              detail=f"은행 접수는 잔금 1개월 전부터, 입주일·전입일 중 빠른 날 + 3개월이 지나면 신규 불가. 협약은행 상황에 따라 실행까지 1개월 이상 걸릴 수 있음({ask('seoul_bank')})",
              sources=["dl_seoul_bank_application_earliest", "dl_seoul_application_deadline"])
    fund_dl = None
    if fund_j:
        fund_dl = _offset("dl_beotimok_apply_deadline", anchor)
        A.add("기금 전세대출 신청 기간(잔금 전 신청 권장)", date=contract, date_end=fund_dl, anchor="계약일",
              detail=f"잔금지급일과 전입일 중 빠른 날({iso(anchor)})부터 3개월 이내까지 신청({iso(anchor)} + 3개월 = {iso(fund_dl)}). "
                     f"잔금에 맞추려면 잔금 전에 신청한다 — 며칠 전까지 신청해야 하는지는 원문에 없어 확인 필요({ask('hug')})",
              sources=["dl_beotimok_apply_earliest", "dl_beotimok_apply_deadline"])
        A.add("전세보증 신청(HUG 전세금안심대출보증 또는 HF 전세자금보증) — 대출 신청과 함께", date=contract,
              date_end=_offset("dl_jeonse_guarantee_hf", anchor), anchor="계약일",
              detail="HUG: 전세계약 체결일 ~ 잔금지급일과 전입신고일 중 빠른 날부터 3개월 / HF: 같은 기준 3개월 이내",
              sources=["dl_jeonse_guarantee_hug", "dl_jeonse_guarantee_hf"])
        unknowns.append("잔금 며칠 전까지 기금 대출을 신청해야 잔금에 대출이 맞춰지는지 — 원문에 없음(수탁은행 확인)")
    if didim:
        ddl = _offset("dl_didimdol_apply_deadline", balance)
        A.add("디딤돌 대출 신청(소유권이전등기 전 신청이 원칙)", date=contract, date_end=ddl, anchor="계약일",
              detail=f"등기 전에 신청. 이미 등기했으면 이전등기 접수일부터 3개월 이내(잔금일 {iso(balance)} = 등기 접수일로 가정 → {iso(ddl)}). "
                     f"잔금에 대출을 맞추려면 잔금 전에 신청 — 며칠 전인지는 원문에 없어 확인 필요({ask('hug')})",
              sources=["dl_didimdol_apply_earliest", "dl_didimdol_apply_deadline"])
        unknowns.append("잔금 며칠 전까지 디딤돌을 신청해야 잔금에 대출이 맞춰지는지 — 원문에 없음(수탁은행 확인, 엔진은 날짜를 만들지 않음)")
    if bgj:
        bdl = _offset("dl_bogeumjari_apply_deadline", balance)
        A.add("보금자리론 신청(구입용도: 소유권 이전 등기일부터 3개월 이내)", date_end=bdl, label=f"~ {iso(bdl)}",
              detail=f"소유권이전과 동시에 대출 취급 가능. 등기일 = 잔금일 {iso(balance)}로 가정. 등기 전 신청 시작 시점·권장 리드타임은 원문에 없음(확인 필요, {ask('hf')})",
              sources=["dl_bogeumjari_apply_deadline"])
    # 서류
    doc_ids = _doc_ids(pids, engaged=False)
    if doc_ids:
        has_fund = bool(fund_j or didim)
        validity = ("기금 원문에 서류 유효기간 문장은 없다(확인 필요). HF·서울시는 '1개월 이내 발급분' 기준이라 신청일 1개월 안에 떼는 것이 안전"
                    if has_fund else "신청일 1개월 이내 발급분")
        A.add("서류 발급", label="신청일 직전", hard=False,
              detail=f"{_doc_names(doc_ids)}. {validity}. 서류별 발급처·유효기간은 서류 목록 참고",
              sources=doc_ids)
        if has_fund:
            unknowns.append("기금 제출서류 유효기간 — 기금 준비서류 원문에 없음(HF·서울시는 1개월 이내 발급분)")
    # 잔금 · 전입
    if jeonse:
        if move_in == balance:
            A.add("잔금 · 이사 · 전입신고(당일)", date=balance, detail="대항력 때문에 전입신고는 잔금·이사 당일에 한다",
                  sources=["dl_move_in_report", "dl_opposability"])
        else:
            A.add("잔금", date=balance, sources=[])
            A.add("이사 · 전입신고(당일)", date=move_in, detail="대항력 때문에 전입신고는 이사 당일에 한다",
                  sources=["dl_move_in_report", "dl_opposability"])
        A.add("대항력 발생(주택 인도 + 전입신고 다음 날)", date=_offset("dl_opposability", move_in), hard=False,
              detail="기한이 아니라 효력 발생일", sources=["dl_opposability"])
        A.add("전입신고 법정 기한(전입한 날부터 14일)", date_end=_offset("dl_move_in_report", move_in),
              detail="법정 상한일 뿐, 전세는 이사 당일 신고를 권장", sources=["dl_move_in_report"])
    if purchase:
        A.add("잔금 · 소유권이전등기(취득일로 가정)", date=balance,
              detail="유상취득의 취득일은 잔금일과 등기일 중 빠른 날(지방세법 시행령 — 원문 대조 범위 밖, 확인 필요)",
              sources=["dl_acq_tax_report"] if acq else [])
        if move_in != balance:
            A.add("이사 · 전입", date=move_in, sources=[])
        A.add("전입신고 법정 기한(전입한 날부터 14일)", date_end=_offset("dl_move_in_report", move_in), sources=["dl_move_in_report"])
        if didim:
            A.add("디딤돌 실거주 의무 — 대출받은 날부터 1개월 내 전입 + 2년 이상 실거주", label="대출실행일 + 1개월 이내",
                  detail="정당한 사유 없이 1개월 내 전입하지 않거나 2년 실거주하지 않으면 기한이익상실·대출금 상환",
                  sources=["dl_didimdol_move_in", "dl_didimdol_reside_2y"])
        if bgj:
            A.add("보금자리론 전입 의무(수도권·규제지역 구입용도) — 실행 후 6개월 이내 전입·입증서류 제출", label="대출실행일 + 6개월 이내",
                  detail="토지거래허가증 제출 시 면제. 위반 시 기한이익상실 + 3년간 보금자리론 신규 제한", sources=["dl_bogeumjari_move_in"])
        if acq:
            A.add("취득세 신고·납부 + 생애최초 감면 신청", date_end=_offset("dl_acq_tax_report", balance), anchor="취득일",
                  detail=f"취득한 날부터 60일 이내(취득일 = 잔금일 {iso(balance)}로 가정). 감면 신청서는 신고 때 함께(놓치면 경정청구)",
                  sources=["dl_acq_tax_report", "dl_acq_tax_exemption_apply", "doc_acq_tax_exemption"])
            A.add("생애최초 감면 추징 기간 끝(이날까지 매각·증여·임대 금지)", date_end=_offset("dl_acq_tax_clawback_3y", balance), anchor="취득일",
                  detail="취득일부터 3년 이내 매각·증여(배우자 지분 제외)하거나 임대 등 다른 용도로 쓰면 감면액 추징", sources=["dl_acq_tax_clawback_3y"])
            unknowns.append("취득일 정의(잔금일·등기일 중 빠른 날)와 지방세특례제한법 제178조(1년 내 직접 사용) 적용 여부 — 확인 필요")
    if seoul:
        A.add("서울시 보증료 지원 신청(HF 임차보증금 반환보증, 최대 30만 원)", label="대출실행일 + 90일 이내", hard=False,
              detail="90일째가 휴일이면 다음 근무일까지", sources=["dl_seoul_guarantee_fee_support", "doc_seoul_fee_support"])
    credit_from = dt.date.fromisoformat(loader.product("marriage_tax_credit")["eligibility"]["marriage_registration_from"])
    if credit and reg is not None and reg[2] < credit_from:
        pass  # 2024-01-01 이전 혼인신고분은 공제 대상이 아님(check_options 가 불가로 판정) → 서류 일정 없음
    elif credit and reg is not None and reg[2].year < basis.year:
        # 이미 지난 과세기간(예: 2025년 신고 → 2026-02 연말정산·05 확정신고 지남) — 지난 날짜를 마감으로 내지 않는다
        y = reg[2].year
        A.add(f"혼인세액공제({y}년 귀속) 받았는지 확인", label="확인", hard=False,
              detail=f"공제는 혼인신고한 해({y}년)의 연말정산·종합소득세 신고에서 받는다. 못 받았으면 경정청구로 받을 수 있는지 {ask('nts')}에 확인",
              sources=["dl_marriage_credit_documents", "doc_marriage_credit"])
    elif credit:
        yr = (reg[2].year if reg else credit_deadline.year) + 1
        A.add(f"혼인세액공제 신고서 + 혼인관계증명서 회사 제출(연말정산)", label=f"{yr}년 2월 급여일까지", hard=False,
              detail="근로소득자 기준. 놓치면 5월 종합소득 확정신고 때 세무서에 신고", sources=["dl_marriage_credit_documents", "doc_marriage_credit"])
    if wedding:
        A.add("예식", date=wedding, hard=False, detail="경로 A에서는 대출과 무관", sources=[])
    if "youth_future_bogeumjari" in pids:
        warnings.append({"level": "주의", "text": f"청년미래보금자리론은 출시 전(2027-01 잠정)이라 일정을 만들지 않음 — {ask('hf')}",
                         "source_ids": ["youth_future_bogeumjari#1"]})

    paths = [A]

    # ── 경로 B: 혼인신고 없이 결혼예정자로 ─────────────────────────────────────
    # 경로 구성은 입력 날짜(예식일·혼인신고일·신청 마감·계약일)로만 정한다 — basis_date 는 쓰지 않는다.
    # 결혼예정자 접수 창 = [예식 − N개월, min(신청 마감, 예식일, 혼인신고 전날)] (∩ 계약일 이후)
    def engaged_window(start: dt.date, deadline: dt.date, what: str, sids: list[str]):
        end0 = min(deadline, wedding)
        if start > end0:
            if reg is None:
                warnings.append({
                    "level": "주의",
                    "text": f"결혼예정자로는 신청할 수 없는 일정 — 혼인신고 먼저(경로 A): {what}의 결혼예정 인정 시작 {iso(start)}이 "
                            f"끝 {iso(end0)}(신청 마감 {iso(deadline)}·예식일 {iso(wedding)} 중 빠른 날)보다 늦다",
                    "source_ids": sort_sources(sids),
                })
            return None
        end = end0
        if reg is not None:  # 혼인신고를 하면 그날부터는 결혼예정자가 아니라 신혼가구(경로 A)
            end = min(end, reg[1] - dt.timedelta(days=1))
            if start > end:
                return None
        s0 = max(start, contract) if contract else start
        if s0 > end:
            warnings.append({
                "level": "주의",
                "text": f"결혼예정자로는 신청할 수 없는 일정 — 혼인신고 먼저(경로 A): {what}의 결혼예정 접수 창({iso(start)} ~ {iso(end)})이 계약일 {iso(contract)} 전에 끝난다",
                "source_ids": sort_sources(sids),
            })
            return None
        why = f"끝 = 신청 마감 {iso(deadline)}과 예식일 {iso(wedding)} 중 빠른 날 {iso(end0)}"
        if end < end0:
            why += f", 혼인신고({reg[0]}) 전날 {iso(end)}까지"
        return s0, end, why

    B = Path("B", "혼인신고 없이 결혼예정자로 신청(원문상 가능, 은행 확인 필요)" if reg is None
             else f"혼인신고({reg[0]}) 전에 결혼예정자로 신청(원문상 가능, 은행 확인 필요)")
    if wedding:
        engaged_fund = [p for p in pids if p in _dl("dl_engaged_beotimok")["applies_to"]]
        if engaged_fund and fund_dl:
            start = _offset("dl_engaged_beotimok", wedding)
            w = engaged_window(start, fund_dl, "기금 전세대출", ["dl_engaged_beotimok", "dl_beotimok_apply_deadline"])
            if w:
                s0, end, why = w
                if balance < start:
                    B.add("잔금 · 전입 — 대출 없이 자기 자금으로 치른다", date=balance,
                          detail=f"이 시점엔 결혼예정자로 인정되지 않는다(예식 {iso(wedding)}까지 3개월 초과, 인정은 {iso(start)}부터)",
                          sources=["dl_engaged_beotimok"])
                B.add("결혼예정자로 기금 전세대출·보증 접수할 수 있는 창", date=s0, date_end=end,
                      detail=f"시작 = 예식 {iso(wedding)} − 3개월 = {iso(start)}, {why}(신청 마감 = 잔금·전입 중 빠른 날 + 3개월). "
                             "잔금을 먼저 치렀으면 대출금은 '임대인에게 이미 임차보증금을 지급한 사실이 확인될 경우' 임차인 계좌로 입금 가능",
                      sources=["dl_engaged_beotimok", "dl_beotimok_apply_deadline"])
                B.add("예식장계약서 또는 청첩장 제출", label="위 창과 같음", detail="결혼예정자 증빙", sources=["doc_fund_wedding_proof"])
                d3 = _offset("dl_engaged_spouse_doc_fund", end)
                d6 = add_months(end, _dl("dl_engaged_spouse_doc_fund")["offset_value_extended"])
                B.add("혼인신고 후 배우자가 등재된 주민등록등본 제출", label="대출실행일 + 3개월(사유서 시 + 6개월)",
                      detail=f"미제출 시 기한이익상실·대출금 상환. 예: {iso(end)} 실행이면 {iso(d3)}({weekday(d3)}), 사유서를 내면 {iso(d6)}({weekday(d6)})까지",
                      sources=["dl_engaged_spouse_doc_fund"])
        if seoul:
            s_start = _offset("dl_engaged_seoul", wedding)
            bank = _offset("dl_seoul_bank_application_earliest", balance)
            sdl = _offset("dl_seoul_application_deadline", anchor)
            w = engaged_window(max(s_start, bank), sdl, "서울시 이자지원",
                               ["dl_engaged_seoul", "dl_seoul_bank_application_earliest", "dl_seoul_application_deadline"])
            if w:
                s0, end, why = w
                note = ""
                if s0.weekday() >= 5:
                    nxt = s0 + dt.timedelta(days=7 - s0.weekday())
                    note = f" {iso(s0)}은 {weekday(s0)}요일이라 실제 은행 접수는 {iso(nxt)}({weekday(nxt)})부터."
                B.add("예비신혼부부로 서울시 이자지원 대출 신청(대출신청일 기준 예식 6개월 이내)", date=s0, date_end=end,
                      detail=f"예비신혼부부 인정 시작 = 예식 {iso(wedding)} − 6개월 = {iso(s_start)}, 은행 접수 시작 = 잔금 − 1개월 = {iso(bank)}, "
                             f"{why}(신규 마감 = 입주·전입 중 빠른 날 + 3개월).{note} 대출신청일 = 은행이 접수하고 보증서 발급신청한 날",
                      sources=["dl_engaged_seoul", "dl_seoul_bank_application_earliest", "dl_seoul_application_deadline"])
                B.add("예비신혼부부 혼인관계증명서 제출(혼인신고 접수증 불인정)", label="대출실행일 + 6개월 이내",
                      detail="미제출 시 이자지원 중단·대출금 즉시 상환", sources=["dl_seoul_marriage_cert"])
        engaged_buy = [p for p in pids if p in ("didimdol_newlywed", "didimdol_newlywed_dedicated")]
        if engaged_buy:
            start = _offset("dl_engaged_didimdol", wedding)
            ddl = _offset("dl_didimdol_apply_deadline", balance)
            w = engaged_window(start, ddl, "디딤돌 신혼 상품", ["dl_engaged_didimdol", "dl_didimdol_apply_deadline"])
            if w:
                s0, end, why = w
                B.add("결혼예정자로 디딤돌(신혼가구)·신혼부부전용 구입자금 접수할 수 있는 창", date=s0, date_end=end,
                      detail=f"시작 = 예식 {iso(wedding)} − 3개월 = {iso(start)}, {why}(신청 기한 = 등기 후 3개월, 잔금일 = 등기일 가정)",
                      sources=["dl_engaged_didimdol", "dl_didimdol_apply_deadline"])
                if "didimdol_newlywed_dedicated" in engaged_buy:
                    B.add("(신혼부부전용 구입자금) 혼인신고 후 배우자 등재 주민등록등본 제출", label="대출실행일 + 3개월(사유서 시 + 6개월)",
                          sources=["dl_engaged_spouse_doc_fund"])
                if "didimdol_newlywed" in engaged_buy:
                    unknowns.append("디딤돌(신혼가구)을 결혼예정자로 받은 뒤 사후 서류 기한 — 디딤돌 일반 페이지에 문장 없음(확인 필요)")
        if bgj:
            start = _offset("dl_engaged_bogeumjari", wedding)
            bdl = _offset("dl_bogeumjari_apply_deadline", balance)
            w = engaged_window(start, bdl, "보금자리론", ["dl_engaged_bogeumjari", "dl_bogeumjari_apply_deadline"])
            if w:
                s0, end, why = w
                B.add("결혼예정자로 보금자리론 신청(신혼 소득기준·신혼 우대)", date=s0, date_end=end,
                      detail=f"시작 = 예식 {iso(wedding)} − 3개월 = {iso(start)}, {why}(신청 기한 = 등기 후 3개월)",
                      sources=["dl_engaged_bogeumjari", "dl_bogeumjari_apply_deadline"])
                B.add("배우자 등재 등본·가족관계증명서·혼인관계증명서 중 하나 제출", label="대출실행일 + 3개월(사유서 시 + 6개월)",
                      sources=["dl_engaged_spouse_doc_hf"])
    if B.items:
        paths.append(B)
        unknowns.append("예식일 당일에 결혼예정자로 접수할 수 있는지(예식일 포함 여부) — 원문에 없음(엔진은 예식일까지 포함으로 셈)")

    # ── 경고(기준일 기준) ─────────────────────────────────────────────────────
    for P in paths:
        for it in P.items:
            end = it["date_end"]
            if end and it["hard"] and dt.date.fromisoformat(end) < basis:
                warnings.append({"level": "경고", "text": f"기한 지남 — 경로 {P.key} {it['id']} {it['title']}: 마감 {end}, 기준일 {iso(basis)}",
                                 "source_ids": it["source_ids"]})
    if (newly_needed or wedding) and reg is None and basis > credit_deadline:
        warnings.append({"level": "주의", "text": f"혼인세액공제 현행 기한({iso(credit_deadline)} 이전 혼인신고) 지남 — {credit_deadline.year + 1}년 신고분은 국회 개정 미확인(확인 필요, {ask('nts')})",
                         "source_ids": ["dl_marriage_credit_registration"]})
    loan_apply = bool(fund_j or didim or bgj or seoul)
    if loan_apply:
        lead_did = "dl_seoul_bank_application_earliest"
        lead_edge = _offset(lead_did, balance)  # 잔금 − 1개월
        days = (balance - basis).days
        if 0 <= days and basis >= lead_edge:
            alt = ""
            if fund_j and fund_dl:
                alt = (f" 대안: 잔금을 자기 자금으로 먼저 치르면 마감 {iso(fund_dl)}까지 신청해 대출금을 임차인 계좌로 받을 수 있다"
                       "('임대인에게 이미 임차보증금을 지급한 사실이 확인될 경우', 은행 확인).")
            warnings.append({
                "level": "경고",
                "text": f"잔금({iso(balance)})까지 {days}일 — 대출 신청 기한 임박. 잔금 며칠 전까지 신청해야 잔금에 대출이 맞춰지는지는 원문에 없음(확인 필요, "
                        f"{ask('hug') if (fund_j or didim) else ask('seoul_bank')}). 서울시 공고는 '협약은행 상황에 따라 대출실행까지 1개월 이상 소요될 수 있음'이라 적었다.{alt}",
                "source_ids": sort_sources([lead_did] + (["dl_beotimok_apply_deadline"] if fund_j else [])
                                           + (["dl_didimdol_apply_deadline"] if didim else [])),
            })
        elif days < 0 and fund_j and fund_dl and basis <= fund_dl:
            warnings.append({"level": "주의", "text": f"잔금일({iso(balance)})이 기준일보다 앞섬 — 기금 전세대출은 마감 {iso(fund_dl)}까지 신청 가능(잔금을 먼저 치렀다면 임차인 계좌 입금)",
                             "source_ids": ["dl_beotimok_apply_deadline"]})
    if seoul and fund_j:
        warnings.append({"level": "주의", "text": "서울시 이자지원과 기금 전세대출(버팀목류)은 같은 집에 함께 받을 수 없음(택1)",
                         "source_ids": [f"{SEOUL}#1"]})
    order = {"경고": 0, "주의": 1}
    warnings = [w for _, w in sorted(enumerate(warnings), key=lambda t: (order[t[1]["level"]], t[0]))]

    unknowns.append("월 단위 기한의 경계일(정확히 N개월 되는 날)을 포함하는지 — 원문에 없음(엔진은 달력 같은 날짜까지 포함으로 셈)")
    seen = set()
    unknowns = [u for u in unknowns if not (u in seen or seen.add(u))]

    return {
        "plan_id": plan_id,
        "basis_date": iso(basis),
        "inputs": norm,
        "paths": [P.out() for P in paths],
        "warnings": warnings,
        "unknowns": unknowns,
    }
