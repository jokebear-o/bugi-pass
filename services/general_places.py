"""카카오 장소 검색 결과. 일반 업소의 가격은 제공되지 않으므로 생성하지 않는다.

Non-designated status cannot be assumed simply from absent matches.
"""
from __future__ import annotations
from dataclasses import dataclass
import re
from typing import Any, Sequence
import requests

KAKAO_URL = "https://dapi.kakao.com/v2/local/search/keyword.json"


class GeneralPlaceError(ValueError):
    pass


@dataclass(frozen=True)
class GeneralPlace:
    key: str
    name: str
    category: str
    district: str
    address: str
    map_url: str
    lat: float | None = None
    lon: float | None = None


def _district(address: str) -> str:
    match = re.search(r"(부산진구|[가-힣]+구|기장군)", address)
    return match.group(1) if match else "기타"


# 카카오 API는 특정 한국어 검색어에 따른 '일부 후보'를 돌려준다.
# 예: '편집숍' 한 단어가 0건이어도 '셀렉트샵'·'라이프스타일 편집샵'에는 결과가 있을 수 있다.
# 여러 표현을 검색하고 ID로 중복 제거한다. 검색 결과를 가공해 가상의 가게를 만들지 않는다.
CATEGORY_ALIASES: dict[str, tuple[str, ...]] = {
    '문구점': ('문구점', '디자인 문구', '팬시문구', '문방구', '문구 소품'),
    '편집숍': ('편집샵', '라이프스타일 편집샵', '셀렉트샵', '디자인 편집샵', '패션 편집샵'),
    '편집샵': ('편집샵', '라이프스타일 편집샵', '셀렉트샵', '디자인 편집샵', '패션 편집샵'),
    '소품샵': ('소품샵', '인테리어 소품샵', '리빙 소품', '핸드메이드 소품'),
    '독립서점': ('독립서점', '책방', '동네책방'),
    '팝업스토어': ('팝업스토어', '팝업 매장'),
    '관광지': ('관광지', '관광명소'),
}
MAX_KAKAO_QUERIES = 18  # 다중 선택 시 검색 지연·일일 API 쿼터 폭증 방지


def make_kakao_queries(district: str, categories: Sequence[str], keyword: str) -> list[str]:
    where = '부산' + (' ' + district if district and district != '전체' else '')
    term = keyword.strip()
    selected = list(dict.fromkeys(str(c).strip() for c in categories if str(c).strip()))
    if not selected:
        if term:
            return [f'{where} {term}']
        return [f'{where} 음식점', f'{where} 카페']

    # 첫 번째 검색어는 모든 선택 카테고리를 한 번씩 다룬 뒤, 두 번째·세 번째
    # 동의어 검색으로 확장한다. 조용히 앞의 4개만 조회하는 동작은 하지 않는다.
    aliases = [CATEGORY_ALIASES.get(c, (c,)) for c in selected]
    queries: list[str] = []
    seen: set[str] = set()
    for level in range(max(map(len, aliases))):
        for options in aliases:
            if level >= len(options):
                continue
            query = ' '.join(t for t in (where, options[level], term) if t)
            if query in seen:
                continue
            seen.add(query)
            queries.append(query)
            if len(queries) >= MAX_KAKAO_QUERIES:
                return queries
    return queries


def _interleave_unique(groups: Sequence[Sequence[GeneralPlace]]) -> list[GeneralPlace]:
    """검색어 하나의 상위 결과가 페이지 전체를 차지하지 않도록 번갈아 노출."""
    from itertools import zip_longest
    unique: dict[str, GeneralPlace] = {}
    for group in zip_longest(*groups):
        for place in group:
            if place is not None:
                unique.setdefault(place.key, place)
    return list(unique.values())


def search_general_places(
    api_key: str,
    *,
    district: str = "전체",
    categories: Sequence[str] = (),
    keyword: str = "",
    session: Any = requests,
) -> list[GeneralPlace]:
    if not api_key.strip():
        raise GeneralPlaceError("KAKAO_REST_API_KEY가 없습니다. .env 파일을 확인해 주세요.")
    queries = make_kakao_queries(district, categories, keyword)
    per_query: list[list[GeneralPlace]] = []
    # 선택 분야가 많을 때는 분야 다양성을 우선: 각 검색어의 첫 페이지만 조회.
    # 적은 분야는 결과 풍부함을 위해 2페이지까지 조회한다.
    pages = (1, 2) if len(queries) <= 6 else (1,)
    for query in queries:
        matches: list[GeneralPlace] = []
        for page in pages:  # 카카오 전체 업소 DB가 아닌 조회 가능한 일부 후보
            try:
                response = session.get(
                    KAKAO_URL,
                    headers={'Authorization': 'KakaoAK ' + api_key.strip()},
                    params={'query': query, 'page': page, 'size': 15},
                    timeout=10,
                )
                response.raise_for_status()
                payload = response.json()
            except (requests.RequestException, ValueError):
                raise GeneralPlaceError('카카오 일반 업소 검색에 실패했습니다. 키 권한/이용 한도를 확인하세요.') from None
            documents = payload.get('documents') if isinstance(payload, dict) else None
            if not isinstance(documents, list):
                raise GeneralPlaceError('카카오 검색 결과 형식이 올바르지 않습니다.')
            for item in documents:
                if not isinstance(item, dict):
                    continue
                address = (item.get('road_address_name') or item.get('address_name') or '').strip()
                if not address.startswith(('부산', '부산광역시')):
                    continue
                actual_district = _district(address)
                if district != '전체' and actual_district != district:
                    continue
                identity = str(item.get('id') or '').strip()
                name = str(item.get('place_name') or '').strip()
                if not identity or not name:
                    continue
                category = str(item.get('category_name') or '').split(' > ')[-1]
                try:
                    lat = float(item['y']) if item.get('y') else None
                    lon = float(item['x']) if item.get('x') else None
                except (ValueError, TypeError):
                    lat = lon = None
                matches.append(GeneralPlace(
                    'k:' + identity, name, category, actual_district,
                    address, str(item.get('place_url') or ''), lat, lon,
                ))
            if payload.get('meta', {}).get('is_end', True):
                break
        per_query.append(matches)
    return _interleave_unique(per_query)


def _norm(s: str) -> str:
    return re.sub(r"[\s()·\-.]", "", s or "").lower()


def confirmed_duplicate(general: GeneralPlace, official: Sequence) -> bool:
    """Avoid displaying obviously duplicated same-name, same-district official stores.

    Two distinct businesses with same name in same district must not be merged unless
    addresses also match sufficiently. Never infer unregistered status from nonmatch.
    """
    for store in official:
        if _norm(store.name) != _norm(general.name) or store.district != general.district:
            continue
        a, b = _norm(store.address), _norm(general.address)
        if a and b and (a in b or b in a):
            return True
    return False
