"""제때 판정 엔진 — 공개 API (MCP 서버가 부르는 유일한 입구).

규칙: 순수 함수. data/*.json 만 읽는다(외부 호출 0). 같은 입력 → 같은 dict(키 순서·목록 순서까지).
금액 단위 = 만원(int). 날짜 = 'YYYY-MM-DD' 문자열. 판정 = '가능' | '불가' | '확인 필요'.
잘못된 입력은 예외 대신 {"error": "...", "hint": "..."} 를 돌려준다(에이전트가 고쳐 다시 부르게).

source_id 형식
  - 상품 원문: "<product_id>#<n>"  (rules.json 의 sources[n-1], 1부터)
  - 기한 원문: "<deadline_id>"     (deadlines.json)
  - 서류 원문: "<document_id>"     (documents.json)
  - 변경 기록: "change#<n>"        (changes.json, 1부터)
"""
from __future__ import annotations

from typing import Callable, Optional

from . import assess, docs, ics, plan, refs
from .util import InputError

Transaction = str      # "purchase" | "jeonse"
MaritalStatus = str    # "married" | "engaged" | "single"
HouseType = str        # "apartment" | "villa" | "multi_household" | "detached" | "officetel"


def _call(fn: Callable[[], dict]) -> dict:
    """잘못된 입력은 예외 대신 {"error", "field", "hint"}. 입력값은 되돌려 넣지 않는다(필드 이름·형식 설명만)."""
    try:
        return fn()
    except InputError as e:
        return {"error": e.error, "field": e.field, "hint": e.hint}


def check_options(
    transaction: Transaction,
    marital_status: MaritalStatus,
    marriage_registration_date: Optional[str] = None,  # "YYYY" | "YYYY-MM" | "YYYY-MM-DD"
    wedding_date: Optional[str] = None,
    application_date: Optional[str] = None,            # 대출 신청(접수) 예정일. 없으면 basis_date
    income_couple: Optional[int] = None,               # 부부합산 연소득(미혼이면 본인)
    income_applicant: Optional[int] = None,            # 신청인(매수인·임차인) 1인 연소득
    applicant_age: Optional[int] = None,               # 신청일 기준 만 나이
    net_assets: Optional[int] = None,
    homeless: bool = True,
    first_time_buyer: bool = False,
    house_type: Optional[HouseType] = None,
    price: Optional[int] = None,                       # 매매가(구입)
    appraisal: Optional[int] = None,                   # 담보 평가액(구입). 없으면 price
    deposit: Optional[int] = None,                     # 전세보증금(전세)
    area_m2: Optional[float] = None,                   # 전용면적. 없으면 85㎡ 이하로 가정
    loan_years: int = 30,
    basis_date: Optional[str] = None,                  # 기준일. 없으면 KST 오늘
) -> dict:
    """상품별 판정·한도·금리(+세제 혜택액).

    반환:
    {
      "basis_date": str, "application_date": str,
      "inputs": {정규화된 입력},
      "assumptions": [str, ...],          # 입력에 없어 고정한 값(30년·85㎡ 이하·기존 부채 없음·방공제 미차감·우대는 신혼/생애최초만 …)
      "results": [                         # transaction 에 맞는 상품만, 고정 순서
        {"product_id", "name", "category",
         "verdict": "가능"|"불가"|"확인 필요",
         "summary": str,                   # 한 줄
         "reasons": [{"text": str, "source_id": str}],
         "limit": {"amount": int, "display": str, "binding": str, "calc": str} | None,
         "rate": {"pct": float, "calc": str} | None,
         "benefit": {"amount": int, "display": str, "calc": str} | None,   # 세제(취득세 감면액·세액공제)
         "conditions": [str],              # 입력이 없어 '충족 전제'로 둔 요건
         "confidence": "상"|"중"|"하",
         "source_ids": [str]}              # 정렬
      ],
      "highlights": [str]                  # 예: 가능한 상품 중 최저 금리, 한도를 묶는 요인
    }
    """
    return _call(lambda: assess.check_options_core(
        transaction=transaction, marital_status=marital_status,
        marriage_registration_date=marriage_registration_date, wedding_date=wedding_date,
        application_date=application_date, income_couple=income_couple, income_applicant=income_applicant,
        applicant_age=applicant_age, net_assets=net_assets, homeless=homeless, first_time_buyer=first_time_buyer,
        house_type=house_type, price=price, appraisal=appraisal, deposit=deposit, area_m2=area_m2,
        loan_years=loan_years, basis_date=basis_date))


def compare_marriage_timing(**profile) -> dict:
    """같은 조건으로 '혼인신고 전(결혼예정·각자)' vs '혼인신고 후(신혼가구)' 두 칸 비교.

    profile 인자는 check_options 와 같다(marital_status 는 무시하고 두 경우를 만든다).
    반환: {"basis_date", "application_date", "before": <check_options 결과의 results 요약>,
           "after": <같은 꼴>, "diff": [{"product_id", "name", "before", "after", "why", "source_ids"}],
           "notes": [str]}
    """
    return _call(lambda: assess.compare_core(profile))


def build_plan(
    product_ids: list[str],
    balance_date: str,                       # 잔금일
    wedding_date: Optional[str] = None,      # 예식일
    move_in_date: Optional[str] = None,      # 전입일. 없으면 잔금일
    contract_date: Optional[str] = None,     # 계약일
    marriage_registration_date: Optional[str] = None,
    basis_date: Optional[str] = None,
) -> dict:
    """잔금일·예식일에서 거꾸로 센 할 일과 날짜.

    반환: {"plan_id": "JT-xxxxxxxx" (basis_date 를 뺀 입력의 해시 → 날이 바뀌어도 같은 계획은 같은 번호),
           "basis_date", "inputs",
           "paths": [{"path": "A"|"B"|..., "title": str,
                      "items": [{"id": str, "date": "YYYY-MM-DD"|None, "date_end": "YYYY-MM-DD"|None,
                                 "date_label": str, "weekday": str, "title": str, "detail": str,
                                 "hard": bool, "source_ids": [str]}]}],
           "warnings": [{"level": "경고"|"주의", "text": str, "source_ids": [str]}],   # 기한 지남·임박(basis_date 기준)
           "unknowns": [str]}                                                       # 원문에 없어 '확인 필요'
    """
    return _call(lambda: plan.build_plan_core(
        product_ids=product_ids, balance_date=balance_date, wedding_date=wedding_date, move_in_date=move_in_date,
        contract_date=contract_date, marriage_registration_date=marriage_registration_date, basis_date=basis_date))


def make_calendar(
    product_ids: list[str],
    balance_date: str,
    wedding_date: Optional[str] = None,
    move_in_date: Optional[str] = None,
    contract_date: Optional[str] = None,
    marriage_registration_date: Optional[str] = None,
    basis_date: Optional[str] = None,
    path: str = "A",
    remind_days_before: int = 1,
) -> dict:
    """build_plan 의 한 경로를 캘린더 일정으로.

    반환: {"plan_id", "path",
           "events": [{"uid": "<plan_id>-<item_id>@jettae", "title": str, "date": "YYYY-MM-DD",
                       "description": str, "google_calendar_url": str}],
           "ics_filename": "jettae-<plan_id>.ics",
           "ics": str}   # RFC 5545, CRLF, 75옥텟 접기, DTSTAMP 고정(결정적), VALARM -P{remind_days_before}D
    """
    return _call(lambda: ics.make_calendar_core(
        product_ids=product_ids, balance_date=balance_date, wedding_date=wedding_date, move_in_date=move_in_date,
        contract_date=contract_date, marriage_registration_date=marriage_registration_date, basis_date=basis_date,
        path=path, remind_days_before=remind_days_before))


def document_checklist(
    product_ids: list[str],
    marital_status: Optional[MaritalStatus] = None,
    application_date: Optional[str] = None,
) -> dict:
    """상품별 제출 서류·발급처·유효기간·권장 발급일.

    반환: {"product_ids", "application_date",
           "documents": [{"id", "doc", "condition", "issuer", "url", "validity", "recommended_issue",
                          "applies_to": [str], "source_id"}],
           "notes": [str]}
    """
    return _call(lambda: docs.document_checklist_core(
        product_ids=product_ids, marital_status=marital_status, application_date=application_date))


def get_source(source_id: str) -> dict:
    """원문 근거 1건: {"source_id", "url", "section", "quote", "checked_at", "supports"} 또는 {"error"}."""
    return _call(lambda: refs.get_source_core(source_id))


def list_changes(since: Optional[str] = None, product_ids: Optional[list[str]] = None) -> dict:
    """규칙 변경 기록(최신순): {"changes": [{"source_id", "date", "what", "affects", "source_url", "quote"}]}."""
    return _call(lambda: refs.list_changes_core(since=since, product_ids=product_ids))


def list_programs() -> dict:
    """다루는 상품·범위와 범위 밖 질문의 문의처.

    반환: {"scope": str, "programs": [{"product_id", "name", "category", "agency", "status"}],
           "out_of_scope": [{"topic", "where"}]}
    """
    return _call(refs.list_programs_core)
