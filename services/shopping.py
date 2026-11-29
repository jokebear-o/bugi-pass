"""STEP 4: 방문 업소(최대 16곳)와 메뉴별 수량/결제액 계산.

화면(Streamlit)에 의존하지 않아 테스트하기 쉽다.
"""
from __future__ import annotations
from dataclasses import dataclass

MAX_STORES = 16
MAX_QUANTITY = 30


@dataclass(frozen=True)
class OrderLine:
    store_id: int
    menu_id: int
    menu_name: str
    unit_price: int
    quantity: int


def add_store(selected_store_ids: list[int], store_id: int) -> list[int]:
    """이미 고른 업소면 그대로 유지. 새 업소는 최대 16곳까지만 추가."""
    if store_id in selected_store_ids:
        return selected_store_ids.copy()
    if len(selected_store_ids) >= MAX_STORES:
        raise ValueError("방문지는 최대 16곳까지 선택할 수 있어요.")
    return [*selected_store_ids, store_id]


def store_subtotals(lines: list[OrderLine]) -> dict[int, int]:
    """가게 ID별 결제액을 합산. 같은 가게 메뉴는 여러 개 주문 가능."""
    result: dict[int, int] = {}
    for line in lines:
        if not isinstance(line.unit_price, int) or line.unit_price < 0:
            raise ValueError("메뉴 가격은 0 이상의 정수여야 합니다.")
        if not isinstance(line.quantity, int) or not 0 <= line.quantity <= MAX_QUANTITY:
            raise ValueError(f"수량은 0~{MAX_QUANTITY} 사이의 정수여야 합니다.")
        result[line.store_id] = result.get(line.store_id, 0) + line.unit_price * line.quantity
    return result
