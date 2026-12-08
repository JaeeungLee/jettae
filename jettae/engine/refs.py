"""get_source · list_changes · list_programs."""
from __future__ import annotations

import calendar as _cal
import re

from . import loader
from .contacts import ask
from .util import InputError, parse_date

_NUM_ID = re.compile(r"([a-z0-9_]+)#([0-9]{1,4})")


def _err(_sid=None) -> dict:
    # 입력 문자열은 되돌려 넣지 않는다(필드 이름과 형식 설명만)
    return {"error": "알 수 없는 source_id 입니다", "field": "source_id",
            "hint": "형식 <product_id>#<n> · <deadline_id> · <document_id> · change#<n> (판정·계획 결과의 source_ids 값)"}


def get_source_core(source_id) -> dict:
    if not isinstance(source_id, str) or not source_id.strip():
        return _err(source_id)
    sid = source_id
    m = _NUM_ID.fullmatch(sid)
    if m:
        head, n = m.group(1), int(m.group(2))
        if head == "change":
            chs = loader.changes()
            if not 1 <= n <= len(chs):
                return _err(sid)
            ch = chs[n - 1]
            return {"source_id": f"change#{n}", "url": ch.get("source_url"), "section": f"변경 기록 {ch['date']} — {ch['what']}",
                    "quote": ch.get("quote"), "checked_at": loader.deadlines_doc().get("checked_at"),
                    "supports": list(ch.get("affects", []))}
        prods = loader.products()
        if head not in prods:
            return _err(sid)
        srcs = prods[head]["sources"]
        if not 1 <= n <= len(srcs):
            return _err(sid)
        s = srcs[n - 1]
        return {"source_id": f"{prods[head]['id']}#{n}", "url": s.get("url"), "section": f"{prods[head]['name']} — {s.get('section')}",
                "quote": s.get("quote"), "checked_at": prods[head].get("checked_at"), "supports": list(s.get("supports", []))}
    dls = loader.deadlines()
    if sid in dls:
        d = dls[sid]
        s = d.get("source") or {}
        return {"source_id": d["id"], "url": s.get("url"), "section": d.get("event"), "quote": s.get("quote"),
                "checked_at": loader.deadlines_doc().get("checked_at"), "supports": list(d.get("applies_to", []))}
    for d in loader.documents():
        if d["id"] == sid:
            s = d.get("source") or {}
            return {"source_id": d["id"], "url": s.get("url"), "section": d.get("doc"), "quote": s.get("quote"),
                    "checked_at": loader.documents_doc().get("checked_at"), "supports": list(d.get("applies_to", []))}
    return _err(sid)


def _period_end(date_str: str) -> str:
    """'2026-01~2026-07' → '2026-07-31', '2026-10' → '2026-10-31', 'YYYY-MM-DD' 그대로."""
    last = date_str.split("~")[-1].strip()
    if re.fullmatch(r"\d{4}-\d{2}", last):
        y, m = int(last[:4]), int(last[5:])
        return f"{last}-{_cal.monthrange(y, m)[1]:02d}"
    return last


def _official(u):
    from urllib.parse import urlparse
    if not u:
        return None
    h = urlparse(u).netloc.lower()
    if "/download" in u.lower() or u.lower().endswith((".pdf", ".hwp", ".hwpx", ".zip")):
        return None
    return u if (h.endswith(".go.kr") or h in ("www.korea.kr", "www.nhis.or.kr")) else None


def list_changes_core(since=None, product_ids=None) -> dict:
    sd = parse_date(since, "since")
    if product_ids is not None:
        if not isinstance(product_ids, (list, tuple)) or not all(isinstance(x, str) for x in product_ids):
            raise InputError("product_ids 는 상품 ID 문자열 목록이어야 합니다", "product_ids", "상품 ID 형식: 영문 소문자와 밑줄(예: beotimok_newlywed)")
        unknown = [x for x in product_ids if x not in loader.products()]
        if unknown:
            raise InputError("알 수 없는 상품 ID가 있습니다", "product_ids", "상품 ID 형식: 영문 소문자와 밑줄(예: beotimok_newlywed)")
    rows = []
    for i, ch in enumerate(loader.changes(), 1):
        end = _period_end(ch["date"])
        if sd and end < sd.isoformat():
            continue
        if product_ids and not set(product_ids) & set(ch.get("affects", [])):
            continue
        rows.append((end, i, {
            "source_id": f"change#{i}",
            "date": ch["date"],
            "what": ch["what"],
            "affects": list(ch.get("affects", [])),
            "source_url": _official(ch.get("source_url")),  # 탐침: 공식 도메인만
            # "quote": ch.get("quote"),  # 탐침: quote 제외
        }))
    rows.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return {"changes": [r[2] for r in rows]}


def list_programs_core() -> dict:
    programs = []
    for p in loader.products().values():
        if p["category"] == "regulation":
            status = "판정 보조 데이터(상품 아님)"
        elif p.get("confidence") == "확인 필요":
            status = f"{p['eligibility'].get('status', '미출시')} — 판정하지 않음(확인 필요)"
        else:
            status = f"판정 가능(원문 확인 {p.get('checked_at')})"
        programs.append({"product_id": p["id"], "name": p["name"], "category": p["category"], "agency": p["agency"], "status": status})
    return {
        "scope": "서울 · 무주택 · 출산 전(자녀 0) 신혼부부·결혼예정자의 첫 집 구입·전세. 규칙은 2026-11-30 공식 원문 대조본(data/*.json)만 쓴다.",
        "programs": programs,
        "out_of_scope": [
            {"topic": "구·군 자체 신혼부부 지원(구 조례 사업)", "where": f"{ask('gu_housing')} 또는 {ask('dasan')}"},
            {"topic": "서울 밖 시·도 지원", "where": "해당 시·도 주거 담당 부서"},
            {"topic": "기금 대출(디딤돌·버팀목) 세부 심사 — 방공제 금액, 처리 기간, 보증한도", "where": f"{ask('hug')} · {ask('molit')}"},
            {"topic": "보금자리론·생애최초 특례구입자금보증·청년미래보금자리론 출시", "where": ask("hf")},
            {"topic": "서울시 이자지원 대출 한도·심사·추천서", "where": f"{ask('seoul_bank')} · {ask('seoul_center')} · {ask('dasan')}"},
            {"topic": "취득세 신고·감면 서류", "where": ask("gu_tax")},
            {"topic": "혼인세액공제·연말정산", "where": f"{ask('nts')} 또는 회사 연말정산 담당"},
            {"topic": "자녀 출산 후 특례(신생아 특례대출 등)·다자녀 우대", "where": f"범위 밖 — {ask('hug')}"},
            {"topic": "주택임대차 신고(전월세 신고)", "where": "주민센터(기한은 원문 미확보 — 확인 필요)"},
        ],
    }
