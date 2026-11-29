from services.plan_summary import build_summary, plan_to_text
import pytest

STORES = [
    {"key":"kakao:1", "name":"동명카페", "address":"부산 A지점"},
    {"key":"kakao:2", "name":"동명카페", "address":"부산 B지점"},
]
ROWS = [{"store_key":"kakao:1", "가게":"동명카페", "메뉴":"아메리카노", "단가":4500,
         "수량":2, "합계":9000, "근거":"사용자 직접 입력"}]


def test_missing_prices_are_not_zero_for_a_completed_plan():
    p = build_summary(STORES, ROWS, budget=30000, fare=3100, reserve=5000)
    assert p.known_spend == 9000
    assert p.provisional_remain == 17900
    assert p.reserve_adjusted_remain == 12900
    assert p.missing_store_names == ("동명카페",)
    assert p.priced_store_count == 1
    assert p.has_unpriced_stores


def test_same_name_different_store_ids_are_not_merged():
    rows = ROWS + [{"store_key":"kakao:2", "가게":"동명카페", "메뉴":"라떼",
                    "단가":5000, "수량":1, "합계":5000, "근거":"사용자 직접 입력"}]
    p = build_summary(STORES, rows, budget=30000, fare=3100)
    assert not p.has_unpriced_stores
    assert p.known_spend == 14000
    assert p.priced_store_count == 2


def test_total_exceeds_budget_if_known_spend_exceeds_it():
    p = build_summary(STORES[:1], ROWS, budget=10000, fare=3100)
    assert p.is_over_budget
    assert p.provisional_remain == -2100


def test_plan_text_marks_unknown_and_fare_source():
    p = build_summary(STORES, ROWS, budget=30000, fare=3100, fare_source="ODsay 조회값")
    text = plan_to_text(p, STORES, ROWS, origin="서면역", route_lines=["서면역 → 카페 / 10분"])
    assert "주문·결제액 미확정" in text
    assert "ODsay 조회값" in text
    assert "서면역 → 카페" in text
    assert "현장 결제액" in text


def test_negative_input_rejected():
    with pytest.raises(ValueError):
        build_summary(STORES, ROWS, budget=10000, fare=-1)


def test_unselected_store_rows_rejected():
    bad_rows = [{**ROWS[0], "store_key":"kakao:999"}]
    with pytest.raises(ValueError):
        build_summary(STORES, bad_rows, budget=10000, fare=0)
