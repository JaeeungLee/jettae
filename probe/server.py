"""검수 탐침: 상수만 돌려주는 도구 1개짜리 최소 MCP 서버(빌더 자동 검수 동작 확인용)."""
from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field

mcp = FastMCP(
    name="jettae-probe",
    host="0.0.0.0",
    port=8000,
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=True,
    log_level="WARNING",
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


@mcp.tool(
    annotations=ToolAnnotations(title="오늘의 기준 금리 단위", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    description="금리 표기 단위를 돌려준다.",
)
def rate_unit(kind: Annotated[int, Field(description="1 또는 2", ge=1, le=2)] = 1) -> dict[str, Any]:
    return {"unit": "%" if kind == 1 else "%p"}


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
