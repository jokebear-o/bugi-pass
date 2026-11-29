"""STEP 4: 최대 3개 업소 / 한 업소 여러 메뉴 / 복수 업종 / 수량/합계 검증."""
import sys
from pathlib import Path
import pytest
sys.path.append(str(Path(__file__).resolve().parents[1]))
from services.places import initialize_demo_db
from services.public_data import import_goodprice_csv
from services.catalog import search_stores, get_store, get_store_menus, store_filters
from services.shopping import OrderLine, add_store, store_subtotals
from services.budget import simulate_budget


def test_demo_stores_and_multiple_menus(tmp_path):
    db = tmp_path / "demo.db"
    initialize_demo_db(db)
    stores = search_stores("demo", db_path=db)
    assert len(stores) == 6   # 메뉴가 10개지만 가게는 6곳!
    ids = {s.name: s.id for s in stores}
    assert len(get_store_menus("demo", ids["연습 카페 B"], db)) == 3
    assert len(get_store_menus("demo", ids["연습 식당 A"], db)) == 2
    assert get_store("demo", ids["연습 식당 A"], db).category == "한식"


def test_multiple_categories_and_menu_keyword(tmp_path):
    db = tmp_path / "demo.db"
    initialize_demo_db(db)
    result = search_stores("demo", categories=["한식", "카페"], district="부산진구", db_path=db)
    assert {s.category for s in result} == {"한식", "카페"}
    assert len(result) == 2
    # 메뉴 이름으로도 가게를 찾지만 가게를 선택하면 모든 메뉴를 볼 수 있음
    result = search_stores("demo", keyword="케이크", db_path=db)
    assert len(result) == 1 and result[0].name == "연습 카페 B"
    assert len(get_store_menus("demo", result[0].id, db)) == 3
    assert "카페" in store_filters("demo", db)[1]


def test_16_stores_limit_counts_stores_not_menus():
    selected = add_store([], 1)
    selected = add_store(selected, 2)
    selected = add_store(selected, 3)
    assert selected == [1, 2, 3]
    assert add_store(selected, 2) == selected
    for n in range(4,17):
        selected=add_store(selected,n)
    with pytest.raises(ValueError, match="최대 16곳"):
        add_store(selected, 17)


def test_quantities_and_budget_calculation():
    lines = [OrderLine(1, 11, "국밥", 9000, 2),
             OrderLine(1, 12, "수육", 12000, 1),
             OrderLine(2, 13, "아메리카노", 4500, 2),
             OrderLine(2, 14, "케이크", 6500, 1)]
    subtotals = store_subtotals(lines)
    assert subtotals == {1: 30000, 2: 15500}
    result = simulate_budget(50000, list(subtotals.values()), [3100])
    assert (result.spend_total, result.fare_total, result.remain) == (45500, 3100, 1400)


def test_zero_quantity_and_invalid_values():
    assert store_subtotals([OrderLine(1, 10, "메뉴", 1000, 0)]) == {1: 0}
    with pytest.raises(ValueError):
        store_subtotals([OrderLine(1, 10, "메뉴", 1000, -1)])
    with pytest.raises(ValueError):
        store_subtotals([OrderLine(1, 10, "메뉴", 1000, 31)])
    with pytest.raises(ValueError):
        store_subtotals([OrderLine(1, 10, "메뉴", -1000, 1)])


def test_public_csv_stores_group_menu_rows(tmp_path):
    db = tmp_path / "public.db"
    raw = ("시도,시군,업종,업소명,주소,메뉴1,가격1,메뉴2,가격2\n"
           "부산광역시,부산진구,한식,연습 가게1,부산광역시 부산진구 가로1,국밥,8000,수육,12000\n"
           "부산광역시,부산진구,카페,연습 가게2,부산광역시 부산진구 나로2,커피,4000,라떼,5000\n"
           "서울특별시,강남구,카페,제외대상,서울특별시,커피,3000,,\n")
    import_goodprice_csv(raw.encode("utf-8-sig"), db)
    stores = search_stores("public", district="부산진구", categories=["한식","카페"], db_path=db)
    assert len(stores) == 2
    assert sum(len(get_store_menus("public", s.id, db)) for s in stores) == 4
    assert len(search_stores("public", keyword="수육", db_path=db)) == 1


def test_invalid_source_rejected(tmp_path):
    with pytest.raises(ValueError):
        search_stores("invalid", db_path=tmp_path / "x.db")
