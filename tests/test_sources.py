"""check_options · compare · build_plan · document_checklist 가 낸 모든 source_id 를 get_source 가 풀어낸다."""
from jettae.engine import (
    build_plan,
    check_options,
    compare_marriage_timing,
    document_checklist,
    get_source,
    list_changes,
    list_programs,
)

BASIS = "2026-11-30"
PURCHASE = [
    dict(marital_status="married", marriage_registration_date="2026", income_couple=6500, first_time_buyer=True,
         house_type="villa", price=25000, appraisal=23000),
    dict(marital_status="married", marriage_registration_date="2026", income_couple=9000, income_applicant=5500,
         first_time_buyer=True, house_type="apartment", price=55000, appraisal=52000, area_m2=84),
    dict(marital_status="married", income_couple=6500, first_time_buyer=True, house_type="officetel", price=25000),
    dict(marital_status="single", income_couple=5000, applicant_age=29, first_time_buyer=True, house_type="villa", price=25000),
    dict(marital_status="single", income_couple=5000, applicant_age=30, first_time_buyer=True, house_type="villa",
         price=30000, appraisal=30000, area_m2=59),
    dict(marital_status="engaged", wedding_date="2027-02-20", application_date="2027-01-05", income_couple=8000,
         income_applicant=4500, first_time_buyer=False, house_type="detached", price=40000),
    dict(marital_status="married"),
]
JEONSE = [
    dict(marital_status="married", marriage_registration_date="2026", income_couple=9000, income_applicant=5500,
         house_type="villa", deposit=20000),
    dict(marital_status="engaged", wedding_date="2027-08-21", application_date="2027-03-02", income_couple=7000,
         income_applicant=4000, applicant_age=24, house_type="officetel", deposit=25000, area_m2=59),
    dict(marital_status="single", income_couple=4500, applicant_age=40, deposit=9000),
    dict(marital_status="engaged"),
]
ALL_PRODUCTS = [p["product_id"] for p in list_programs()["programs"] if p["category"] != "regulation"]


def _collect(obj, acc):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "source_id" and isinstance(v, str):
                acc.add(v)
            elif k == "source_ids" and isinstance(v, list):
                acc.update(v)
            else:
                _collect(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            _collect(v, acc)


def _assert_resolves(ids):
    assert ids
    for sid in sorted(ids):
        s = get_source(sid)
        assert "error" not in s, sid
        assert s["source_id"] == sid
        assert set(s) == {"source_id", "url", "url_note", "section", "quote", "checked_at", "supports"}


def test_check_options_and_compare_sources_resolve():
    ids = set()
    for kw in PURCHASE:
        out = check_options(transaction="purchase", basis_date=BASIS, **kw)
        assert "error" not in out
        for x in out["results"]:
            assert x["source_ids"] == sorted(x["source_ids"], key=lambda s: (s.split("#")[0], int(s.split("#")[1]) if "#" in s else 0))
            assert all(r["source_id"] for r in x["reasons"]), x["product_id"]
        _collect(out, ids)
    for kw in JEONSE:
        out = check_options(transaction="jeonse", basis_date=BASIS, **kw)
        assert "error" not in out
        _collect(out, ids)
    cmp = compare_marriage_timing(transaction="jeonse", wedding_date="2027-08-21", application_date="2027-03-02",
                                  income_couple=7000, income_applicant=4000, deposit=25000, basis_date=BASIS)
    _collect(cmp, ids)
    _assert_resolves(ids)


def test_plan_and_documents_sources_resolve():
    ids = set()
    for pids, extra in [
        (["beotimok_newlywed"], {}),
        (["seoul_newlywed_deposit_interest", "beotimok", "beotimok_youth", "marriage_tax_credit"], {"move_in_date": "2027-03-20"}),
        (["didimdol_newlywed", "didimdol_newlywed_dedicated", "bogeumjari", "first_home_acquisition_tax"], {"contract_date": "2027-01-10"}),
        (ALL_PRODUCTS, {"marriage_registration_date": "2026-12"}),
    ]:
        plan = build_plan(product_ids=pids, balance_date="2027-03-15", wedding_date="2027-08-21", basis_date=BASIS, **extra)
        assert "error" not in plan, plan
        _collect(plan, ids)
    for ms in (None, "married", "engaged", "single"):
        out = document_checklist(product_ids=ALL_PRODUCTS, marital_status=ms, application_date="2027-02-20")
        assert "error" not in out
        _collect(out, ids)
    _collect(list_changes(), ids)
    _assert_resolves(ids)


def test_get_source_errors():
    for bad in ("", "nope", "didimdol_general#0", "didimdol_general#999", "change#99", "x#1"):
        assert "error" in get_source(bad)
    s = get_source("didimdol_newlywed#1")
    assert s["url"].startswith("https://nhuf.molit.go.kr") and "8.5천만원" in s["quote"]


def test_list_changes_order_and_filters():
    ch = list_changes()["changes"]
    assert ch[0]["source_id"] == "change#13" and ch[-1]["source_id"] == "change#1"
    since = list_changes(since="2026-10-01")["changes"]
    assert {c["source_id"] for c in since} == {"change#10", "change#11", "change#12", "change#13"}
    bg = list_changes(product_ids=["bogeumjari"])["changes"]
    assert all("bogeumjari" in c["affects"] for c in bg)
    assert "error" in list_changes(since="2026/10/01")


def test_document_checklist_marital_filter():
    eng = document_checklist(product_ids=["beotimok_newlywed"], marital_status="engaged", application_date="2027-05-21")
    mar = document_checklist(product_ids=["beotimok_newlywed"], marital_status="married")
    assert any(d["id"] == "doc_fund_wedding_proof" for d in eng["documents"])
    assert not any(d["id"] == "doc_fund_wedding_proof" for d in mar["documents"])
    seoul = document_checklist(product_ids=["seoul_newlywed_deposit_interest"], application_date="2027-03-02")
    rec = next(d for d in seoul["documents"] if d["id"] == "doc_seoul_rec_resident_reg")
    assert rec["recommended_issue"].startswith("2027-02-02 ~ 2027-03-02")


def test_output_urls_are_official_pages_only():
    """빌더 자동 검수는 출력 속 파일 다운로드 링크를 공격 경로로 판정한다(2026-12-08 탐침).
    모든 도구 출력의 URL 은 공식 기관 일반 페이지(*.go.kr · korea.kr · nhis.or.kr)이고 다운로드·첨부 링크가 아니어야 한다."""
    import json as _json
    import re as _re
    from jettae import engine as e
    from jettae.engine import loader as _ld

    outs = [
        e.list_changes(), e.list_programs(),
        e.document_checklist(product_ids=list(_ld.products()), marital_status="engaged", application_date="2027-03-02"),
    ]
    for pid in ["beotimok_newlywed", "seoul_newlywed_deposit_interest", "didimdol_newlywed", "bogeumjari", "beotimok", "beotimok_youth"]:
        for path in ("A", "B"):
            c = e.make_calendar(product_ids=[pid], balance_date="2027-03-15", wedding_date="2027-08-21", basis_date="2026-12-08", path=path)
            if "error" not in c:
                outs.append(c)
    ids = set()
    for p in _ld.products().values():
        ids |= {f"{p['id']}#{i}" for i in range(1, len(p["sources"]) + 1)}
    ids |= set(_ld.deadlines()) | {d["id"] for d in _ld.documents()} | {f"change#{i}" for i in range(1, len(_ld.changes()) + 1)}
    outs += [e.get_source(source_id=s) for s in sorted(ids)]
    text = _json.dumps(outs, ensure_ascii=False).replace("\\r\\n ", "")  # ics 줄 접기 풀기(JSON 안의 이스케이프된 CRLF+공백)
    urls = set(_re.findall(r"https?://[^\s\"\,)]+", text)) | set(_re.findall(r"https?%3A%2F%2F[^&\s\"]+", text))
    assert urls
    bad = [u for u in urls if "%3A%2F%2F" not in u and not (_re.match(r"https://([^/]*(\.go\.kr|www\.korea\.kr|www\.nhis\.or\.kr)|calendar\.google\.com)(/|$)", u))]
    assert not bad, bad[:5]
    assert not [u for u in urls if _re.search(r"/download|/file/|\.(pdf|hwpx?|zip)(\?|$)", u, _re.IGNORECASE)], "다운로드·첨부 링크가 출력에 있음"
