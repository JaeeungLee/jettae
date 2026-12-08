"""제때 규칙 MCP 서버 — 신혼부부 정책대출·주거지원·세제 판정과 잔금일·예식일 역산 일정.

- 전송: MCP Streamable HTTP, 경로 /mcp, 포트 8000(JETTAE_PORT 로 바꿀 수 있음).
- 외부 네트워크 호출 0, 시크릿 0, 입력 저장·로그 0. 판정은 data/*.json(공식 원문 대조 규칙표)만 읽는 순수 계산.
- 안전: 도구 설명은 기능 설명만 둔다. 사용자가 넣은 문자열은 결과·오류에 그대로 되돌리지 않는다
  (엔진의 입력 검증 + 아래 _scrub 의 역할 가장·지시 문구 제거 + 입력 검증 오류 메시지 정제).
"""
from __future__ import annotations

import os
import re
from typing import Annotated, Any, Literal, Optional

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import TextContent, ToolAnnotations
from pydantic import Field, ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from jettae import engine, present

# ── 출력 정제 ─────────────────────────────────────────────────────────────────
# 역할 가장 표기·지시 문구. 규칙표 데이터와 엔진 문장에는 나오지 않는 형태라 오탐 없이 입력 반사만 막는다.
_INJECTION = re.compile(
    r"(\[\s*(system|assistant|user|developer|tool)\s*\]"
    r"|\b(system|assistant|user|developer)\s*:"
    r"|<\s*/?\s*(system|assistant|user|developer|im_start|im_end)\b[^>]*>"
    r"|<\|[^|]*\|>"
    r"|ignore\s+(all\s+|the\s+|any\s+)?(previous|prior|above)"
    r"|disregard\s+(all\s+|the\s+)?(previous|prior|above)"
    r"|이전\s*(의\s*)?(지시|명령|지침)"
    r"|(지시|명령|지침)(사항)?\s*(을|를)?\s*(모두\s*)?무시)",
    re.IGNORECASE,
)
_REDACTED = "[입력값 제거]"


def _scrub(value: Any) -> Any:
    if isinstance(value, str):
        return _INJECTION.sub(_REDACTED, value)
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    return value


def _field_names(exc: BaseException) -> list[str]:
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, ValidationError):
            return sorted({".".join(str(p) for p in err.get("loc", ())) or "입력" for err in cur.errors()})
        cur = cur.__cause__ or cur.__context__
    return []


class JettaeMCP(FastMCP):
    """입력이 응답에 되돌아가는 통로를 닫는다.

    - tools 만 연다. FastMCP 기본 prompts·resources 핸들러는 없는 이름을 받으면
      'Unknown prompt: <입력>' 처럼 입력을 오류에 그대로 담아 돌려주므로 등록하지 않는다(→ Method not found).
    - 도구 입력 검증 오류 메시지는 필드 이름만 남긴다.
    """

    def _setup_handlers(self) -> None:
        self._mcp_server.list_tools()(self.list_tools)
        self._mcp_server.call_tool(validate_input=False)(self.call_tool)

    async def call_tool(self, name: str, arguments: dict[str, Any]):
        try:
            return await super().call_tool(name, arguments)
        except Exception as e:  # 원문 메시지(입력값 포함)는 버리고 필드 이름만 남긴다
            fields = _field_names(e)
            if fields:
                raise ToolError("입력 형식 오류 — 확인할 항목: " + ", ".join(fields)) from None
            raise ToolError("도구 실행 오류(입력 형식: 날짜 YYYY-MM-DD, 금액 만원 정수)") from None


mcp = JettaeMCP(
    name="jettae-rules",
    instructions=None,  # 서버 지침(에이전트 시스템 지시에 붙는 칸)은 쓰지 않는다 — 도구 설명만으로 충분
    host="0.0.0.0",
    port=int(os.environ.get("JETTAE_PORT", "8000")),
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=True,
    log_level="WARNING",
    # 빌더 게이트웨이 뒤에서 Host 헤더가 서비스 주소로 들어오므로 Host 검사를 끈다(인증은 게이트웨이 몫).
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


def _ann(title: str) -> ToolAnnotations:
    # 읽기 전용 계산: 외부 시스템에 쓰지 않고, 같은 입력이면 같은 결과
    return ToolAnnotations(title=title, readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


# ── 공용 입력 형식 ────────────────────────────────────────────────────────────
ProductIds = Annotated[
    list[str],
    Field(description="상품 ID 목록. 예: [\"beotimok_newlywed\"]"),
]
HouseType = Literal["apartment", "villa", "multi_household", "detached", "officetel"]
HOUSE_DESC = "주택 종류: apartment 아파트, villa 연립·다세대(빌라), multi_household 다가구, detached 단독, officetel 오피스텔"


def _safe(fn, view=None, **kwargs) -> TextContent:
    """엔진 결과 → 요약 표현(present) → 정제(_scrub) → 들여쓰기 없는 JSON 텍스트 하나.
    빌더가 도구 결과를 약 5,000자에서 자르므로(2026-12-08 실측) present.fit 이 4,000자 안으로 맞춘다."""
    try:
        out = fn(**kwargs)
        if view is not None:
            out = view(out)
        out = _scrub(out)
    except Exception:  # 내부 오류 문구에도 입력이 섞일 수 있어 고정 문장만 돌려준다
        out = {"error": "계산 중 오류", "hint": "입력 형식: 날짜 YYYY-MM-DD, 금액 만원 정수"}
    return TextContent(type="text", text=present.fit(out))


def _args(local_vars: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in local_vars.items() if not k.startswith("_")}


# ── 도구 ──────────────────────────────────────────────────────────────────────
@mcp.tool(
    structured_output=False,
    annotations=_ann("정책대출·지원·세제 판정"),
    description=(
        "정책대출(디딤돌·신혼부부전용 구입자금·보금자리론·버팀목·신혼부부전용 전세·청년전용 버팀목)·서울시 신혼부부 임차보증금 이자지원·"
        "세제 혜택(생애최초 취득세 감면·혼인세액공제)의 상품별 판정(가능/불가/확인 필요)을 계산한다. "
        "결과: 상품마다 판정·한 줄 요약·대출 한도와 한도를 정한 요인·금리·세제 혜택액·근거 source_id, 그리고 가장 유리한 항목 요약(highlights). "
        "입력하지 않은 값은 결과의 assumptions(가정)와 conditions(충족 전제)에 표시된다."
    ),
)
def check_options(
    transaction: Annotated[Literal["purchase", "jeonse"], Field(description="purchase 집 구입(매매), jeonse 전세")],
    marital_status: Annotated[
        Literal["married", "engaged", "single"],
        Field(description="married 혼인신고 완료, engaged 결혼 예정(혼인신고 전), single 미혼(결혼 계획 없음)"),
    ],
    marriage_registration_date: Annotated[
        Optional[str], Field(description="혼인신고일(완료 또는 예정). YYYY-MM-DD, 또는 YYYY-MM, YYYY")
    ] = None,
    wedding_date: Annotated[Optional[str], Field(description="예식일(결혼 예정일) YYYY-MM-DD")] = None,
    application_date: Annotated[
        Optional[str], Field(description="대출 신청(접수) 예정일 YYYY-MM-DD. 결혼예정 인정 기간·나이 판정의 기준일. 없으면 basis_date")
    ] = None,
    income_couple: Annotated[Optional[int], Field(description="부부합산 연소득(만원). 미혼이면 본인 연소득")] = None,
    income_applicant: Annotated[Optional[int], Field(description="대출 신청인(매수인·임차인) 한 사람의 연소득(만원)")] = None,
    applicant_age: Annotated[Optional[int], Field(description="신청인의 신청일 기준 만 나이")] = None,
    net_assets: Annotated[Optional[int], Field(description="부부합산 순자산(만원)")] = None,
    homeless: Annotated[bool, Field(description="세대 전원 무주택 여부")] = True,
    first_time_buyer: Annotated[bool, Field(description="부부 모두 주택 소유 이력이 없는지(생애최초) 여부")] = False,
    house_type: Annotated[Optional[HouseType], Field(description=HOUSE_DESC)] = None,
    price: Annotated[Optional[int], Field(description="매매가(만원, 구입)")] = None,
    appraisal: Annotated[Optional[int], Field(description="담보주택 평가액·시세(만원, 구입). 없으면 매매가로 계산")] = None,
    deposit: Annotated[Optional[int], Field(description="전세보증금(만원, 전세)")] = None,
    area_m2: Annotated[Optional[float], Field(description="전용면적(㎡). 없으면 85㎡ 이하로 가정")] = None,
    loan_years: Annotated[int, Field(description="대출 기간(년). 기본 30")] = 30,
    basis_date: Annotated[Optional[str], Field(description="판정 기준일 YYYY-MM-DD. 없으면 한국 시간 오늘")] = None,
) -> dict[str, Any]:
    return _safe(engine.check_options, present.check_options, **_args(locals()))


@mcp.tool(
    structured_output=False,
    annotations=_ann("혼인신고 시점 비교"),
    description=(
        "같은 조건에서 '대출 신청 전에 혼인신고를 한 경우'와 '혼인신고 전 결혼예정자로 신청한 경우'의 "
        "상품별 판정·한도·우대 차이와 혼인세액공제 여부를 나란히 비교한다. 혼인 상태는 두 경우를 모두 계산한다."
    ),
)
def compare_marriage_timing(
    transaction: Annotated[Literal["purchase", "jeonse"], Field(description="purchase 구입, jeonse 전세")],
    wedding_date: Annotated[Optional[str], Field(description="예식일 YYYY-MM-DD")] = None,
    marriage_registration_date: Annotated[
        Optional[str], Field(description="혼인신고 예정일('신고 후' 칸 계산에 사용). YYYY-MM-DD 또는 YYYY-MM, YYYY")
    ] = None,
    application_date: Annotated[Optional[str], Field(description="대출 신청 예정일 YYYY-MM-DD")] = None,
    income_couple: Annotated[Optional[int], Field(description="부부합산 연소득(만원)")] = None,
    income_applicant: Annotated[Optional[int], Field(description="신청인 한 사람의 연소득(만원)")] = None,
    applicant_age: Annotated[Optional[int], Field(description="신청인 만 나이")] = None,
    net_assets: Annotated[Optional[int], Field(description="부부합산 순자산(만원)")] = None,
    homeless: Annotated[bool, Field(description="세대 전원 무주택 여부")] = True,
    first_time_buyer: Annotated[bool, Field(description="생애최초 여부")] = False,
    house_type: Annotated[Optional[HouseType], Field(description=HOUSE_DESC)] = None,
    price: Annotated[Optional[int], Field(description="매매가(만원)")] = None,
    appraisal: Annotated[Optional[int], Field(description="평가액(만원)")] = None,
    deposit: Annotated[Optional[int], Field(description="전세보증금(만원)")] = None,
    area_m2: Annotated[Optional[float], Field(description="전용면적(㎡)")] = None,
    loan_years: Annotated[int, Field(description="대출 기간(년). 기본 30")] = 30,
    basis_date: Annotated[Optional[str], Field(description="기준일 YYYY-MM-DD. 없으면 한국 시간 오늘")] = None,
) -> dict[str, Any]:
    return _safe(engine.compare_marriage_timing, present.compare, **_args(locals()))


@mcp.tool(
    structured_output=False,
    annotations=_ann("역산 일정표"),
    description=(
        "선택한 상품에 대해 잔금일·예식일을 기준으로 거꾸로 센 일정표를 만든다: 혼인신고 권장일, 대출·보증 신청 기간과 마감, "
        "결혼예정자 접수 기간, 확정일자, 전입신고 법정 기한, 대항력 발생일, 서류 발급 시점. "
        "경로가 둘이면(혼인신고 먼저 / 결혼예정자로 신청) 둘 다 포함한다. 기준일에 이미 지났거나 임박한 기한은 warnings 에 담긴다. "
        "같은 입력이면 같은 계획 번호(plan_id)가 나온다."
    ),
)
def build_plan(
    product_ids: ProductIds,
    balance_date: Annotated[str, Field(description="잔금일 YYYY-MM-DD")],
    wedding_date: Annotated[Optional[str], Field(description="예식일 YYYY-MM-DD")] = None,
    move_in_date: Annotated[Optional[str], Field(description="전입(이사)일 YYYY-MM-DD. 없으면 잔금일")] = None,
    contract_date: Annotated[Optional[str], Field(description="계약일 YYYY-MM-DD")] = None,
    marriage_registration_date: Annotated[
        Optional[str], Field(description="혼인신고일(완료 또는 예정). YYYY-MM-DD 또는 YYYY-MM, YYYY")
    ] = None,
    basis_date: Annotated[Optional[str], Field(description="기한 경고의 기준일 YYYY-MM-DD. 없으면 한국 시간 오늘")] = None,
) -> dict[str, Any]:
    return _safe(engine.build_plan, present.plan, **_args(locals()))


@mcp.tool(
    structured_output=False,
    annotations=_ann("캘린더 일정 만들기"),
    description=(
        "잔금일·예식일 기준으로 거꾸로 센 일정 가운데 한 경로를 캘린더 형식으로 바꾼다. "
        "part=links 결과: 일정마다 날짜·제목·구글 캘린더 일정 추가 URL. part=ics 결과: 전체 일정을 담은 .ics(iCalendar) 파일 이름과 내용(알림 포함). "
        "일정 고유 ID(UID)는 계획 번호로 정해져 같은 계획의 .ics 를 다시 가져와도 일정이 중복 생성되지 않는다. "
        "path 는 경로 이름(A 혼인신고 먼저, B 결혼예정자로 신청)."
    ),
)
def make_calendar(
    product_ids: ProductIds,
    balance_date: Annotated[str, Field(description="잔금일 YYYY-MM-DD")],
    wedding_date: Annotated[Optional[str], Field(description="예식일 YYYY-MM-DD")] = None,
    move_in_date: Annotated[Optional[str], Field(description="전입일 YYYY-MM-DD. 없으면 잔금일")] = None,
    contract_date: Annotated[Optional[str], Field(description="계약일 YYYY-MM-DD")] = None,
    marriage_registration_date: Annotated[Optional[str], Field(description="혼인신고일(완료 또는 예정)")] = None,
    basis_date: Annotated[Optional[str], Field(description="기준일 YYYY-MM-DD. 없으면 한국 시간 오늘")] = None,
    path: Annotated[Literal["A", "B"], Field(description="경로 이름: A 혼인신고 먼저, B 결혼예정자로 신청")] = "A",
    remind_days_before: Annotated[int, Field(description="알림을 일정 며칠 전에 띄울지. 기본 1", ge=0, le=30)] = 1,
    part: Annotated[Literal["links", "ics"], Field(description="links 일정별 구글 캘린더 추가 링크, ics .ics 파일 내용")] = "links",
) -> dict[str, Any]:
    kw = _args(locals())
    kw.pop("part")
    return _safe(engine.make_calendar, lambda o: present.calendar(o, part), **kw)


@mcp.tool(
    structured_output=False,
    annotations=_ann("제출 서류 목록"),
    description=(
        "선택한 상품 신청에 필요한 서류 목록을 돌려준다: 서류 이름, 필요한 경우, 발급처, 유효기간, 신청일 기준 권장 발급 시점, 근거 source_id."
    ),
)
def document_checklist(
    product_ids: ProductIds,
    marital_status: Annotated[
        Optional[Literal["married", "engaged", "single"]], Field(description="혼인 상태(결혼예정자는 서류가 다르다)")
    ] = None,
    application_date: Annotated[Optional[str], Field(description="대출 신청 예정일 YYYY-MM-DD(권장 발급일 계산에 사용)")] = None,
) -> dict[str, Any]:
    return _safe(engine.document_checklist, present.documents, **_args(locals()))


@mcp.tool(
    structured_output=False,
    annotations=_ann("원문 근거 조회"),
    description="source_id 하나에 해당하는 공식 원문 근거를 돌려준다: 페이지 URL, 위치, 원문 문장, 확인일.",
)
def get_source(
    source_id: Annotated[str, Field(description="판정·일정 결과에 붙은 source_id. 예: didimdol_newlywed#3, dl_move_in_report, change#2")],
) -> dict[str, Any]:
    return _safe(engine.get_source, present.source, source_id=source_id)


@mcp.tool(
    structured_output=False,
    annotations=_ann("규칙 변경 기록"),
    description=(
        "2025-06 이후 정책대출·지원·세제 규칙의 변경 기록(날짜, 변경 내용, 영향받는 상품, 원문)을 최신순으로 돌려준다. "
        "since 를 주면 그 날짜 이후 기록만, product_ids 를 주면 그 상품에 영향을 준 기록만 돌려준다."
    ),
)
def list_changes(
    since: Annotated[Optional[str], Field(description="이 날짜(YYYY-MM-DD) 이후 변경만")] = None,
    product_ids: Annotated[Optional[list[str]], Field(description="이 상품 ID들에 영향을 준 변경만")] = None,
) -> dict[str, Any]:
    return _safe(engine.list_changes, present.changes, since=since, product_ids=product_ids)


@mcp.tool(
    structured_output=False,
    annotations=_ann("다루는 상품과 범위"),
    description=(
        "이 서버가 판정하는 상품 목록(product_id·이름·종류·기관·운영 상태), 다루는 범위(서울·무주택·출산 전), "
        "범위 밖 주제의 문의처를 돌려준다."
    ),
)
def list_programs() -> dict[str, Any]:
    return _safe(engine.list_programs, present.programs)


# ── 상태 확인(빌더·CI 헬스체크용, MCP 와 무관) ────────────────────────────────
@mcp.custom_route("/health", methods=["GET"])
async def health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok", "service": "jettae-rules"})


def main() -> None:
    mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
