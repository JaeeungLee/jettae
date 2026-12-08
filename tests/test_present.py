"""요약 표현층: 빌더가 도구 결과를 약 5,000자에서 자르므로(2026-12-08 실측) 모든 도구 결과가 4,000자 안이어야 하고,
핵심 값(판정·한도·금리·날짜)은 빠지지 않아야 한다."""
import asyncio
import json

import pytest

from jettae.present import MAX_BYTES, MAX_CHARS
from jettae.server import mcp

B = "2026-12-08"
T1 = dict(transaction="purchase", marital_status="married", marriage_registration_date="2026", income_couple=6500,
          first_time_buyer=True, house_type="villa", price=25000, appraisal=23000, basis_date=B)
PLAN = dict(product_ids=["beotimok_newlywed"], balance_date="2027-03-15", wedding_date="2027-08-21", basis_date=B)
PLAN2 = dict(product_ids=["seoul_newlywed_deposit_interest", "beotimok_newlywed"], balance_date="2027-03-15",
             wedding_date="2027-08-21", basis_date=B)

CASES = [
    ("check_options", T1),
    ("check_options", dict(transaction="purchase", marital_status="engaged", basis_date=B)),
    ("check_options", dict(transaction="jeonse", marital_status="engaged", wedding_date="2027-08-21", application_date="2027-03-02",
                           income_couple=7000, income_applicant=4000, deposit=25000, house_type="villa", basis_date=B)),
    ("compare_marriage_timing", dict(transaction="jeonse", wedding_date="2027-08-21", application_date="2027-03-02",
                                     income_couple=7000, income_applicant=4000, deposit=25000, house_type="villa", basis_date=B)),
    ("build_plan", PLAN), ("build_plan", PLAN2),
    ("make_calendar", {**PLAN, "part": "links"}), ("make_calendar", {**PLAN, "part": "ics"}),
    ("make_calendar", {**PLAN2, "part": "links"}), ("make_calendar", {**PLAN2, "part": "ics"}),
    ("document_checklist", dict(product_ids=["beotimok_newlywed"], marital_status="married", application_date="2027-03-02")),
    ("list_changes", {}), ("list_programs", {}), ("get_source", dict(source_id="beotimok_newlywed#11")),
]

# 운영 시나리오(agent/테스트_시나리오) 입력 — 2026-12-08 실측에서 「…」 잘림이 응답에 드러난 S1·S3 포함
SCEN = [
    ("check_options", T1),  # S1
    ("check_options", dict(transaction="purchase", marital_status="married", marriage_registration_date="2026", income_couple=9000,
                           income_applicant=5500, first_time_buyer=True, house_type="villa", price=25000, appraisal=23000, basis_date=B)),  # S2
    ("check_options", dict(transaction="purchase", marital_status="married", income_couple=6000, first_time_buyer=True,
                           house_type="officetel", price=20000, basis_date=B)),  # S3
    ("check_options", dict(transaction="purchase", marital_status="single", applicant_age=29, income_applicant=4000,
                           first_time_buyer=True, house_type="villa", price=20000, appraisal=20000, basis_date=B)),  # S4
    ("check_options", dict(transaction="jeonse", marital_status="engaged", wedding_date="2027-04-10", basis_date=B)),  # S10
    ("check_options", dict(transaction="jeonse", marital_status="engaged", wedding_date="2027-08-21", basis_date=B)),  # S8
    ("compare_marriage_timing", dict(transaction="jeonse", wedding_date="2027-08-21", application_date="2027-03-02",
                                     income_couple=7000, income_applicant=4000, applicant_age=31, deposit=25000,
                                     house_type="villa", basis_date=B)),  # S5
]


def _text(name, args):
    r = asyncio.run(mcp.call_tool(name, args))
    blocks = r[0] if isinstance(r, tuple) else r
    assert len(blocks) == 1
    return blocks[0].text


@pytest.mark.parametrize("name,args", CASES)
def test_under_limit_and_json(name, args):
    t = _text(name, args)
    assert len(t) <= MAX_CHARS and len(t.encode()) <= MAX_BYTES, (name, len(t), len(t.encode()))
    json.loads(t)


@pytest.mark.parametrize("name,args", SCEN)
def test_scenarios_fit_without_ellipsis(name, args):
    """시나리오 입력에서는 덜어 낸 목록(truncated)도, 「…」로 끊긴 문장도 없어야 한다 — 끊긴 문장은 모델이 사용자에게
    「도구 결과가 잘렸다」고 말하고, 전화번호 같은 값이 중간에서 잘린다."""
    t = _text(name, args)
    assert len(t) <= MAX_CHARS and len(t.encode()) <= MAX_BYTES, (name, len(t), len(t.encode()))
    d = json.loads(t)
    assert "truncated" not in d
    assert "…" not in t, [s for s in t.split('"') if "…" in s]


def test_s2_special_rule_surfaces():
    """S2(합산 9,000 · 신청인 5,500): 예외 규정으로 가능 → 그 이름이 결과에 남아야 답의 이유 칸에 나온다."""
    d = json.loads(_text(*SCEN[1]))
    by = {r["id"]: r for r in d["results"]}
    assert by["didimdol_newlywed"]["special_rule"] == "1인 소득 특례"
    assert by["didimdol_newlywed_dedicated"]["special_rule"] == "1인 소득 특례"
    assert by["bogeumjari"]["special_rule"] == "신혼소득특례"
    assert "special_rule" not in by["didimdol_general"]  # 불가 상품엔 없음
    s1 = json.loads(_text(*SCEN[0]))
    assert not any("special_rule" in r for r in s1["results"])


def test_cut_keeps_whole_sentences():
    from jettae.present import _cut
    s = "첫 문장은 짧다. 둘째 문장에 전화번호 1566-9009 가 있다. 셋째 문장."
    assert _cut(s, 40) == "첫 문장은 짧다. 둘째 문장에 전화번호 1566-9009 가 있다."
    assert _cut(s, 200) == s
    assert _cut("끊을 곳이 없는 아주 긴 한 문장" * 5, 20).endswith("…")


def test_t1_keeps_all_products_and_values():
    d = json.loads(_text("check_options", T1))
    by = {r["id"]: r for r in d["results"]}
    assert len(by) == 9
    assert by["didimdol_newlywed_dedicated"]["verdict"] == "가능" and by["didimdol_newlywed_dedicated"]["rate_pct"] == 3.5
    assert by["didimdol_newlywed"]["limit_manwon"] == 16100 and by["bogeumjari"]["rate_pct"] == 5.1
    assert "250" in by["first_home_acquisition_tax"]["benefit"]


def test_plan_and_calendar_keep_dates():
    p = _text("build_plan", PLAN)
    for d in ("2026-12-31", "2027-06-15", "2027-03-16", "2027-03-29"):
        assert d in p
    links = json.loads(_text("make_calendar", {**PLAN, "part": "links"}))
    ics = json.loads(_text("make_calendar", {**PLAN, "part": "ics"}))
    assert links["plan_id"] == ics["plan_id"] and ics["ics"].startswith("BEGIN:VCALENDAR")
    assert all(e["add_url"].startswith("https://calendar.google.com/calendar/render?action=TEMPLATE") for e in links["events"])
    assert ics["event_count"] == len(links["events"])
