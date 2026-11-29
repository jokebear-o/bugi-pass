"""FR-002 → FR-004 연동 테스트: 선택된 업소의 메뉴 가격을 예산 계산에 사용한다."""
import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parents[1]))

from services.places import initialize_demo_db, search_places
from services.budget import simulate_budget


def test_selected_place_prices_are_used_for_budget(tmp_path):
    db_path = tmp_path / "sample.db"
    initialize_demo_db(db_path)
    selected = [p for p in search_places("부산진구", db_path=db_path) if p.menu in ("국밥", "아메리카노")]  # 9000 + 4500
    spends = [place.price for place in selected]
    result = simulate_budget(30000, spends, [3100])
    assert (result.spend_total, result.fare_total, result.remain) == (13500, 3100, 13400)
    assert not result.is_over()


def test_selected_place_prices_can_exceed_budget(tmp_path):
    db_path = tmp_path / "sample.db"
    initialize_demo_db(db_path)
    selected = [p for p in search_places("부산진구", db_path=db_path) if p.menu in ("국밥", "아메리카노")]
    result = simulate_budget(14000, [place.price for place in selected], [3100])
    assert result.remain == -2600
    assert result.is_over()
