"""STEP6 오프라인 테스트. 실제 카카오/ODsay 네트워크를 호출하지 않는다."""
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from services.transit import (KakaoGeocoder, ODsayClient, TransitError, Point,
    Leg, Itinerary, build_itinerary, keys_available, parse_odsay_path, parse_lane_geometry)
from services.route_map import make_route_map
from services.budget import simulate_budget


class FakeResponse:
    def __init__(self,data,status=None):
        self.data=data
        self.status=status
    def json(self):return self.data
    def raise_for_status(self):
        if self.status:
            from requests.exceptions import HTTPError
            raise HTTPError('401 invalid key')


class FakeSession:
    def __init__(self,responses):
        self.responses=responses
        self.calls=[]
    def get(self,url,**kwargs):
        self.calls.append((url,kwargs))
        return FakeResponse(self.responses.pop(0))


def test_odsay_result_parses_fare_time_transfers_no_fabrication():
    payload={'result':{'path':[{'pathType':3,'info':{'totalTime':34,'payment':1650,'mapObj':'1:0@50:2:0:1'},
       'subPath':[{'trafficType':3},{'trafficType':1,'lane':[{'name':'2호선'}]},
                  {'trafficType':3},{'trafficType':2,'lane':[{'busNo':'1003'}]}]}]}}
    assert parse_odsay_path(payload)==(34,1650,1,'지하철: 2호선 → 버스: 1003','1:0@50:2:0:1')


def test_odsay_missing_fare_is_error():
    with pytest.raises(TransitError,match='요금'):
        parse_odsay_path({'result':{'path':[{'pathType':1,'info':{'totalTime':12}}]}})


def test_odsay_no_route_error():
    with pytest.raises(TransitError,match='경로'):
        parse_odsay_path({'result':{'path':[]}})


def test_route_uses_only_api_returned_fare_and_real_geometry():
    payload={'result':{'path':[{'pathType':1,'info':{'totalTime':20,'payment':1550,'mapObj':'map1'},
                                'subPath':[{'trafficType':1,'lane':[{'name':'1호선'}]}]}]}}
    geo={'result':{'lane':[{'section':[{'graphPos':[{'x':129.06,'y':35.17},
                                                   {'x':129.07,'y':35.18}]}]}]}}
    http=FakeSession([payload,geo])
    client=ODsayClient('testkey',session=http)
    leg=client.leg(Point('a',35.16,129.05),Point('b',35.18,129.07))
    assert (leg.minutes,leg.fare,leg.transfers)==(20,1550,0)
    assert leg.polylines==(((35.17,129.06),(35.18,129.07)),)
    assert len(http.calls)==2
    assert http.calls[0][1]['params']['SX']==129.05
    assert http.calls[1][1]['params']['mapObject']=='map1'
    assert 'testkey' not in str(leg)


def test_geometry_failure_does_not_fabricate_polyline():
    http=FakeSession([{'result':{'path':[{'pathType':2,'info':{'totalTime':11,'payment':1550,'mapObj':'abc'}}]}},
                      {'error':{'code':-1}}])
    leg=ODsayClient('x',session=http).leg(Point('a',35.16,129.05),Point('b',35.18,129.07))
    assert leg.polylines==()


def test_geocoder_address_search_origin_and_public_store_only():
    http=FakeSession([
        {'documents':[{'place_name':'서면역','address_name':'부산 부산진구 부전동 123','x':'129.059','y':'35.157'}]},
        {'documents':[{'address_name':'부산 부산진구 부전동 19','x':'129.063','y':'35.161'}]},
    ])
    geocoder=KakaoGeocoder('my_key',session=http)
    origin=geocoder.origin('서면역')
    store=geocoder.store('테스트 업소','부산 부산진구 부전동 19')
    assert (origin.name,origin.lat,origin.lon)==('서면역',35.157,129.059)
    assert store.lon==129.063
    assert http.calls[0][1]['headers']['Authorization']=='KakaoAK my_key'
    assert '부산' in http.calls[0][1]['params']['query']


def test_geocoder_rejects_mismatched_non_busan_city():
    http=FakeSession([{'documents':[{'address_name':'서울 강남구','x':'127.02','y':'37.51'}]},
                      {'documents':[]}])
    with pytest.raises(TransitError,match='찾지 못했습니다'):
        KakaoGeocoder('k',session=http).origin('서면역')


def test_missing_store_address_rejected():
    http=FakeSession([])
    with pytest.raises(TransitError,match='주소'):
        KakaoGeocoder('k',session=http).store('가상 카페','')
    assert not http.calls


class StubGeo:
    def origin(self,text):return Point(text,35.17,129.07,'부산 서면역')
    def store(self,name,address):
        if name=='가게1':return Point(name,35.18,129.08,address)
        return Point(name,35.19,129.09,address)

class StubRoute:
    def leg(self,start,end):
        return Leg(start,end,13,1550,0,'버스: 88')


def test_itinerary_order_budget_and_map_points():
    data=build_itinerary('서면역',[('가게1','부산 a'),('가게2','부산 b')],
                         'dummy','dummy',geo=StubGeo(),route=StubRoute())
    assert [x.name for x in data.stops]==['서면역','가게1','가게2']
    assert data.total_fare==3100 and data.total_minutes==26
    assert simulate_budget(20000,[9000],[data.total_fare]).remain==7900
    html=make_route_map(data).get_root().render()
    assert '서면역' in html and '가게1' in html and '가게2' in html
    assert 'poly_line' not in html  # 실제 경로 좌표가 없으므로 가짜 직선 금지


def test_visit_limit_and_missing_keys(monkeypatch):
    with pytest.raises(TransitError,match='1~16곳'):
        build_itinerary('서면역',[], '','')
    with pytest.raises(TransitError,match='1~16곳'):
        build_itinerary('서면역',[('a','b')]*17, '','')
    monkeypatch.delenv('ODSAY_API_KEY',raising=False)
    monkeypatch.delenv('KAKAO_REST_API_KEY',raising=False)
    assert keys_available() is False


def test_odsay_api_error_rejected_safely():
    response=FakeSession([{'error':{'code':'AUTH','message':'secret'}}])
    with pytest.raises(TransitError) as e:
        ODsayClient('a',session=response).leg(Point('a',35.16,129.05),Point('b',35.17,129.06))
    assert 'secret' not in str(e.value)


def test_loadlane_graphpos_missing_returns_empty():
    assert parse_lane_geometry({'result':{'lane':[{'section':[{'graphPos':[]}]}]}})==()
