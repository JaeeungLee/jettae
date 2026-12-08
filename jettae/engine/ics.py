"""make_calendar — build_plan 한 경로를 구글 캘린더 추가 링크 + RFC 5545 .ics 로.

결정성: 같은 입력이면 같은 바이트. DTSTAMP 는 생성 시각이 아니라 잔금일 00:00:00Z(계획 입력에서 정해지는 값).
UID = <plan_id>-<item_id>@jettae (기간 항목의 시작 일정은 <plan_id>-<item_id>-start@jettae) → 다시 가져와도 겹치지 않는다.
"""
from __future__ import annotations

import datetime as dt
from urllib.parse import quote

from .plan import build_plan_core
from .util import InputError

GCAL = "https://calendar.google.com/calendar/render?action=TEMPLATE"


def _first_url(source_ids: list[str]) -> str | None:
    from .refs import get_source_core

    # 기한 근거(dl_*)를 먼저 — 날짜를 만든 원문이 그 일정의 근거다
    for sid in sorted(source_ids, key=lambda x: (not x.startswith("dl_"), source_ids.index(x))):
        s = get_source_core(sid)
        url = s.get("url")
        if url:
            return url.split(" ")[0]
    return None


def _ics_text(s: str) -> str:
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\\n").replace("\n", "\\n")


def _fold(line: str) -> str:
    """75옥텟 접기(멀티바이트 글자를 자르지 않음). 이어지는 줄은 공백 1개로 시작(그 공백도 75에 포함)."""
    out, cur, limit = [], b"", 75
    for ch in line:
        b = ch.encode("utf-8")
        if len(cur) + len(b) > limit:
            out.append(cur.decode("utf-8"))
            cur, limit = b" " + b, 75
        else:
            cur += b
    out.append(cur.decode("utf-8"))
    return "\r\n".join(out)


def _ymd(d: dt.date) -> str:
    return d.strftime("%Y%m%d")


def make_calendar_core(product_ids, balance_date, wedding_date=None, move_in_date=None, contract_date=None,
                       marriage_registration_date=None, basis_date=None, path="A", remind_days_before=1) -> dict:
    if isinstance(remind_days_before, bool) or not isinstance(remind_days_before, int) or not 0 <= remind_days_before <= 30:
        raise InputError("remind_days_before 가 잘못됐습니다", "remind_days_before", "0~30 사이 정수(며칠 전 알림)")
    plan = build_plan_core(product_ids=product_ids, balance_date=balance_date, wedding_date=wedding_date,
                           move_in_date=move_in_date, contract_date=contract_date,
                           marriage_registration_date=marriage_registration_date, basis_date=basis_date)
    if "error" in plan:
        return plan
    paths = {p["path"]: p for p in plan["paths"]}
    if not isinstance(path, str) or path not in paths:
        raise InputError("이 계획에 없는 경로입니다", "path", "build_plan 결과의 paths[].path 값(A 또는 B)")
    path = next(k for k in paths if k == path)  # 결과에는 계획이 만든 값(입력 문자열 아님)을 쓴다
    pid = plan["plan_id"]
    events, excluded = [], []
    for idx, it in enumerate(paths[path]["items"]):
        url = _first_url(it["source_ids"])
        desc = f"제때 계획 {pid} · 경로 {path} {it['id']}" + (f" · 근거 {url}" if url else "")
        made = []
        if it["date"] and it["date_end"]:
            made.append((it["date"], f"[시작] {it['title']}", f"{pid}-{it['id']}-start@jettae"))
            made.append((it["date_end"], f"[마감] {it['title']}", f"{pid}-{it['id']}@jettae"))
        elif it["date_end"]:
            made.append((it["date_end"], f"[마감] {it['title']}", f"{pid}-{it['id']}@jettae"))
        elif it["date"]:
            made.append((it["date"], it["title"], f"{pid}-{it['id']}@jettae"))
        else:
            excluded.append({"id": it["id"], "title": it["title"], "date_label": it["date_label"], "reason": "날짜 미정이라 제외"})
            continue
        for date, title, uid in made:
            d = dt.date.fromisoformat(date)
            gurl = (f"{GCAL}&text={quote(title, safe='')}&dates={_ymd(d)}/{_ymd(d + dt.timedelta(days=1))}"
                    f"&details={quote(desc, safe='')}")
            events.append((date, idx, len(events), {"uid": uid, "title": title, "date": date, "description": desc,
                                                    "google_calendar_url": gurl}))
    # 날짜순(같은 날이면 경로 안 항목 순서, 같은 항목이면 시작 → 마감) — ics VEVENT 도 같은 순서
    events = [e[3] for e in sorted(events, key=lambda t: (t[0], t[1], t[2]))]

    stamp = dt.date.fromisoformat(plan["inputs"]["balance_date"]).strftime("%Y%m%dT000000Z")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//jettae//jettae-rules//KO",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_text('제때 ' + pid)}",
    ]
    for e in events:
        d = dt.date.fromisoformat(e["date"])
        lines += [
            "BEGIN:VEVENT",
            f"UID:{e['uid']}",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{_ymd(d)}",
            f"DTEND;VALUE=DATE:{_ymd(d + dt.timedelta(days=1))}",
            f"SUMMARY:{_ics_text(e['title'])}",
            f"DESCRIPTION:{_ics_text(e['description'])}",
            "TRANSP:TRANSPARENT",
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            f"DESCRIPTION:{_ics_text(e['title'])}",
            f"TRIGGER:-P{remind_days_before}D",
            "END:VALARM",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    ics = "\r\n".join(_fold(x) for x in lines) + "\r\n"
    return {
        "plan_id": pid,
        "path": path,
        "events": events,
        "excluded": excluded,
        "ics_filename": f"jettae-{pid}.ics",
        "ics": ics,
    }
