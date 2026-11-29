"""Offline regression coverage for optional AI fields and ODsay mixed modes."""
from pathlib import Path
import json
from datetime import date, time
import pytest
from services.query_parser import validate_llm_fields, QueryParserError
from services.local_ai import parse_request
from services.transit import (Point, Leg, TransitUnavailable, TransitError, ODsayClient,
                              build_itinerary, straight_distance_m, estimated_walk)
from services.planning import combine_costs, build_schedule


def test_empty_optional_keyword_null_from_ollama():
    output={'origin':'서면역','area':'부산진구','categories':['카페'],
            'budget':30000,'max_places':3,'keyword':None}
    parsed=validate_llm_fields(output,['부산진구'],['카페'])
    assert parsed.method=='llm' and parsed.keyword=='' and parsed.budget==30000


def test_non_string_keyword_is_still_rejected():
    with pytest.raises(QueryParserError, match='검색어'):
        validate_llm_fields({'keyword':{'bad':'value'}},[],[])


class Response:
    def raise_for_status(self): return None
    def json(self):return {'message':{'content':json.dumps({
        'origin':'서면역','area':'부산진구','categories':['카페'],
        'budget':30000,'max_places':3,'keyword':None},ensure_ascii=False)}}
class Session:
    def post(self,*args,**kwargs):return Response()

def test_actual_ollama_path_with_null_keyword():
    res=parse_request('서면역에서 카페 3곳, 예산 3만원',['부산진구'],['카페'],session=Session())
    assert res.method=='llm' and res.keyword=='' and res.max_places==3


def test_walk_short_segment_without_odsay_call():
    a=Point('서면역',35.157,129.059,'부산 부산진구')
    b=Point('소품샵',35.1575,129.060,'부산 부산진구')
    class Geo:
        def origin(self,text):return a
        def store(self,name,address):return b
    class Route:
        def leg(self,a,b):raise AssertionError('walk-only short segment must not call ODsay')
    itinerary=build_itinerary('서면역',[('소품샵','부산 부산진구')],'x','x',geo=Geo(),route=Route(),allow_partial=True)
    assert itinerary.legs[0].mode=='walking_estimate'
    assert itinerary.total_fare==0
    assert itinerary.total_minutes>=1
    assert '추정' in itinerary.legs[0].description
    assert itinerary.legs[0].polylines==()


@pytest.mark.parametrize('code', ['3','4','5','6','-98','-99'])
def test_odsay_documented_no_route_codes(code):
    class Http:
        def get(self,*args,**kwargs):
            class R:
                def raise_for_status(self):pass
                def json(self):return {'error':{'code':code,'msg':'not available'}}
            return R()
    a=Point('a',35.15,129.05)
    b=Point('b',35.17,129.07)
    with pytest.raises(TransitUnavailable,match='코드'):
        ODsayClient('x',session=Http(),include_geometry=False).leg(a,b)


def test_unavailable_long_segment_is_not_fake_walk():
    a=Point('origin',35.157,129.059)
    b=Point('shop',35.200,129.091)
    class Geo:
        def origin(self,text):return a
        def store(self,name,address):return b
    class Route:
        def leg(self,a,b):raise TransitUnavailable('no transit')
    result=build_itinerary('origin',[('shop','addr')],'x','y',geo=Geo(),route=Route(),allow_partial=True)
    assert result.unresolved_count==1
    assert result.total_fare is None and result.total_minutes is None
    assert result.confirmed_fare==0
    assert result.legs[0].mode=='unknown'


def test_server_auth_failure_never_converted_to_zero_fare():
    a=Point('a',35.157,129.059)
    b=Point('b',35.180,129.080)
    class Geo:
        def origin(self,x):return a
        def store(self,*args):return b
    class Route:
        def leg(self,a,b):raise TransitError('auth failed')
    result=build_itinerary('a',[('b','x')],'x','y',geo=Geo(),route=Route(),allow_partial=True)
    assert result.legs[0].mode=='unknown'
    assert result.total_fare is None
    with pytest.raises(TransitError):
        build_itinerary('a',[('b','x')],'x','y',geo=Geo(),route=Route())


def test_known_cost_from_partial_leg_preserved_and_ceiling_unknown():
    r=combine_costs([{'name':'무료전시','min':0,'max':0}],fare=None,fare_minimum=3100,reserve=5000)
    assert r.lower==3100
    assert r.upper is None and '교통비' in r.unknown


def test_time_uncertainty_propagates_when_first_leg_missing():
    visits=[{'name':'전시','duration_minutes':30},{'name':'카페','duration_minutes':30}]
    schedule=build_schedule(date(2026,11,28),time(12,0),visits,[None,20])
    assert '이동시간 미확인' in schedule[0].warning
    assert '이후 시각 잠정' in schedule[1].warning


def test_ui_displays_partial_route_and_uses_direct_coords():
    app=(Path(__file__).resolve().parents[1]/'app/main.py').read_text('utf8')
    assert 'allow_partial=True' in app
    assert "p['lat'],p['lon']" in app
    assert 'itinerary.unresolved_count' in app
    assert 'known_partial_fare' in app
