"""HTTP 스모크: 떠 있는 서버에 MCP 클라이언트로 붙어 initialize → tools/list → check_options(T1).

사용: python scripts/smoke_http.py [URL] [--host-header 이름] [--skeleton]
  --skeleton  엔진이 아직 스텁일 때(도구 목록 8종만 확인)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

EXPECTED_TOOLS = {
    "check_options",
    "compare_marriage_timing",
    "build_plan",
    "make_calendar",
    "document_checklist",
    "get_source",
    "list_changes",
    "list_programs",
}

T1 = {
    "transaction": "purchase",
    "marital_status": "married",
    "marriage_registration_date": "2026",
    "income_couple": 6500,
    "first_time_buyer": True,
    "house_type": "villa",
    "price": 25000,
    "appraisal": 23000,
    "basis_date": "2026-12-08",
}


async def run(url: str, host_header: str | None, skeleton: bool) -> int:
    headers = {"Host": host_header} if host_header else None
    async with streamablehttp_client(url, headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            print("server:", init.serverInfo.name, "protocol:", init.protocolVersion)
            tools = await session.list_tools()
            names = {t.name for t in tools.tools}
            print("tools:", sorted(names))
            if names != EXPECTED_TOOLS:
                print("FAIL tools mismatch:", names ^ EXPECTED_TOOLS)
                return 1
            for t in tools.tools:
                if not t.description or not any("가" <= ch <= "힣" for ch in t.description):
                    print("FAIL description not Korean:", t.name)
                    return 1
            if skeleton:
                print("OK skeleton")
                return 0
            res = await session.call_tool("check_options", T1)
            text = "".join(getattr(c, "text", "") for c in res.content)
            data = json.loads(text)
            if "error" in data:
                print("FAIL engine error:", data["error"])
                return 1
            by_id = {r["product_id"]: r for r in data["results"]}
            dn = by_id["didimdol_newlywed"]
            ok = dn["verdict"] == "가능" and dn["limit"]["amount"] == 16100 and abs(dn["rate"]["pct"] - 3.6) < 1e-9
            print("didimdol_newlywed:", dn["verdict"], dn["limit"]["amount"], dn["rate"]["pct"])
            if not ok:
                print("FAIL T1 values")
                return 1
            print("OK full")
            return 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?", default="http://127.0.0.1:8000/mcp")
    ap.add_argument("--host-header")
    ap.add_argument("--skeleton", action="store_true")
    a = ap.parse_args()
    sys.exit(asyncio.run(run(a.url, a.host_header, a.skeleton)))


if __name__ == "__main__":
    main()
