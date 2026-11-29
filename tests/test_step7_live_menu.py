import pytest
from services.live_menu import parse_live_menu_response, LiveMenuError, search_live_menus
from services.general_places import make_kakao_queries, search_general_places, GeneralPlaceError


def fake_ai_response(items, sources):
    import json
    return {'output': [
        {'type':'web_search_call','action':{'sources':[{'url':u} for u in sources]}},
        {'type':'message','content':[{'type':'output_text','text':json.dumps({'menus':items},ensure_ascii=False)}]},
    ]}


def test_live_search_accepts_price_with_tool_source():
    url='https://example.com/store/menu'
    data=fake_ai_response([{'name':'아메리카노','price':4500,'source_url':url,
                            'source_title':'공식 메뉴','observed_date':'2026-11-01'}],[url])
    result=parse_live_menu_response(data,searched_at='2026-11-20T00:00:00Z')
    assert len(result.menus)==1
    assert result.menus[0].name=='아메리카노'
    assert result.menus[0].price==4500


def test_live_search_drops_menu_with_no_matching_url():
    data=fake_ai_response([{'name':'라떼','price':5000,'source_url':'https://unknown.test/menu'}],
                          ['https://example.com/store'])
    assert not parse_live_menu_response(data).menus


def test_live_search_drops_invalid_price_and_non_public_url():
    data=fake_ai_response([{'name':'없는메뉴','price':-1200,'source_url':'https://example.com/a'},
                           {'name':'내부주소','price':3500,'source_url':'http://localhost/menu'},
                           {'name':'빈 메뉴','price':True,'source_url':'https://example.com/a'}],
                          ['https://example.com/a'])
    assert not parse_live_menu_response(data).menus


def test_live_search_fails_without_tool_sources():
    data=fake_ai_response([{'name':'메뉴','price':3500,'source_url':'https://example.com/a'}],[])
    with pytest.raises(LiveMenuError): parse_live_menu_response(data)


def test_no_key_prevents_external_call():
    class NoHttp:
        def post(self,*a,**k): raise AssertionError('called')
    with pytest.raises(LiveMenuError): search_live_menus('업소','부산시 해운대구 주소','',session=NoHttp())


def test_live_search_posts_tool_choice_and_sanitizes_response():
    class FakeResponse:
        def raise_for_status(self): pass
        def json(self):
            return fake_ai_response([{'name':'국밥','price':9000,'source_url':'https://example.com/menu',
                                      'source_title':'메뉴'}],['https://example.com/menu'])
    class FakeHttp:
        def post(self,url,headers,json,timeout):
            assert url.startswith('https://api.openai.com/')
            assert json['tools'][0]['type']=='web_search'
            assert json['tool_choice']=='required'
            assert json['store'] is False
            return FakeResponse()
    assert len(search_live_menus('부기식당','부산진구 서면로 22','test',session=FakeHttp()).menus)==1


def test_kakao_default_queries_include_restaurant_and_cafe():
    assert make_kakao_queries('전체', [], '') == ['부산 음식점', '부산 카페']
    assert make_kakao_queries('부산진구', [], '') == ['부산 부산진구 음식점', '부산 부산진구 카페']
    assert make_kakao_queries('부산진구', ['카페'], '') == ['부산 부산진구 카페']


def test_kakao_general_places_auto_query_yields_results():
    class Resp:
        def raise_for_status(self): pass
        def json(self):
            return {'documents':[{'id':'rest1','place_name':'식당 예시','road_address_name':'부산 부산진구 전포대로 10',
                                  'category_name':'음식점 > 한식','place_url':'https://place.map.kakao.com/1'}],
                    'meta':{'is_end':True}}
    class FakeHttp:
        def __init__(self): self.queries=[]
        def get(self,*args,**kwargs):
            self.queries.append(kwargs['params']['query'])
            return Resp()
    http=FakeHttp()
    results=search_general_places('key',session=http)
    assert len(results)==1  # 서로 다른 검색에서 같은 가게 중복 제외
    assert http.queries==['부산 음식점','부산 카페']


def test_kakao_search_rejects_non_busan_places():
    class Resp:
        def raise_for_status(self): pass
        def json(self):
            return {'documents':[{'id':'a','place_name':'서면점','road_address_name':'부산 부산진구 서면로 1','category_name':'카페', 'place_url':'https://place.map.kakao.com/a'},
                                 {'id':'b','place_name':'서울점','road_address_name':'서울 강남구 1','category_name':'카페'}],
                    'meta':{'is_end':True}}
    class FakeHttp:
        def get(self,*args,**kwargs): return Resp()
    res=search_general_places('key', district='부산진구',categories=['카페'],session=FakeHttp())
    assert len(res)==1 and res[0].name=='서면점'
