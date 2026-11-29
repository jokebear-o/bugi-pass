"""FR-002 사용처 검색: SQLite 연습 데이터의 초기화와 필터를 검증한다."""
import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parents[1]))
from services.places import initialize_demo_db, search_places


def test_create_and_search(tmp_path):
    path = tmp_path / "demo.db"
    initialize_demo_db(path)
    assert len(search_places(db_path=path)) == 10
    assert len(search_places("부산진구", db_path=path)) == 5
    assert len(search_places(category="카페", db_path=path)) == 5
    assert len(search_places("사하구", "분식", path)) == 2
    assert len(search_places("사하구", "한식", path)) == 0


def test_initialization_is_repeatable(tmp_path):
    path = tmp_path / "demo.db"
    initialize_demo_db(path)
    initialize_demo_db(path)
    assert len(search_places(db_path=path)) == 10
