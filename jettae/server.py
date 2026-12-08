"""제때 규칙 MCP 서버 — 신혼부부 정책대출·주거지원·세제 판정과 잔금일·예식일 역산 일정.

- 전송: MCP Streamable HTTP, 경로 /mcp, 포트 8000(JETTAE_PORT 로 바꿀 수 있음).
- 외부 네트워크 호출 0, 시크릿 0, 입력 저장·로그 0. 판정은 data/*.json(공식 원문 대조 규칙표)만 읽는 순수 계산.
"""
from __future__ import annotations

import os
from typing import Annotated, Any, Literal, Optional

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field
from starlette.requests import Request
from starlette.responses import JSONResponse

from jettae import engine

INSTRUCTIONS = (
    "제때: 서울에서 첫 신혼집(구입·전세)을 준비하는 무주택 신혼부부·결혼예정자를 위한 규칙 계산 도구. "
    "자격·한도·금리·세제 혜택·기한 날짜는 반드시 이 도구가 낸 값만 쓰고 직접 계산하거나 지어내지 않는다. "
    "금액 단위는 만원, 날짜는 YYYY-MM-DD. 판정은 '가능'·'불가'·'확인 필요' 셋뿐이다. "
    "모든 판정과 날짜에는 source_id 가 있고 get_source 로 원문 문장·URL을 볼 수 있다."
)

mcp = FastMCP(
    name="jettae-rules",
    instructions=INSTRUCTIONS,
    host="0.0.0.0",
    port=int(os.environ.get("JETTAE_PORT", "8000")),
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=True,
    log_level="WARNING",
    # 빌더 게이트웨이 뒤에서 Host 헤더가 서비스 주소로 들어오므로 Host 검사를 끈다(인증은 게이트웨이 몫).
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)

# ── 공용 입력 형식 ────────────────────────────────────────────────────────────
ProductIds = Annotated[
    list[str],
    Field(description="상품 ID 목록. check_options 결과의 product_id 또는 list_programs 의 product_id 를 그대로 쓴다. 예: [\"beotimok_newlywed\"]"),
]


def _safe(fn, **kwargs) -> dict[str, Any]:
    try:
        return fn(**kwargs)
    except Exception as e:  # 도구 오류는 에이전트가 읽고 고칠 수 있게 짧은 문장으로
        return {"error": f"{type(e).__name__}: {e}", "hint": "입력 형식(날짜 YYYY-MM-DD, 금액 만원 정수, 상품 ID)을 확인해 다시 호출하세요."}


# ── 도구 ──────────────────────────────────────────────────────────────────────
@mcp.tool(
    description=(
        "신혼부부·결혼예정자가 받을 수 있는 정책대출(디딤돌·신혼부부전용 구입자금·보금자리론·버팀목·신혼부부전용 전세·청년전용 버팀목)"
        "·서울시 신혼부부 임차보증금 이자지원·세제 혜택(생애최초 취득세 감면·혼인세액공제)을 한 번에 판정한다. "
        "상품마다 판정(가능/불가/확인 필요), 이유와 근거 source_id, 대출 한도와 한도를 묶는 요인, 금리, 세제 혜택액을 돌려준다. "
        "사용자가 '뭐 받을 수 있어?', '얼마까지 빌려?', '금리는?'처럼 자격·한도·금리를 물으면 이 도구를 부른다. "
        "입력에 없는 값은 비워 두면 도구가 가정(assumptions)이나 충족 전제(conditions)로 표시한다."
    )
)
def check_options(
    transaction: Annotated[Literal["purchase", "jeonse"], Field(description="purchase = 집 구입(매매), jeonse = 전세")],
    marital_status: Annotated[
        Literal["married", "engaged", "single"],
        Field(description="married = 혼인신고 완료, engaged = 결혼 예정(혼인신고 전), single = 미혼(결혼 계획 없음)"),
    ],
    marriage_registration_date: Annotated[
        Optional[str], Field(description="혼인신고일(했거나 할 예정). YYYY-MM-DD, 날짜를 모르면 YYYY-MM 또는 YYYY")
    ] = None,
    wedding_date: Annotated[Optional[str], Field(description="예식일(결혼 예정일) YYYY-MM-DD")] = None,
    application_date: Annotated[
        Optional[str], Field(description="대출 신청(접수) 예정일 YYYY-MM-DD. 결혼예정 인정 기간·나이 판정의 기준. 없으면 basis_date")
    ] = None,
    income_couple: Annotated[Optional[int], Field(description="부부합산 연소득(만원). 미혼이면 본인 연소득")] = None,
    income_applicant: Annotated[Optional[int], Field(description="대출 신청인(매수인·임차인) 한 사람의 연소득(만원)")] = None,
    applicant_age: Annotated[Optional[int], Field(description="신청인의 신청일 기준 만 나이")] = None,
    net_assets: Annotated[Optional[int], Field(description="부부합산 순자산(만원)")] = None,
    homeless: Annotated[bool, Field(description="세대 전원 무주택이면 true")] = True,
    first_time_buyer: Annotated[bool, Field(description="부부 모두 주택을 소유한 적이 없으면(생애최초) true")] = False,
    house_type: Annotated[
        Optional[Literal["apartment", "villa", "multi_household", "detached", "officetel"]],
        Field(description="apartment 아파트, villa 연립·다세대(빌라), multi_household 다가구, detached 단독, officetel 오피스텔"),
    ] = None,
    price: Annotated[Optional[int], Field(description="매매가(만원, 구입일 때)")] = None,
    appraisal: Annotated[Optional[int], Field(description="담보주택 평가액·시세(만원, 구입일 때). 모르면 비운다(매매가로 본다)")] = None,
    deposit: Annotated[Optional[int], Field(description="전세보증금(만원, 전세일 때)")] = None,
    area_m2: Annotated[Optional[float], Field(description="전용면적(㎡). 모르면 비운다(85㎡ 이하로 가정)")] = None,
    loan_years: Annotated[int, Field(description="대출 기간(년). 기본 30")] = 30,
    basis_date: Annotated[Optional[str], Field(description="판정 기준일 YYYY-MM-DD. 비우면 오늘(한국 시간)")] = None,
) -> dict[str, Any]:
    return _safe(engine.check_options, **_args(locals()))


@mcp.tool(
    description=(
        "혼인신고를 대출 신청 '전에 할 때'와 '안 하고 결혼예정자로 신청할 때'를 같은 조건으로 나란히 비교한다. "
        "상품별로 판정·한도·우대가 어떻게 달라지는지와 혼인세액공제 여부를 돌려준다. "
        "사용자가 '혼인신고 언제 해야 해?', '12월에 할까 1월에 할까?', '신고 전이면 어떻게 돼?'라고 물으면 부른다. "
        "입력은 check_options 와 같다(marital_status 는 두 경우를 도구가 만든다)."
    )
)
def compare_marriage_timing(
    transaction: Annotated[Literal["purchase", "jeonse"], Field(description="purchase = 구입, jeonse = 전세")],
    wedding_date: Annotated[Optional[str], Field(description="예식일 YYYY-MM-DD")] = None,
    marriage_registration_date: Annotated[
        Optional[str], Field(description="혼인신고를 할 예정일(신고 '후' 칸에 쓴다). YYYY-MM-DD 또는 YYYY-MM, YYYY")
    ] = None,
    application_date: Annotated[Optional[str], Field(description="대출 신청 예정일 YYYY-MM-DD")] = None,
    income_couple: Annotated[Optional[int], Field(description="부부합산 연소득(만원)")] = None,
    income_applicant: Annotated[Optional[int], Field(description="신청인 한 사람의 연소득(만원)")] = None,
    applicant_age: Annotated[Optional[int], Field(description="신청인 만 나이")] = None,
    net_assets: Annotated[Optional[int], Field(description="부부합산 순자산(만원)")] = None,
    homeless: Annotated[bool, Field(description="세대 전원 무주택이면 true")] = True,
    first_time_buyer: Annotated[bool, Field(description="생애최초면 true")] = False,
    house_type: Annotated[
        Optional[Literal["apartment", "villa", "multi_household", "detached", "officetel"]],
        Field(description="주택 종류"),
    ] = None,
    price: Annotated[Optional[int], Field(description="매매가(만원)")] = None,
    appraisal: Annotated[Optional[int], Field(description="평가액(만원)")] = None,
    deposit: Annotated[Optional[int], Field(description="전세보증금(만원)")] = None,
    area_m2: Annotated[Optional[float], Field(description="전용면적(㎡)")] = None,
    loan_years: Annotated[int, Field(description="대출 기간(년). 기본 30")] = 30,
    basis_date: Annotated[Optional[str], Field(description="기준일 YYYY-MM-DD. 비우면 오늘")] = None,
) -> dict[str, Any]:
    return _safe(engine.compare_marriage_timing, **_args(locals()))


@mcp.tool(
    description=(
        "고른 상품을 받기 위해 해야 할 일을 잔금일·예식일에서 거꾸로 세어 날짜표로 만든다(혼인신고 권장일, 대출·보증 신청 기간과 마감, "
        "결혼예정자로 신청할 수 있는 창, 확정일자, 전입신고 법정 기한, 대항력 발생일, 서류 발급 시점 등). "
        "경로가 둘이면(혼인신고 먼저 / 결혼예정자로 신청) 둘 다 준다. 기준일에 이미 지났거나 임박한 기한은 warnings 로 경고한다. "
        "같은 조건이면 같은 계획 번호(plan_id)가 나온다. 사용자가 '언제 뭐 해야 해?', '일정 짜 줘'라고 하면 부른다."
    )
)
def build_plan(
    product_ids: ProductIds,
    balance_date: Annotated[str, Field(description="잔금일 YYYY-MM-DD")],
    wedding_date: Annotated[Optional[str], Field(description="예식일 YYYY-MM-DD")] = None,
    move_in_date: Annotated[Optional[str], Field(description="전입(이사)일 YYYY-MM-DD. 비우면 잔금일")] = None,
    contract_date: Annotated[Optional[str], Field(description="계약일 YYYY-MM-DD. 모르면 비운다")] = None,
    marriage_registration_date: Annotated[
        Optional[str], Field(description="혼인신고일(했거나 할 예정). YYYY-MM-DD 또는 YYYY-MM, YYYY")
    ] = None,
    basis_date: Annotated[Optional[str], Field(description="기준일 YYYY-MM-DD(기한 경고 기준). 비우면 오늘")] = None,
) -> dict[str, Any]:
    return _safe(engine.build_plan, **_args(locals()))


@mcp.tool(
    description=(
        "build_plan 과 같은 입력으로 만든 일정을 캘린더에 넣을 수 있게 한다: 일정마다 '구글 캘린더에 추가' 링크(누르면 일정이 채워진 화면이 열린다)와 "
        ".ics 캘린더 파일 내용(아이폰·갤럭시·아웃룩·구글 캘린더에서 가져오기, 하루 전 알림 포함)을 돌려준다. "
        "일정 고유 ID(UID)가 계획 번호로 고정이라 같은 계획을 다시 가져와도 일정이 겹쳐 생기지 않는다. "
        "사용자가 계획을 확인하고 '캘린더에 넣어 줘', '등록해 줘'라고 할 때만 부른다. path 는 build_plan 의 경로(A 또는 B)."
    )
)
def make_calendar(
    product_ids: ProductIds,
    balance_date: Annotated[str, Field(description="잔금일 YYYY-MM-DD")],
    wedding_date: Annotated[Optional[str], Field(description="예식일 YYYY-MM-DD")] = None,
    move_in_date: Annotated[Optional[str], Field(description="전입일 YYYY-MM-DD. 비우면 잔금일")] = None,
    contract_date: Annotated[Optional[str], Field(description="계약일 YYYY-MM-DD")] = None,
    marriage_registration_date: Annotated[Optional[str], Field(description="혼인신고일(예정)")] = None,
    basis_date: Annotated[Optional[str], Field(description="기준일 YYYY-MM-DD. 비우면 오늘")] = None,
    path: Annotated[str, Field(description="build_plan 경로 이름. 기본 A")] = "A",
    remind_days_before: Annotated[int, Field(description="며칠 전에 알림을 띄울지. 기본 1", ge=0, le=30)] = 1,
) -> dict[str, Any]:
    return _safe(engine.make_calendar, **_args(locals()))


@mcp.tool(
    description=(
        "고른 상품 신청에 필요한 서류 체크리스트: 서류 이름, 필요한 경우, 발급처, 유효기간, 신청일 기준 권장 발급 시점, 근거 source_id. "
        "사용자가 '서류 뭐 떼야 해?', '준비물'을 물으면 부른다."
    )
)
def document_checklist(
    product_ids: ProductIds,
    marital_status: Annotated[
        Optional[Literal["married", "engaged", "single"]], Field(description="혼인 상태(결혼예정자 서류가 다르다)")
    ] = None,
    application_date: Annotated[Optional[str], Field(description="대출 신청 예정일 YYYY-MM-DD(권장 발급일 계산)")] = None,
) -> dict[str, Any]:
    return _safe(engine.document_checklist, **_args(locals()))


@mcp.tool(
    description=(
        "source_id 하나의 원문 근거를 돌려준다: 공식 페이지 URL, 위치, 원문 문장 그대로, 확인일. "
        "사용자가 '근거는?', '어디에 나와?', '왜?'라고 물으면 판정·날짜에 붙은 source_id 로 부른다."
    )
)
def get_source(source_id: Annotated[str, Field(description="예: didimdol_newlywed#3, dl_move_in_report, change#2")]) -> dict[str, Any]:
    return _safe(engine.get_source, source_id=source_id)


@mcp.tool(
    description=(
        "2025-06 이후 정책대출·지원·세제 규칙이 바뀐 기록을 최신순으로 돌려준다(날짜, 무엇이, 영향받는 상품, 원문). "
        "사용자가 '바뀐 거 있어?', '요즘 달라진 것'을 물으면 부른다. since 를 주면 그 날짜 이후만."
    )
)
def list_changes(
    since: Annotated[Optional[str], Field(description="이 날짜(YYYY-MM-DD) 이후 변경만")] = None,
    product_ids: Annotated[Optional[list[str]], Field(description="이 상품들에 영향 준 변경만")] = None,
) -> dict[str, Any]:
    return _safe(engine.list_changes, since=since, product_ids=product_ids)


@mcp.tool(
    description=(
        "제때가 판정할 수 있는 상품 목록(product_id·이름·종류·기관·운영 상태)과 다루는 범위, 범위 밖 질문의 문의처를 돌려준다. "
        "목록에 없는 지원(예: 구청 자체 지원, 다른 시·도 사업)을 물으면 이 도구로 범위를 확인하고, 숫자를 지어내지 말고 문의처를 안내한다."
    )
)
def list_programs() -> dict[str, Any]:
    return _safe(engine.list_programs)


def _args(local_vars: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in local_vars.items() if not k.startswith("_")}


# ── 상태 확인(빌더·CI 헬스체크용, MCP 와 무관) ────────────────────────────────
@mcp.custom_route("/health", methods=["GET"])
async def health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok", "service": "jettae-rules"})


def main() -> None:
    mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
