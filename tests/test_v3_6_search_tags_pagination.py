"""v3.6: 관심 분야 다중태그, 편집샵·문구점 검색 확장, 페이지 하단 내비게이션."""
from pathlib import Path
from services.general_places import make_kakao_queries, search_general_places, MAX_KAKAO_QUERIES
from services.pagination import page_numbers, clamp_page


def test_niche_search_expands_vocabulary():
    stationery = make_kakao_queries('전체', ['문구점'], '')
    select_shop = make_kakao_queries('전체', ['편집숍'], '')
    assert len(stationery) >= 4 and '부산 디자인 문구' in stationery
    assert len(select_shop) >= 4 and '부산 셀렉트샵' in select_shop
    assert '부산 편집샵' in select_shop
    assert '부산 소품샵' in make_kakao_queries('전체', ['소품샵'], '')


def test_multi_tag_does_not_silently_drop_after_four_categories():
    tags = ['문구점', '편집숍', '소품샵', '독립서점', '카페', '베이커리', '한식']
    queries = make_kakao_queries('해운대구', tags, '')
    assert all(any(f'부산 해운대구 {term}' in query for query in queries)
               for term in ['문구점','편집샵','소품샵','독립서점','카페','베이커리','한식'])
    assert len(queries) <= MAX_KAKAO_QUERIES
    assert len(queries) == len(set(queries))


def test_niche_results_are_real_api_results_deduped_and_interleaved():
    class FakeResponse:
        def __init__(self, docs):
            self.docs=docs
        def raise_for_status(self): pass
        def json(self):return {'documents':self.docs,'meta':{'is_end': True}}

    class Http:
        def get(self, url, headers, params, timeout):
            query=params['query']
            if query.endswith('문구점'):
                docs=[{'id':'same','place_name':'아트박스 예시','road_address_name':'부산 해운대구 A로 1',
                       'category_name':'문구점', 'place_url':'https://place.map.kakao.com/1'}]
            elif '디자인 문구' in query:
                docs=[{'id':'shop2','place_name':'개인문구 예시','road_address_name':'부산 해운대구 A로 2',
                       'category_name':'문구점', 'place_url':'https://place.map.kakao.com/2'}]
            else:
                docs=[{'id':'same','place_name':'아트박스 예시','road_address_name':'부산 해운대구 A로 1',
                       'category_name':'문구점', 'place_url':'https://place.map.kakao.com/1'}]
            return FakeResponse(docs)
    data=search_general_places('key',categories=['문구점'],district='해운대구',session=Http())
    assert [d.name for d in data]==['아트박스 예시','개인문구 예시']


def test_pagination_first_middle_last_and_small():
    assert page_numbers(1,1)==[1]
    assert page_numbers(5,1)==[1,2,3,4,5]
    assert page_numbers(20,1)==[1,2,3,4,5,'…',20]
    assert page_numbers(20,10)==[1,'…',8,9,10,11,12,'…',20]
    assert page_numbers(20,20)==[1,'…',16,17,18,19,20]
    assert clamp_page(-4,20)==1
    assert clamp_page(28,20)==20


def test_ui_uses_tag_pills_and_footer_paging_without_top_dropdown():
    main=(Path(__file__).resolve().parents[1]/'app/main.py').read_text('utf8')
    assert "st.pills('관심 분야 · 여러 개 선택'" in main
    assert "selection_mode='multi'" in main
    assert "st.selectbox('목록 페이지'" not in main
    assert "st.selectbox('문화행사 페이지'" not in main
    assert main.index("for p in candidates[(page-1)*per_page:page*per_page]") < main.index("show_page_buttons(total_pages,page,'places_page','places')")
    assert main.index("for ev in events[(event_page-1)*event_page_size:event_page*event_page_size]") < main.index("show_page_buttons(event_pages,event_page,'events_page','events')")
