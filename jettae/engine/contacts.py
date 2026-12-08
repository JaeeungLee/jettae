"""물을 곳. 전화번호는 rules/_원문 사본(2026-11-30 수집)에서 확인한 것만 적는다 — 없으면 기관·창구 이름만.

확인 위치(원문 사본 파일 → 공식 URL):
  hug   주택도시보증공사 콜센터 1566-9009 · 국토교통부 콜센터 1599-0001
        ← didimdol.txt (https://nhuf.molit.go.kr/FP/FP05/FP0503/FP05030101.jsp)
  hf    한국주택금융공사 콜센터 1688-8114
        ← bogeumjari.txt (https://bank.hf.go.kr/IBMN01M002), seoul_notice.txt
  seoul 서울시 다산콜센터 02-120 · 서울시 전월세종합지원센터 02-2133-1200~8 ·
        협약은행 국민 1599-9999 · 하나 1599-2222 · 신한 1599-8000
        ← seoul_notice.txt (서울특별시공고 제2025-3067호)
  nts   국세청 고객센터 126 ← bgj_full.txt (HF 화면의 '국세청 고객센터(☎126' 안내)
  gu    구청 주택과 · 구청 세무과 — 번호는 원문에 없어 이름만
"""
from __future__ import annotations

CONTACTS = {
    "hug": "주택도시보증공사 콜센터 1566-9009 또는 기금 수탁은행",
    "molit": "국토교통부 콜센터 1599-0001",
    "hf": "한국주택금융공사 콜센터 1688-8114",
    "seoul_bank": "협약은행(국민 1599-9999 · 하나 1599-2222 · 신한 1599-8000)",
    "seoul_center": "서울시 전월세종합지원센터 02-2133-1200~8",
    "dasan": "서울시 다산콜센터 02-120",
    "nts": "국세청 고객센터 126",
    "gu_tax": "주택 소재지 구청 세무과(취득세)",
    "gu_housing": "해당 구청 주택과",
}


def ask(key: str) -> str:
    return CONTACTS[key]
