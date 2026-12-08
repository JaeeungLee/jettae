"""v1.1 회귀·경계 시험 — 독립 검증(qa) 지적 P0·P1·P2 재현과 뮤테이션 생존 경계.
기대값은 원문 문장(「8.5천만원 이하」 「1억 3천만원 이하」 「수도권 4억원」 「7년 이내」 「3개월 이내 결혼」)과
달력 계산으로 손으로 정한 리터럴이다(엔진 출력을 복사하지 않음).
"""
import datetime as dt

import icalendar

from jettae.engine import build_plan, check_options, compare_marriage_timing, get_source, make_calendar
from jettae.engine.util import add_months

BASIS = "2026-11-30"


def res(out, pid):
    return next(x for x in out["results"] if x["product_id"] == pid)


def path(plan, key):
    return next((p for p in plan["paths"] if p["path"] == key), None)


# ── 경계값(뮤테이션 생존 제거) ─────────────────────────────────────────────────
BUY = dict(transaction="purchase", marital_status="married", marriage_registration_date="2026-06-01",
           first_time_buyer=True, house_type="villa", price=25000, appraisal=23000, basis_date=BASIS)


def test_didimdol_newlywed_income_cap_8500():
    assert res(check_options(**BUY, income_couple=8500, income_applicant=6001), "didimdol_newlywed")["verdict"] == "가능"
    assert res(check_options(**BUY, income_couple=8501, income_applicant=6001), "didimdol_newlywed")["verdict"] == "불가"
    # 1인 소득 특례 경계 「부부 중 1인(대출신청인)의 소득이 연간 6천만원 이하」
    assert res(check_options(**BUY, income_couple=8501, income_applicant=6000), "didimdol_newlywed")["verdict"] == "가능"


JEONSE = dict(transaction="jeonse", marital_status="married", marriage_registration_date="2026-06-01",
              house_type="villa", basis_date=BASIS)


def test_seoul_income_cap_13000():
    assert res(check_options(**JEONSE, income_couple=13000, deposit=20000), "seoul_newlywed_deposit_interest")["verdict"] == "가능"
    assert res(check_options(**JEONSE, income_couple=13001, deposit=20000), "seoul_newlywed_deposit_interest")["verdict"] == "불가"


def test_beotimok_newlywed_deposit_cap_40000():
    assert res(check_options(**JEONSE, income_couple=7000, deposit=40000), "beotimok_newlywed")["verdict"] == "가능"
    assert res(check_options(**JEONSE, income_couple=7000, deposit=40001), "beotimok_newlywed")["verdict"] == "불가"


def test_marriage_seven_year_boundary_day():
    base = dict(JEONSE, marriage_registration_date="2020-06-01", income_couple=7000, deposit=20000)
    on = res(check_options(**base, application_date="2027-06-01"), "beotimok_newlywed")  # 2020-06-01 + 7년 = 2027-06-01
    assert on["verdict"] == "가능"
    assert any("원문에 없음" in c for c in on["conditions"])
    assert any("경계일" in r["text"] for r in on["reasons"])
    after = res(check_options(**base, application_date="2027-06-02"), "beotimok_newlywed")
    assert after["verdict"] == "불가"


def test_add_months_month_end():
    assert add_months(dt.date(2027, 11, 30), 3) == dt.date(2028, 2, 29)
    assert add_months(dt.date(2027, 1, 31), 1) == dt.date(2027, 2, 28)
    assert add_months(dt.date(2027, 5, 31), -3) == dt.date(2027, 2, 28)
    assert add_months(dt.date(2027, 8, 21), -6) == dt.date(2027, 2, 21)


# ── P0: 결혼예정자 접수 창의 끝 = min(신청 마감, 예식일) ─────────────────────────
P0 = dict(product_ids=["beotimok_newlywed"], balance_date="2027-03-15", wedding_date="2027-04-10", basis_date=BASIS)


def test_p0_engaged_window_cut_at_wedding():
    b = path(build_plan(**P0), "B")
    win = next(it for it in b["items"] if "접수할 수 있는 창" in it["title"])
    assert (win["date"], win["date_end"]) == ("2027-01-10", "2027-04-10")  # 예식 − 3개월 ~ 예식일
    cal = make_calendar(**P0, path="B")
    dates = [e["date"] for e in cal["events"]]
    assert "2027-04-10" in dates and "2027-06-15" not in dates
    assert any("예식일 당일" in u for u in build_plan(**P0)["unknowns"])


def test_p0_seoul_window_cut_at_wedding():
    plan = build_plan(**dict(P0, product_ids=["seoul_newlywed_deposit_interest"]))
    win = next(it for it in path(plan, "B")["items"] if it["title"].startswith("예비신혼부부로"))
    assert (win["date"], win["date_end"]) == ("2027-02-15", "2027-04-10")  # 은행 접수 시작(잔금 − 1개월) ~ 예식일


def test_p0_plan_agrees_with_check_options():
    kw = dict(transaction="jeonse", marital_status="engaged", wedding_date="2027-04-10", income_couple=7000,
              deposit=20000, house_type="villa", basis_date=BASIS)
    assert res(check_options(**kw, application_date="2027-04-10"), "beotimok_newlywed")["verdict"] == "가능"
    assert res(check_options(**kw, application_date="2027-04-11"), "beotimok_newlywed")["verdict"] == "불가"


def test_p0_empty_window_warns_instead_of_items():
    plan = build_plan(**dict(P0, wedding_date="2027-12-20"))  # 인정 시작 2027-09-20 > 마감 2027-06-15
    assert [p["path"] for p in plan["paths"]] == ["A"]
    assert any("결혼예정자로는 신청할 수 없는 일정" in w["text"] and "경로 A" in w["text"] for w in plan["warnings"])


# ── P1-2: 경로 구성은 basis_date 와 무관 ──────────────────────────────────────
def test_p1_paths_independent_of_basis():
    kw = dict(product_ids=["beotimok_newlywed"], balance_date="2027-03-15", wedding_date="2027-08-21",
              marriage_registration_date="2027-01-10")
    p1 = build_plan(**kw, basis_date="2026-11-30")
    p2 = build_plan(**kw, basis_date="2027-02-01")
    assert p1["plan_id"] == p2["plan_id"]
    assert p1["paths"] == p2["paths"]
    assert [p["path"] for p in p1["paths"]] == ["A"]  # 결혼예정 창(2027-05-21~) 전에 혼인신고


def test_p1_registration_inside_window_cuts_b():
    kw = dict(product_ids=["beotimok_newlywed"], balance_date="2027-03-15", wedding_date="2027-08-21",
              marriage_registration_date="2027-06-01")
    p1 = build_plan(**kw, basis_date="2026-11-30")
    p2 = build_plan(**kw, basis_date="2027-07-01")
    assert p1["paths"] == p2["paths"]
    win = next(it for it in path(p1, "B")["items"] if "접수할 수 있는 창" in it["title"])
    assert (win["date"], win["date_end"]) == ("2027-05-21", "2027-05-31")  # 혼인신고 전날까지


# ── P1-3: 연도만 주어진 혼인신고일이 7년 경계에 걸리면 확인 필요 ─────────────────
P13 = dict(transaction="jeonse", marital_status="married", marriage_registration_date="2020", income_couple=7000,
           deposit=20000, application_date="2027-06-01", house_type="villa", basis_date=BASIS)


def test_p1_partial_registration_straddles_seven_years():
    out = check_options(**P13)
    x = res(out, "beotimok_newlywed")
    assert x["verdict"] == "확인 필요"
    assert x["limit"] is None and x["rate"] is None
    assert "혼인신고 날짜" in x["summary"]
    assert any("양 끝" in a for a in out["assumptions"])
    sure = res(check_options(**dict(P13, marriage_registration_date="2021")), "beotimok_newlywed")  # 2021-01-01 + 7년 > 신청일
    assert sure["verdict"] == "가능"


# ── P1-4: 핵심 입력이 없으면 요약에 '조건부' ────────────────────────────────────
def test_p1_conditional_summary_when_inputs_missing():
    out = check_options(transaction="jeonse", marital_status="married", basis_date=BASIS)
    x = res(out, "beotimok_newlywed")
    assert x["verdict"] == "가능"
    assert x["summary"].startswith("가능(조건부)")
    assert "소득" in x["summary"] and "보증금" in x["summary"] and "셀 수 없음" in x["summary"]


def test_p1_compare_without_wedding_note_first():
    r = compare_marriage_timing(transaction="jeonse", income_couple=7000, deposit=20000, basis_date=BASIS)
    assert r["notes"][0].startswith("예식일(결혼 예정일)을 알려 주면")


# ── P1-5: 근거 문장 ───────────────────────────────────────────────────────────
def test_p1_dedicated_price_cap_citation_mentions_purchase_price():
    x = res(check_options(**dict(BUY, income_couple=6500)), "didimdol_newlywed_dedicated")
    sid = next(r["source_id"] for r in x["reasons"] if r["text"] == "매매가 이내")
    assert "매매" in get_source(sid)["quote"]


def test_p1_youth_rate_boundary_flagged():
    x = res(check_options(**dict(JEONSE, income_couple=4500, applicant_age=30, deposit=20000)), "beotimok_youth")
    assert x["verdict"] == "가능" and "확인 필요" in x["rate"]["calc"]


# ── P2 ────────────────────────────────────────────────────────────────────────
def test_p2_contradictory_first_time_and_owning():
    x = res(check_options(**dict(BUY, income_couple=6500, homeless=False)), "first_home_acquisition_tax")
    assert x["verdict"] == "확인 필요" and "모순" in x["summary"]


def test_p2_acquisition_tax_won_precision():
    x = res(check_options(**dict(BUY, income_couple=6500, price=19999, appraisal=None, area_m2=59)), "first_home_acquisition_tax")
    assert x["benefit"]["display"] == "199만 9,900원 감면"  # 19,999만 원 × 1% = 1,999,900원 ≤ 300만 원 → 전액 면제
    assert x["benefit"]["amount"] == 200                  # 199.99만 원 반올림


def test_p2_bogeumjari_long_term_condition():
    x = res(check_options(**dict(BUY, income_couple=6500, loan_years=40)), "bogeumjari")
    assert any("특정요건" in c for c in x["conditions"])
    y = res(check_options(**dict(BUY, income_couple=6500)), "bogeumjari")
    assert not any("특정요건" in c for c in y["conditions"])


def test_p2_calendar_sorted_by_date_and_ics_same_order():
    out = make_calendar(product_ids=["beotimok_newlywed", "seoul_newlywed_deposit_interest", "marriage_tax_credit"],
                        balance_date="2027-03-15", wedding_date="2027-08-21", contract_date="2027-01-05", basis_date=BASIS)
    dates = [e["date"] for e in out["events"]]
    assert dates == sorted(dates)
    uids = [str(v["UID"]) for v in icalendar.Calendar.from_ical(out["ics"]).walk("VEVENT")]
    assert uids == [e["uid"] for e in out["events"]]


# ── v1.7: 혼인세액공제 적용 하한(2026-12-08 운영 실측에서 발견) ───────────────────
# 조특법 제92조 본문은 「2026년 12월 31일 이전에 혼인신고를 한 경우」만 적고, 부칙 <법률 제20617호> 제1조(2025-01-01 시행)·
# 제14조(시행 이후 확정신고·연말정산하는 경우부터 적용) → 2024 과세기간(2024-01-01 이후 혼인신고분)부터. 손으로 정한 경계.
MTC = dict(transaction="purchase", marital_status="married", income_couple=6000, first_time_buyer=True,
           house_type="villa", price=20000, appraisal=20000, basis_date="2026-12-08")


def _mtc(**kw):
    return res(check_options(**{**MTC, **kw}), "marriage_tax_credit")


def test_v17_marriage_credit_lower_bound():
    assert _mtc(marriage_registration_date="2019-05-01")["verdict"] == "불가"
    assert _mtc(marriage_registration_date="2023-12-31")["verdict"] == "불가"
    assert _mtc(marriage_registration_date="2023")["verdict"] == "불가"
    assert _mtc(marriage_registration_date="2024-01-01")["verdict"] == "가능"
    assert _mtc(marriage_registration_date="2026")["verdict"] == "가능"
    assert _mtc(marriage_registration_date="2023")["source_ids"][0] == "marriage_tax_credit#3"


def test_v17_marriage_credit_no_date_is_check():
    x = _mtc()
    assert x["verdict"] == "확인 필요" and x["benefit"] is None
    assert "2024-01-01" in x["summary"] and "2026-12-31" in x["summary"]


def test_v17_marriage_credit_past_tax_year_not_next_year():
    """critic(12-08): 2024·2025년 신고분은 그해 연말정산·확정신고가 이미 지났다 → 「다음 연말정산에서」로 읽히면 안 된다."""
    x = _mtc(marriage_registration_date="2025-06")
    assert x["verdict"] == "가능" and "2025년 귀속" in x["benefit"]["display"]
    assert any("경정청구" in c for c in x["conditions"])
    y = _mtc(marriage_registration_date="2026-03-02")  # 올해 신고 → 다음 해 연말정산(일반 안내 그대로)
    assert y["verdict"] == "가능" and "귀속" not in y["benefit"]["display"]
    assert not any("경정청구" in c for c in y["conditions"])
    assert _mtc(marriage_registration_date="2027-01-01")["verdict"] == "확인 필요"


def test_v17_plan_credit_item_for_past_registration():
    kw = dict(product_ids=["didimdol_newlywed", "marriage_tax_credit"], balance_date="2027-03-15", basis_date="2026-12-08")
    p25 = build_plan(**kw, marriage_registration_date="2025-05-10")
    t25 = [i["title"] for i in path(p25, "A")["items"]]
    assert any("2025년 귀속" in t for t in t25) and not any("2월 급여일" in i.get("date_label", "") for i in path(p25, "A")["items"])
    p19 = build_plan(**kw, marriage_registration_date="2019-05-10")
    assert not any("혼인세액공제" in i["title"] for i in path(p19, "A")["items"])
    p26 = build_plan(**kw, marriage_registration_date="2026-05-10")
    assert any(i.get("date_label") == "2027년 2월 급여일까지" for i in path(p26, "A")["items"])
