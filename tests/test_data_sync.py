"""server/data/*.json 이 정본(BeMyAgent_2026/rules/*.json)과 바이트 동일한지. 정본이 없는 곳(CI)에서는 건너뛴다."""
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parents[1]
RULES = SERVER.parent / "rules"
NAMES = ["rules.json", "deadlines.json", "documents.json", "changes.json"]


@pytest.mark.parametrize("name", NAMES)
def test_data_matches_canonical_rules(name):
    canonical = RULES / name
    if not canonical.exists():
        pytest.skip(f"정본 {canonical} 없음(CI)")
    assert (SERVER / "data" / name).read_bytes() == canonical.read_bytes()
