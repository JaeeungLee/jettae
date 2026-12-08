"""MCP 서버가 도구 8종을 한국어 설명·고정 입력 형식으로 등록하는지(릴리즈 때 도구 정의가 고정되므로 회귀 방지)."""
import asyncio
import json
from pathlib import Path

from jettae.server import mcp

SNAPSHOT = Path(__file__).with_name("tool_schema_snapshot.json")


def _tools():
    return asyncio.run(mcp.list_tools())


def test_eight_tools_with_korean_descriptions():
    tools = _tools()
    assert sorted(t.name for t in tools) == sorted(
        [
            "check_options",
            "compare_marriage_timing",
            "build_plan",
            "make_calendar",
            "document_checklist",
            "get_source",
            "list_changes",
            "list_programs",
        ]
    )
    for t in tools:
        assert any("가" <= ch <= "힣" for ch in t.description), t.name


def test_required_inputs():
    req = {t.name: sorted(t.inputSchema.get("required", [])) for t in _tools()}
    assert req["check_options"] == ["marital_status", "transaction"]
    assert req["compare_marriage_timing"] == ["transaction"]
    assert req["build_plan"] == ["balance_date", "product_ids"]
    assert req["make_calendar"] == ["balance_date", "product_ids"]
    assert req["document_checklist"] == ["product_ids"]
    assert req["get_source"] == ["source_id"]
    assert req["list_changes"] == []
    assert req["list_programs"] == []


def test_schema_matches_snapshot():
    """도구 정의(이름·설명·입력 형식)가 스냅숏과 같아야 한다. 의도한 변경이면 스냅숏을 다시 만든다:
    python -c "import asyncio,json;from jettae.server import mcp;print(json.dumps([t.model_dump(include={'name','description','inputSchema'}) for t in asyncio.run(mcp.list_tools())],ensure_ascii=False,indent=1))" > tests/tool_schema_snapshot.json
    """
    current = [t.model_dump(include={"name", "description", "inputSchema"}) for t in _tools()]
    if not SNAPSHOT.exists():
        SNAPSHOT.write_text(json.dumps(current, ensure_ascii=False, indent=1), encoding="utf-8")
    assert json.loads(SNAPSHOT.read_text(encoding="utf-8")) == current
