import re

import icalendar

from jettae.engine import make_calendar

KW = dict(product_ids=["beotimok_newlywed", "seoul_newlywed_deposit_interest"], balance_date="2027-03-15",
          wedding_date="2027-08-21", basis_date="2026-11-30")


def test_ics_parses_and_uids_unique():
    for path in ("A", "B"):
        out = make_calendar(**KW, path=path)
        cal = icalendar.Calendar.from_ical(out["ics"])
        events = [c for c in cal.walk("VEVENT")]
        assert len(events) == len(out["events"]) > 0
        uids = [str(e["UID"]) for e in events]
        assert len(set(uids)) == len(uids)
        # 75옥텟 접기 뒤에도 한글 제목·설명이 그대로 돌아온다
        assert [str(e["SUMMARY"]) for e in events] == [x["title"] for x in out["events"]]
        assert [str(e["DESCRIPTION"]) for e in events] == [x["description"] for x in out["events"]]
        assert all(u.startswith(out["plan_id"] + "-") and u.endswith("@jettae") for u in uids)
        for e in events:
            assert e.decoded("DTEND") - e.decoded("DTSTART") == __import__("datetime").timedelta(days=1)
            alarms = [a for a in e.walk("VALARM")]
            assert len(alarms) == 1 and str(alarms[0]["TRIGGER"].to_ical(), "ascii") == "-P1D"
        assert out["ics_filename"] == f"jettae-{out['plan_id']}.ics"


def test_ics_crlf_and_folding():
    ics = make_calendar(**KW)["ics"]
    assert ics.endswith("\r\n")
    assert "\n" not in ics.replace("\r\n", "")
    for line in ics.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75


def test_same_input_same_bytes():
    a = make_calendar(**KW)
    b = make_calendar(**KW)
    assert a["ics"] == b["ics"] and a["events"] == b["events"]
    c = make_calendar(**dict(KW, basis_date="2027-02-01"))
    assert c["ics"] == a["ics"]  # 기준일은 일정 내용·UID 에 영향 없음


def test_google_url_format():
    out = make_calendar(**KW)
    for e in out["events"]:
        url = e["google_calendar_url"]
        assert url.startswith("https://calendar.google.com/calendar/render?action=TEMPLATE")
        m = re.search(r"&dates=(\d{8})/(\d{8})&", url)
        assert m and m.group(1) == e["date"].replace("-", "")


def test_undated_items_excluded_and_reminder():
    out = make_calendar(**KW, remind_days_before=3)
    assert out["excluded"] and all(x["reason"] == "날짜 미정이라 제외" for x in out["excluded"])
    assert "TRIGGER:-P3D" in out["ics"]
    assert "error" in make_calendar(**KW, path="Z")
