"""도구 결과 요약 표현층 — 빌더가 도구 결과를 약 5,000자에서 자르므로(2026-12-08 실측) 도구마다 4,000자 안으로 줄인다.

엔진(jettae.engine)의 전체 결과는 그대로 두고(시험·근거의 정본), 여기서 에이전트에게 보낼 핵심만 고른다:
판정·한도·금리·혜택·요약 문장·근거 ID. 계산 과정 문장(calc)·이유 목록 전체는 뺀다(근거는 get_source 로 조회).
"""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

MAX_CHARS = 4500   # 실측 절단 ≈ 5,000자(≈ 6,700바이트) — 글자·바이트 둘 다 여유를 둔다
MAX_BYTES = 6000
_IDS = 3


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _cut(s: str | None, n: int) -> str | None:
    """n자 안으로. 넘치면 문장 끝(「. 」)에서 끊어 뒤 문장을 덜어 낸다 — 「…」로 끊으면 모델이 「도구 결과가 잘렸다」고
    사용자에게 말하고, 전화번호처럼 중간이 잘린 값이 남는다(2026-12-08 운영 실측 S1·S3). 문장 끝이 없을 때만 「…」."""
    if s is None or len(s) <= n:
        return s
    head = s[: n + 1]
    end = head.rfind(". ")
    if end >= n // 2:
        return s[: end + 1]
    return s[: n - 1].rstrip() + "…"


def _dedupe(xs):
    seen, out = set(), []
    for x in xs:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


# ── check_options ────────────────────────────────────────────────────────────
def _result(r: dict) -> dict:
    o = {"id": r["product_id"], "name": r["name"], "verdict": r["verdict"], "summary": _cut(r.get("summary"), 200)}
    # 예외 규정으로 가능해진 경우 그 이름(「… → 1인 소득 특례」) — 이유 목록 전체는 크기 때문에 빼므로 이것만 남긴다
    special = _dedupe(x["text"].split("→")[-1].strip() for x in r.get("reasons", []) if "특례" in x["text"] and "→" in x["text"])
    if special and r["verdict"] != "불가":
        o["special_rule"] = _cut(special[0], 24)
    if r.get("limit"):
        o["limit"] = f'{r["limit"]["display"]}({r["limit"]["binding"]})'
        o["limit_manwon"] = r["limit"]["amount"]
    if r.get("rate"):
        o["rate_pct"] = r["rate"]["pct"]
    if r.get("benefit"):
        o["benefit"] = r["benefit"]["display"]
    o["source_ids"] = r.get("source_ids", [])[:_IDS]
    return o


def check_options(out: dict) -> dict:
    if "error" in out:
        return out
    conds = _dedupe(c for r in out["results"] if r["verdict"] != "불가" for c in r.get("conditions", []))
    return {
        "basis_date": out["basis_date"],
        "application_date": out["application_date"],
        "highlights": [_cut(h, 220) for h in out.get("highlights", [])],
        "results": [_result(r) for r in out["results"]],
        "assumptions": [_cut(a, 120) for a in out.get("assumptions", [])],
        "conditions": [_cut(c, 120) for c in conds[:6]],
    }


# ── compare_marriage_timing ──────────────────────────────────────────────────
def compare(out: dict) -> dict:
    if "error" in out:
        return out
    changed = {d["product_id"] for d in out.get("diff", [])}
    same = [f'{b["name"]}: {b["verdict"]}' for b in out.get("before", []) if b["product_id"] not in changed]
    return {
        "basis_date": out["basis_date"],
        "application_date": out["application_date"],
        "diff": [{"id": d["product_id"], "name": d["name"], "before": d["before"], "after": d["after"],
                  "source_ids": d.get("source_ids", [])[:_IDS]} for d in out.get("diff", [])],
        "same_before_after": same,
        "notes": [_cut(n, 160) for n in out.get("notes", [])[:4]],
    }


# ── build_plan ───────────────────────────────────────────────────────────────
def _item(it: dict) -> dict:
    o = {"id": it["id"], "when": it["date_label"] + (f'({it["weekday"]})' if it.get("weekday") and it["weekday"] != "—" else ""),
         "what": it["title"], "hard": it.get("hard", False)}
    if it.get("detail"):
        o["note"] = _cut(it["detail"], 55)
    o["source_ids"] = it.get("source_ids", [])[:1]
    return o


def plan(out: dict) -> dict:
    if "error" in out:
        return out
    return {
        "plan_id": out["plan_id"],
        "basis_date": out["basis_date"],
        "paths": [{"path": p["path"], "title": p["title"], "items": [_item(i) for i in p["items"]]} for p in out["paths"]],
        "warnings": [_cut(w["text"], 160) for w in out.get("warnings", [])],
        "unknowns": [_cut(u, 90) for u in out.get("unknowns", [])[:3]],
    }


# ── make_calendar ────────────────────────────────────────────────────────────
def _short_gcal(url: str) -> str:
    """구글 캘린더 추가 링크에서 details 를 빼 길이를 줄인다(제목·날짜는 그대로)."""
    parts = urlsplit(url)
    q = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "details"]
    return f"{parts.scheme}://{parts.netloc}{parts.path}?{urlencode(q, safe='/')}"


def calendar(out: dict, part: str = "links") -> dict:
    """part=links: 일정별 구글 캘린더 추가 링크 / part=ics: .ics 본문(둘을 한 번에 담으면 5,000자를 넘는다)."""
    if "error" in out:
        return out
    head = {"plan_id": out["plan_id"], "path": out["path"], "ics_filename": out["ics_filename"]}
    if part == "ics":
        return {**head, "event_count": len(out["events"]), "ics": out["ics"]}
    return {
        **head,
        "events": [{"date": e["date"], "title": e["title"], "add_url": _short_gcal(e["google_calendar_url"])} for e in out["events"]],
        "not_on_calendar": [x if isinstance(x, str) else x.get("title") for x in out.get("excluded", [])],
    }


# ── document_checklist ───────────────────────────────────────────────────────
def documents(out: dict) -> dict:
    if "error" in out:
        return out
    return {
        "application_date": out.get("application_date"),
        "documents": [{"doc": _cut(d["doc"], 40), "when_needed": _cut(d.get("condition"), 36), "issuer": _cut(d.get("issuer"), 28),
                       "validity": _cut(d.get("validity"), 30), "source_id": d.get("source_id")} for d in out.get("documents", [])],
        "issue_timing": _cut(next((d.get("recommended_issue") for d in out.get("documents", []) if d.get("recommended_issue")), None), 90),
        "notes": [_cut(n, 120) for n in out.get("notes", [])[:3]],
    }


# ── list_changes · list_programs · get_source ────────────────────────────────
def changes(out: dict) -> dict:
    if "error" in out:
        return out
    return {"changes": [{"source_id": c["source_id"], "date": c["date"], "what": _cut(c["what"], 150)} for c in out["changes"]]}


def programs(out: dict) -> dict:
    if "error" in out:
        return out
    return {
        "scope": out["scope"],
        "programs": [{"id": p["product_id"], "name": p["name"], "kind": p["category"], "status": p["status"]} for p in out["programs"]],
        "out_of_scope": out["out_of_scope"],
    }


def source(out: dict) -> dict:
    if "error" in out:
        return out
    o = {k: out.get(k) for k in ("source_id", "url", "url_note", "section", "checked_at")}
    o["quote"] = _cut(out.get("quote"), 1500)
    o["section"] = _cut(o["section"], 200)
    return {k: v for k, v in o.items() if v is not None}


def _too_big(s: str) -> bool:
    return len(s) > MAX_CHARS or len(s.encode("utf-8")) > MAX_BYTES


def fit(obj: dict) -> str:
    """JSON 문자열로. 넘치면 긴 목록 칸을 뒤에서부터 덜어 글자·바이트 상한 안에 넣는다(마지막 안전장치)."""
    s = dumps(obj)
    if not _too_big(s):
        return s
    for key in ("conditions", "assumptions", "unknowns", "notes", "same_before_after", "not_on_calendar", "documents"):
        while isinstance(obj.get(key), list) and obj[key] and _too_big(dumps(obj)):
            obj[key] = obj[key][:-1]
    obj["truncated"] = True  # 목록 일부를 덜어 냄 — 범위를 좁혀(상품 수를 줄여) 다시 부르면 전부 나온다
    return dumps(obj)
