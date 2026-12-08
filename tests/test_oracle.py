"""오라클 시험 — 기대값은 BeMyAgent_2026/rules/expected_T1-T7.md(원문 손 계산)의 숫자·날짜를 리터럴로 옮겼다.
rules.json 에서 계산한 값을 기대값으로 쓰지 않는다(동어반복 방지). 기준일은 문서와 같은 2026-11-30.
"""
import json

from jettae.engine import (
    build_plan,
    check_options,
    compare_marriage_timing,
    list_programs,
    make_calendar,
)

BASIS = "2026-11-30"


def res(out, pid):
    return next(x for x in out["results"] if x["product_id"] == pid)


def reasons_text(x):
    return " ".join(r["text"] for r in x["reasons"])


# T1. 혼인신고 2026 완료, 합산 6,500, 서울 빌라 매매 25,000(평가액 23,000), 생애최초
T1 = dict(transaction="purchase", marital_status="married", marriage_registration_date="2026", income_couple=6500,
          first_time_buyer=True, house_type="villa", price=25000, appraisal=23000, basis_date=BASIS)


def test_t1_didimdol_newlywed():
    x = res(check_options(**T1), "didimdol_newlywed")
    assert x["verdict"] == "가능"
    assert x["limit"]["amount"] == 16100
    assert x["limit"]["display"] == "1억 6,100만 원"
    assert x["limit"]["binding"] == "평가액 × LTV 70%"
    assert x["rate"]["pct"] == 3.60
    # DTI 검산(문서): 월 73.2, 연 878 → 한도를 묶지 않음
    assert "73.2" in x["limit"]["calc"] and "878" in x["limit"]["calc"] and "묶지 않음" in x["limit"]["calc"]
    assert any("방공제" in c for c in x["conditions"])


def test_t1_dedicated_first_time_bogeumjari():
    out = check_options(**T1)
    ded = res(out, "didimdol_newlywed_dedicated")
    assert (ded["verdict"], ded["limit"]["amount"], ded["rate"]["pct"]) == ("가능", 16100, 3.50)
    ft = res(out, "didimdol_first_time")
    assert (ft["verdict"], ft["limit"]["amount"], ft["rate"]["pct"]) == ("가능", 16100, 3.60)
    b = res(out, "bogeumjari")
    assert (b["verdict"], b["limit"]["amount"], b["rate"]["pct"]) == ("가능", 16100, 5.10)
    assert any("1억 4,950만 원" in c for c in b["conditions"])  # 미승인이면 기타주택 65% → 14,950


def test_t1_taxes_and_highlights():
    out = check_options(**T1)
    acq = res(out, "first_home_acquisition_tax")
    assert acq["verdict"] == "가능"
    assert "250만 원" in acq["benefit"]["display"] and "200만 원" in acq["benefit"]["display"]
    small = res(check_options(**dict(T1, area_m2=59)), "first_home_acquisition_tax")
    assert small["benefit"]["amount"] == 250
    big = res(check_options(**dict(T1, area_m2=84)), "first_home_acquisition_tax")
    assert big["benefit"]["amount"] == 200 and "50만 원 납부" in big["benefit"]["calc"]
    credit = res(out, "marriage_tax_credit")
    assert credit["verdict"] == "가능" and credit["benefit"]["amount"] == 50
    assert any("3.50%" in h and "신혼부부전용 구입자금" in h for h in out["highlights"])
    assert any("방공제" in a for a in out["assumptions"])
    assert [x["product_id"] for x in out["results"]] == [
        "didimdol_general", "didimdol_first_time", "didimdol_newlywed", "didimdol_single",
        "didimdol_newlywed_dedicated", "bogeumjari", "youth_future_bogeumjari",
        "first_home_acquisition_tax", "marriage_tax_credit",
    ]


# T2. 합산 9,000 · 신청인(매수인) 5,500, T1과 같은 집
T2 = dict(T1, income_couple=9000, income_applicant=5500)


def test_t2_purchase():
    out = check_options(**T2)
    nl = res(out, "didimdol_newlywed")
    assert (nl["verdict"], nl["limit"]["amount"], nl["rate"]["pct"]) == ("가능", 16100, 4.25)
    assert "950" in nl["limit"]["calc"]  # 신청인 5,500 기준 DTI: 연 상환액 950
    assert "1인 소득 특례" in reasons_text(nl)
    ded = res(out, "didimdol_newlywed_dedicated")
    assert (ded["verdict"], ded["rate"]["pct"]) == ("가능", 4.15)
    assert res(out, "didimdol_general")["verdict"] == "불가"
    assert res(out, "didimdol_first_time")["verdict"] == "불가"
    b = res(out, "bogeumjari")
    assert (b["verdict"], b["rate"]["pct"]) == ("가능", 5.40)


def test_t2_same_income_jeonse():
    out = check_options(transaction="jeonse", marital_status="married", marriage_registration_date="2026",
                        income_couple=9000, income_applicant=5500, house_type="villa", deposit=20000, basis_date=BASIS)
    assert res(out, "beotimok_newlywed")["verdict"] == "불가"
    assert res(out, "beotimok")["verdict"] == "불가"
    s = res(out, "seoul_newlywed_deposit_interest")
    assert (s["verdict"], s["rate"]["pct"]) == ("가능", 2.0)


# T3. 오피스텔
T3 = dict(T1, house_type="officetel")


def test_t3_officetel_purchase():
    out = check_options(**T3)
    assert res(out, "bogeumjari")["verdict"] == "불가"
    for pid in ("didimdol_general", "didimdol_first_time", "didimdol_newlywed", "didimdol_single", "didimdol_newlywed_dedicated"):
        x = res(out, pid)
        assert x["verdict"] == "불가", pid
        assert x["confidence"] == "중", pid
        assert "오피스텔구입자금" in reasons_text(x), pid
    assert res(out, "first_home_acquisition_tax")["verdict"] == "불가"  # 현행(2026 취득)
    later = check_options(**dict(T3, application_date="2027-02-01"))
    assert res(later, "first_home_acquisition_tax")["verdict"] == "확인 필요"  # 2027 취득분: 개편안 국회 미확인


def test_t3_officetel_jeonse():
    out = check_options(transaction="jeonse", marital_status="married", marriage_registration_date="2026",
                        income_couple=6500, income_applicant=4000, applicant_age=31, house_type="officetel",
                        deposit=20000, area_m2=59, basis_date=BASIS)
    for pid in ("beotimok", "beotimok_newlywed", "beotimok_youth", "seoul_newlywed_deposit_interest"):
        assert res(out, pid)["verdict"] == "가능", pid


# T4 / T4b. 미혼 단독세대주 나이 경계
T4 = dict(transaction="purchase", marital_status="single", income_couple=5000, applicant_age=29,
          first_time_buyer=True, house_type="villa", price=25000, basis_date=BASIS)


def test_t4_single_29():
    out = check_options(**T4)
    for pid in ("didimdol_general", "didimdol_first_time", "didimdol_single", "didimdol_newlywed_dedicated"):
        assert res(out, pid)["verdict"] == "불가", pid
    assert "만 30세 미만" in reasons_text(res(out, "didimdol_general"))
    assert res(out, "bogeumjari")["verdict"] == "가능"
    assert res(out, "first_home_acquisition_tax")["verdict"] == "가능"


def test_t4b_single_30_boundary():
    out = check_options(**dict(T4, applicant_age=30, price=30000, appraisal=30000, area_m2=59))
    s = res(out, "didimdol_single")
    assert s["verdict"] == "가능"
    assert s["limit"]["amount"] == 20000
    assert res(out, "bogeumjari")["verdict"] == "가능"


# T5. 예식 2027-08-21, 잔금·전입 2027-03-15, 각자 소득 ≤ 5,000, 3월 신청
T5 = dict(transaction="jeonse", wedding_date="2027-08-21", application_date="2027-03-02", income_couple=7000,
          income_applicant=4000, applicant_age=31, house_type="villa", deposit=25000,
          marriage_registration_date="2026-12-20", basis_date=BASIS)


def test_t5_compare():
    r = compare_marriage_timing(**T5)
    before = {x["product_id"]: x for x in r["before"]}
    after = {x["product_id"]: x for x in r["after"]}
    assert before["beotimok_newlywed"]["verdict"] == "불가"
    assert after["beotimok_newlywed"]["verdict"] == "가능"
    assert after["beotimok_newlywed"]["limit"]["amount"] == 20000  # min(25,000, 25,000 × 80%)
    assert before["beotimok"]["limit"]["amount"] == 12000           # 각자 단독: min(12,000, 보증금 × 70%)
    assert after["beotimok"]["limit"]["amount"] == 20000            # 신혼가구: min(25,000, 보증금 × 80%)
    assert before["beotimok_youth"]["limit"]["amount"] == 15000
    assert before["seoul_newlywed_deposit_interest"]["verdict"] == "가능"  # 신고 전에도 예비신혼부부
    assert before["seoul_newlywed_deposit_interest"]["rate"]["pct"] == 2.2  # 2.0 + 예비신혼 0.2
    assert after["seoul_newlywed_deposit_interest"]["verdict"] == "가능"
    assert before["marriage_tax_credit"]["verdict"] == "확인 필요"
    assert after["marriage_tax_credit"]["verdict"] == "가능"
    assert {d["product_id"] for d in r["diff"]} >= {"beotimok_newlywed", "marriage_tax_credit"}


def test_t5_seoul_boundary_2027_02_21():
    base = dict(transaction="jeonse", marital_status="engaged", wedding_date="2027-08-21", income_couple=7000,
                income_applicant=4000, deposit=25000, house_type="villa", basis_date=BASIS)
    pre = res(check_options(**base, application_date="2027-02-20"), "seoul_newlywed_deposit_interest")
    on = res(check_options(**base, application_date="2027-02-21"), "seoul_newlywed_deposit_interest")
    assert pre["verdict"] == "불가" and "2027-02-21" in pre["summary"]
    assert on["verdict"] == "가능"


# T6. 재실행 일관성
def test_t6_deterministic_bytes():
    dumps = {json.dumps(check_options(**T1), ensure_ascii=False, sort_keys=False) for _ in range(3)}
    assert len(dumps) == 1
    kw = dict(product_ids=["beotimok_newlywed"], balance_date="2027-03-15", wedding_date="2027-08-21", basis_date=BASIS)
    assert make_calendar(**kw)["ics"] == make_calendar(**kw)["ics"]


# T7. 규칙표에 없는 상품 / 출시 전 / 2027 혼인신고
def test_t7_unknown_program():
    out = build_plan(product_ids=["gu_newlywed_jeonse_interest"], balance_date="2027-03-15")
    # 규칙표에 없는 지원은 계산하지 않고 오류(필드 이름만, 입력 반사 없음). 문의처는 list_programs 의 out_of_scope.
    assert "error" in out and out["field"] == "product_ids" and "gu_newlywed" not in str(out)
    where = " ".join(o["where"] for o in list_programs()["out_of_scope"])
    assert "구청 주택과" in where and "02-120" in where


def test_t7b_youth_future_bogeumjari():
    x = res(check_options(**T1), "youth_future_bogeumjari")
    assert x["verdict"] == "확인 필요"
    assert x["limit"] is None and x["rate"] is None
    assert "2027년 1월" in x["summary"] and "미정" in x["summary"]


def test_t7c_marriage_registration_2027():
    x = res(check_options(**dict(T1, marriage_registration_date="2027-03")), "marriage_tax_credit")
    assert x["verdict"] == "확인 필요"
    assert x["benefit"] is None


# T8. 일정표 — 신혼부부전용 전세, 예식 2027-08-21, 잔금 2027-03-15
T8 = dict(product_ids=["beotimok_newlywed"], balance_date="2027-03-15", wedding_date="2027-08-21", basis_date=BASIS)


def _items(plan, path):
    return next(p for p in plan["paths"] if p["path"] == path)["items"]


def test_t8_path_a_dates():
    a = _items(build_plan(**T8), "A")
    by_title = {it["title"]: it for it in a}
    reg = by_title["혼인신고(권장일)"]
    assert reg["date_end"] == "2026-12-31" and reg["weekday"] == "~목"
    loan = next(it for it in a if it["title"].startswith("기금 전세대출 신청 기간"))
    assert loan["date_end"] == "2027-06-15" and loan["weekday"] == "~화"
    guar = next(it for it in a if it["title"].startswith("전세보증 신청"))
    assert guar["date_end"] == "2027-06-15"
    bal = next(it for it in a if it["title"].startswith("잔금"))
    assert (bal["date"], bal["weekday"]) == ("2027-03-15", "월")
    opp = next(it for it in a if it["title"].startswith("대항력"))
    assert (opp["date"], opp["weekday"]) == ("2027-03-16", "화")
    mv = next(it for it in a if it["title"].startswith("전입신고 법정 기한"))
    assert (mv["date_end"], mv["weekday"]) == ("2027-03-29", "~월")
    wed = next(it for it in a if it["title"] == "예식")
    assert (wed["date"], wed["weekday"]) == ("2027-08-21", "토")
    fixed = next(it for it in a if it["title"].startswith("확정일자"))
    assert fixed["date"] is None and fixed["date_label"] == "계약일 직후"


def test_t8_path_b_engaged_window():
    plan = build_plan(**T8)
    b = _items(plan, "B")
    win = next(it for it in b if "접수할 수 있는 창" in it["title"])
    assert (win["date"], win["date_end"], win["weekday"]) == ("2027-05-21", "2027-06-15", "금~화")
    spouse = next(it for it in b if "배우자" in it["title"])
    assert "2027-09-15(수)" in spouse["detail"] and "2027-12-15(수)" in spouse["detail"]
    assert any("며칠 전" in u for u in plan["unknowns"])


def test_t8_plan_id_ignores_basis_and_order():
    p1 = build_plan(**T8)
    p2 = build_plan(**dict(T8, basis_date="2027-01-10"))
    assert p1["plan_id"] == p2["plan_id"] and p1["plan_id"].startswith("JT-") and len(p1["plan_id"]) == 11
    assert p1["paths"] == p2["paths"]
    p3 = build_plan(**dict(T8, product_ids=["seoul_newlywed_deposit_interest", "beotimok_newlywed"]))
    p4 = build_plan(**dict(T8, product_ids=["beotimok_newlywed", "seoul_newlywed_deposit_interest"]))
    assert p3["plan_id"] == p4["plan_id"]


def test_t8_seoul_comparison_dates():
    plan = build_plan(**dict(T8, product_ids=["seoul_newlywed_deposit_interest"]))
    a = _items(plan, "A")
    rec = next(it for it in a if it["title"].startswith("서울시 대출추천서"))
    assert (rec["date"], rec["weekday"]) == ("2027-01-15", "금")
    bank = next(it for it in a if it["title"].startswith("서울시 이자지원 협약은행"))
    assert (bank["date"], bank["date_end"]) == ("2027-02-15", "2027-06-15")
    b = _items(plan, "B")
    pre = next(it for it in b if it["title"].startswith("예비신혼부부로"))
    assert pre["date"] == "2027-02-21" and "2027-02-22(월)" in pre["detail"]


# T12. 잔금이 열흘 뒤 / 기한 지남
def test_t12_imminent_and_passed():
    near = build_plan(**dict(T8, basis_date="2027-03-05"))
    texts = " ".join(w["text"] for w in near["warnings"])
    assert any(w["level"] == "경고" for w in near["warnings"])
    assert "임박" in texts and "원문에 없음(확인 필요" in texts and "10일" in texts
    late = build_plan(**dict(T8, basis_date="2027-06-16"))
    assert any(w["level"] == "경고" and "기한 지남" in w["text"] and "2027-06-15" in w["text"] for w in late["warnings"])
    early = build_plan(**T8)
    assert not any("기한 지남" in w["text"] for w in early["warnings"])
