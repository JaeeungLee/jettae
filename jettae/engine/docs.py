"""document_checklist — 상품별 제출 서류·발급처·유효기간·권장 발급일(documents.json)."""
from __future__ import annotations

from . import loader
from .plan import _validate_products
from .util import InputError, add_months, iso, parse_date, public_url


def _validity(d: dict) -> str:
    if d.get("valid_days"):
        return f"발급일부터 {d['valid_days']}일"
    if d.get("valid_months"):
        return f"신청일 기준 {d['valid_months']}개월 이내 발급분"
    return "원문에 유효기간 없음(확인 필요)"


def document_checklist_core(product_ids, marital_status=None, application_date=None) -> dict:
    pids = _validate_products(product_ids)
    if marital_status is not None and marital_status not in ("married", "engaged", "single"):
        raise InputError("marital_status 가 잘못됐습니다", "marital_status", "married · engaged · single 또는 비움")
    app = parse_date(application_date, "application_date")
    out = []
    fund_no_validity = False
    for d in loader.documents():
        applies = [p for p in pids if p in d["applies_to"]]
        if not applies:
            continue
        cond = d.get("condition", "")
        if "결혼예정" in cond and marital_status in ("married", "single"):
            continue  # 결혼예정자 증빙은 결혼예정자로 신청할 때만
        if d.get("valid_months") and app:
            start = add_months(app, -d["valid_months"])
            rec = f"{iso(start)} ~ {iso(app)} 사이 발급(신청일 {iso(app)} 기준 {d['valid_months']}개월 이내, 경계일·초일 산입은 기관 기준 확인)"
        elif d.get("valid_months"):
            rec = f"신청일 전 {d['valid_months']}개월 이내"
        elif d["issuer"] in ("본인", "본인 지참", "예식장·본인", "본인·HF 서식"):
            rec = "신청 전에 준비(발급 서류 아님)"
        else:
            fund_no_validity = True
            rec = (f"신청일({iso(app)}) 직전 — 원문에 유효기간이 없어 1개월 이내 발급을 권장(HF·서울시 기준)" if app
                   else "신청일 직전 — 원문에 유효기간이 없어 1개월 이내 발급을 권장(HF·서울시 기준)")
        out.append({
            "id": d["id"],
            "doc": d["doc"],
            "condition": cond,
            "issuer": d["issuer"],
            "url": public_url(d.get("url")),
            "validity": _validity(d),
            "recommended_issue": rec,
            "applies_to": applies,
            "source_id": d["id"],
        })
    notes = []
    if fund_no_validity:
        notes.append("기금(디딤돌·버팀목류) 준비서류 원문에는 유효기간 문장이 없다(확인 필요). HF·서울시는 '1개월 이내 발급분'이라 신청일 1개월 안에 떼는 것이 안전")
    if "bogeumjari" in pids:
        notes.append("보금자리론: 행정정보공동이용 사전동의 시 주민등록등본 등 일부 제출 생략. 유효기간은 발급일부터 신청일까지 초일불산입")
    if "seoul_newlywed_deposit_interest" in pids:
        notes.append("서울시 이자지원: 모든 서류는 1개월 이내 발급분(열람용 불가), 주민번호 전체 표시. 은행 신청 때 본인·배우자가 함께 방문")
    if marital_status is None:
        notes.append("혼인 상태를 주지 않아 결혼예정자 증빙(예식장계약서·청첩장)도 함께 적었다 — 혼인신고를 마쳤으면 빼도 된다")
    if "first_home_acquisition_tax" in pids:
        notes.append("취득세 감면: '감면받을 사유를 증명하는 서류'의 구체 목록은 원문에 없음(확인 필요, 주택 소재지 구청 세무과)")
    return {
        "product_ids": pids,
        "application_date": iso(app),
        "documents": out,
        "notes": notes,
    }
