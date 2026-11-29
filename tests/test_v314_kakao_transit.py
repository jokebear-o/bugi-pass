"""v3.14 카카오 대중교통 조회 단위 시험: 외부 API 호출 없음."""
from __future__ import annotations

import pytest
import requests

from services.kakao_transit import (KakaoTransitClient,parse_kakao_transit,
                                     _safe_kakaomap_link,KAKAO_TRANSIT_URL)
from services.transit import (Point,TransitError,TransitUnavailable,
                              build_itinerary,Leg,keys_available)

A=Point('서면역',35.158,129.059)
B=Point('부산시청',35.179,129.075)


def sample():
    return {'status':'OK','properties':{
               'total':1,'landingURL':'https://map.kakao.com/link/by/publictraffic/abc'},
            'routes':[{'properties':{'totalTime':2115,'transfers':1,'fare':{'value':1600}},
                       'steps':[
                        {'properties':{'type':'WALKING'},'path':{'points':[[129.059,35.158],[129.06,35.16]]}},
                        {'properties':{'type':'SUBWAY','vehicles':[{'name':'1호선'}]},
                         'path':{'points':[[129.06,35.16],[129.075,35.179]]}},
                        {'properties':{'type':'BUS','vehicles':[{'name':'1003'}]}}]}]}


def test_seconds_fare_transfers_and_shapes():
    leg=parse_kakao_transit(sample(),A,B)
    assert leg.minutes==36 and leg.fare==1600 and leg.transfers==1
    assert leg.provider=='kakao' and leg.mode=='transit'
    assert '지하철: 1호선' in leg.description and '버스: 1003' in leg.description
    assert len(leg.polylines)==2
    assert leg.polylines[0][0]==(35.158,129.059)
    assert leg.route_url.startswith('https://map.kakao.com/')


def test_no_fabricated_fare_when_range_only():
    body=sample();body['routes'][0]['properties']['fare']={'min':1500,'max':2100}
    leg=parse_kakao_transit(body,A,B)
    assert leg.fare is None and leg.minutes==36
    assert '요금 미확정' in leg.description


def test_equal_min_max_fare_is_safe():
    body=sample();body['routes'][0]['properties']['fare']={'min':1500,'max':1500}
    assert parse_kakao_transit(body,A,B).fare==1500


def test_no_results_are_distinct_from_network_failure():
    with pytest.raises(TransitUnavailable):parse_kakao_transit({'status':'NO_RESULTS'},A,B)
    with pytest.raises(TransitError):parse_kakao_transit({'status':'INVALID_REQUEST'},A,B)
    with pytest.raises(TransitError):parse_kakao_transit({'status':'OK','routes':[{}]},A,B)


def test_only_kakao_map_https_link():
    assert _safe_kakaomap_link('http://map.kakao.com/a') is None
    assert _safe_kakaomap_link('https://evil.com/a') is None
    assert _safe_kakaomap_link('https://map.kakao.com.evil.net/a') is None
    assert _safe_kakaomap_link('https://map.kakao.com/a')=='https://map.kakao.com/a'


class Response:
    status_code=200
    def __init__(self,data):self.data=data
    def raise_for_status(self):return None
    def json(self):return self.data

class Session:
    def __init__(self,data,status=None):self.data=data;self.calls=[];self.status=status
    def get(self,url,**kw):
        self.calls.append((url,kw))
        if self.status==429:
            return type('R',(),{'status_code':429})()
        return Response(self.data)


def test_client_request_schema_and_secret_not_exposed():
    session=Session(sample())
    leg=KakaoTransitClient('secret-xyz',session=session).leg(A,B)
    assert leg.fare==1600
    assert session.calls[0][0]==KAKAO_TRANSIT_URL
    kw=session.calls[0][1]
    assert kw['params']['start_x']==129.059
    assert kw['params']['start_y']==35.158
    assert kw['headers']['Authorization']=='KakaoAK secret-xyz'
    assert 'secret-xyz' not in str(leg)


def test_http429_safe_error():
    session=Session(None,status=429)
    with pytest.raises(TransitError,match='429') as exc:
        KakaoTransitClient('secret-xyz',session=session).leg(A,B)
    assert 'secret-xyz' not in str(exc.value)
    assert len(session.calls)==1


def test_kakao_only_key_availability(monkeypatch):
    monkeypatch.setenv('KAKAO_REST_API_KEY','abc')
    monkeypatch.delenv('ODSAY_API_KEY',raising=False)
    assert keys_available('kakao') is True
    assert keys_available('odsay') is False
    assert keys_available() is False


def test_distinct_route_providers_do_not_reuse_cache():
    class Geo:
        def origin(self,name):return A
        def store(self,name,address):return B
    class Route:
        def __init__(self,fare):self.fare=fare;self.calls=0
        def leg(self,a,b):
            self.calls+=1
            return Leg(a,b,14,self.fare,0,'버스')
    cache={}
    old=Route(1700);new=Route(1500)
    x=build_itinerary('서면역',[('부산시청','부산')],'fake','fake',geo=Geo(),route=old,
                      leg_cache=cache,cache_provider='odsay')
    y=build_itinerary('서면역',[('부산시청','부산')],'fake','fake',geo=Geo(),route=new,
                      leg_cache=cache,cache_provider='kakao')
    assert x.total_fare==1700 and y.total_fare==1500
    assert old.calls==new.calls==1 and len(cache)==2


def test_preflight_defaults_to_no_network(capsys):
    import check_kakao_transit_v314 as diag
    assert diag.main([])==0
    assert '실제 API 호출 없음' in capsys.readouterr().out
