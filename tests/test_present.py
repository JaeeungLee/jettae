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
