"""무료 코스 계획 요약: 선택한 가게별 가격 반영 여부와 예상 지출을 구분한다.

주의: 사용자가 입력한 가격과 오래된 공공데이터 가격은 당일 결제가격이 아니다.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Sequence, Mapping, Any


@dataclass(frozen=True)
class PlanSummary:
    budget: int
    known_spend: int
    fare: int
    reserve: int
    known_total: int
    provisional_remain: int
    reserve_adjusted_remain: int
    priced_store_count: int
    total_store_count: int
    missing_store_names: tuple[str, ...]
    fare_source: str

    @property
    def has_unpriced_stores(self) -> bool:
        return bool(self.missing_store_names)

    @property
    def is_over_budget(self) -> bool:
        return self.known_total > self.budget


def build_summary(
    stores: Sequence[Mapping[str, str]],
    rows: Sequence[Mapping[str, Any]],
    *, budget: int, fare: int, reserve: int=0, fare_source: str="직접 입력"
) -> PlanSummary:
    """store_key로 연결한다. 같은 이름의 다른 지점은 하나의 가게로 합치지 않는다."""
    for name, number in (("예산", budget), ("교통비", fare), ("예비비", reserve)):
        if type(number) is not int or number < 0:
            raise ValueError(f"{name}은 0 이상의 정수여야 합니다")
    unique_stores = {s['key']: str(s['name']) for s in stores}
    priced_keys = set()
    known_spend = 0
    for row in rows:
        key = str(row['store_key'])
        qty = int(row['수량'])
        price = int(row['단가'])
        if key not in unique_stores or qty < 1 or price < 0:
            raise ValueError("메뉴 정보와 선택한 가게가 일치하지 않습니다")
        priced_keys.add(key)
        known_spend += qty * price
    missing = tuple(name for key, name in unique_stores.items() if key not in priced_keys)
    known_total=known_spend+fare
    return PlanSummary(
        budget,known_spend,fare,reserve,known_total,budget-known_total,
        budget-known_total-reserve,len(priced_keys),len(unique_stores),missing,fare_source
    )


def plan_to_text(summary: PlanSummary, stores: Sequence[Mapping[str, str]],
                 rows: Sequence[Mapping[str, Any]], *, origin: str="", route_lines: Sequence[str]=()) -> str:
    """가격을 검증했다고 주장하지 않는 다운로드용 일정표."""
    lines=["부기패스 · 부산 외출 코스 계획", "", "출발지: " + (origin or "미입력"), ""]
    for idx, store in enumerate(stores,1):
        lines.append(f"{idx}. {store['name']} ({store.get('address') or '주소 확인 필요'})")
        selected=[r for r in rows if str(r['store_key'])==store['key']]
        if not selected:
            lines.append("   - 주문·결제액 미확정 (금액 미반영)")
        for r in selected:
            lines.append(f"   - {r['메뉴']} {r['수량']}개 × {r['단가']:,}원 = {int(r['수량'])*int(r['단가']):,}원 [{r['근거']}]")
    lines.extend(["", "교통 경로"])
    lines.extend("- "+s for s in route_lines) if route_lines else lines.append("- 경로 조회 없음")
    lines.extend(["", "예산 요약", f"- 보유 예산: {summary.budget:,}원",
                  f"- 입력된 메뉴 결제액: {summary.known_spend:,}원",
                  f"- 교통비: {summary.fare:,}원 ({summary.fare_source})",
                  f"- 사용자 지정 예비비: {summary.reserve:,}원",
                  f"- 입력된 금액 기준 잔액: {summary.provisional_remain:,}원",
                  f"- 예비비 반영 잔액: {summary.reserve_adjusted_remain:,}원"])
    if summary.has_unpriced_stores:
        lines.append("- 주의: 아래 방문지의 주문 비용이 빠진 부분 계산입니다: " + ", ".join(summary.missing_store_names))
    lines.extend(["", "주의: 공공데이터·직접 입력 가격은 현장 결제액을 보장하지 않습니다.",
                  "상호·영업 여부·교통요금·메뉴를 방문 전에 확인하세요."])
    return "\n".join(lines)+"\n"
