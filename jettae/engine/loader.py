"""data/*.json 읽기(한 번만). 엔진의 정책 숫자는 모두 여기서 온다."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[2] / "data"


@lru_cache(maxsize=None)
def _load(name: str):
    with open(DATA_DIR / f"{name}.json", encoding="utf-8") as f:
        return json.load(f)


def products() -> dict[str, dict]:
    return {p["id"]: p for p in _load("rules")}


def product(pid: str) -> dict:
    return products()[pid]


def deadlines_doc() -> dict:
    return _load("deadlines")


def deadlines() -> dict[str, dict]:
    return {d["id"]: d for d in _load("deadlines")["deadlines"]}


def deadline(did: str) -> dict:
    return deadlines()[did]


def documents_doc() -> dict:
    return _load("documents")


def documents() -> list[dict]:
    return _load("documents")["documents"]


def changes() -> list[dict]:
    return _load("changes")
