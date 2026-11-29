"""STEP11 검증: 실사용 API 호출 없이 응답 구조/예산/16곳/로컬 LLM 인터페이스 확인."""
from datetime import date,time
from xml.etree import ElementTree as ET
import json
import pytest
from services.culture import (parse_busan_exhibits,parse_kopis_list,parse_tour_festivals,
                              fetch_busan_exhibits,fetch_kopis,fetch_kopis_detail,parse_ticket_prices,
                              CultureError,active_on)
from services.local_ai import parse_request,explain_course,AIError,available_models
from services.planning import combine_costs,build_schedule,MAX_VISITS
from services.query_parser import parse_demo
from services.transit import build_itinerary,TransitError,Point,Leg
from services.shopping import add_store

TODAY=date(2026,11,21)

def test_official_exhibit_fields_pay_at_and_dates():
    root=ET.fromstring('''<response><body><items>
      <item><res_no>1</res_no><title>전시 A</title><op_st_dt>2026-11-01</op_st_dt><op_ed_dt>2026-12-01</op_ed_dt><place_nm>전시장 A</place_nm><pay_at>N</pay_at></item>
      <item><res_no>2</res_no><title>전시 B</title><op_st_dt>2026-11-01</op_st_dt><op_ed_dt>2026-12-01</op_ed_dt><place_nm>전시장 B</place_nm><pay_at>Y</pay_at></item>
      <item><res_no>3</res_no><title>종료된 전시</title><op_st_dt>2026-01-01</op_st_dt><op_ed_dt>2026-01-02</op_ed_dt><place_nm>C</place_nm><pay_at>N</pay_at></item>
    </items></body></response>''')
    data=parse_busan_exhibits(root,TODAY)
    assert [r.key for r in data]==['exhibit:1','exhibit:2']
    assert [r.cost_status for r in data]==['free','paid_unknown']
    assert data[0].address==''  # 장소명 ≠ 상세 주소


def test_kopis_list_busan_only_and_period():
    root=ET.fromstring('''<dbs>
    <db><mt20id>PF123</mt20id><prfnm>부산 공연</prfnm><fcltynm>부산문화회관</fcltynm><prfpdfrom>2026.11.20</prfpdfrom><prfpdto>2026.12.01</prfpdto><area>부산광역시</area><genrenm>뮤지컬</genrenm></db>
    <db><mt20id>PF124</mt20id><prfnm>서울 공연</prfnm><fcltynm>예술의전당</fcltynm><prfpdfrom>2026.11.20</prfpdfrom><prfpdto>2026.12.01</prfpdto><area>서울특별시</area></db>
    </dbs>''')
    result=parse_kopis_list(root,TODAY)
    assert len(result)==1 and result[0].key=='kopis:PF123'
    assert result[0].cost_status=='unknown'


def test_tour_rejects_non_busan_and_missing_dates():
    payload={'response':{'body':{'items':{'item':[
        {'contentid':'55','title':'체험 축제','addr1':'부산광역시 수영구','eventstartdate':'20261101','eventenddate':'20261130'},
        {'contentid':'56','title':'서울 축제','addr1':'서울특별시','eventstartdate':'20261101','eventenddate':'20261130'},
        {'contentid':'57','title':'날짜 없음','addr1':'부산광역시','eventstartdate':'','eventenddate':''},
    ]}}}}
    result=parse_tour_festivals(payload,TODAY)
    assert len(result)==1 and result[0].category=='축제·체험'


class R:
    def __init__(self,content): self.content=content
    def raise_for_status(self): return None

class StubGet:
    def __init__(self,parts): self.parts=list(parts);self.calls=[]
    def get(self,url,**kwargs):
        self.calls.append((url,kwargs))
        return R(self.parts.pop(0))


def test_exhibit_fetch_official_parameters():
    xml=b'<response><body><totalCount>1</totalCount><items><item><title>A</title><res_no>1</res_no><op_st_dt>20261101</op_st_dt><op_ed_dt>20261201</op_ed_dt><place_nm>venue</place_nm></item></items></body></response>'
    sess=StubGet([xml])
    assert len(fetch_busan_exhibits('key',TODAY,session=sess))==1
    assert sess.calls[0][1]['params']['ServiceKey']=='key'


def test_kopis_fetch_uses_busan_region_code():
    sess=StubGet([b'<dbs></dbs>'])
    assert fetch_kopis('key',TODAY,session=sess)==[]
    assert sess.calls[0][1]['params']['signgucode']=='26'
    assert sess.calls[0][1]['params']['stdate']=='20261121'


def test_kopis_detail_official_link_only():
    xml=b'''<dbs><db><dtguidance>Sat 19:00</dtguidance><pcseguidance>10000 won</pcseguidance><relates>
     <relate><relatenm>Official</relatenm><relateurl>https://tickets.example.com/event</relateurl></relate>
     <relate><relatenm>Bad</relatenm><relateurl>javascript:alert(1)</relateurl></relate>
     </relates></db></dbs>'''
    detail=fetch_kopis_detail('key','PF100',session=StubGet([xml]))
    assert detail['time']=='Sat 19:00'
    assert detail['links']==[{'name':'Official','url':'https://tickets.example.com/event'}]


def test_budget_range_unverified_not_free():
    prices=[{'name':'전시 무료','min':0,'max':0},
            {'name':'국밥','min':10000,'max':15000},
            {'name':'소품샵','min':None,'max':None}]
    result=combine_costs(prices,fare=3200,reserve=5000)
    assert result.lower==13200
    assert result.upper is None
    assert result.unknown==('소품샵',)
    assert result.budget_status(100000)=='uncertain'
    confirmed=combine_costs(prices[:2],fare=3200,reserve=5000)
    assert confirmed.upper_with_reserve==23200
    assert confirmed.budget_status(20000)=='risk'
    assert confirmed.budget_status(25000)=='within'


def test_budget_missing_fare_not_auto_zero():
    result=combine_costs([{'name':'무료 행사','min':0,'max':0}],fare=None)
    assert result.unknown==('교통비',) and result.upper is None


def test_schedule_fixed_start_warning_and_overnight():
    a=build_schedule(TODAY,time(18,0),[
        {'name':'전시','duration_minutes':90},
        {'name':'공연','fixed_start':'19:00','duration_minutes':140}],
        [0,20])
    assert '늦게' in a[1].warning
    assert a[1].arrival.strftime('%H:%M')=='19:50'


def test_sixteen_stops_not_seventeen():
    visits=[{'name':str(i),'duration_minutes':10} for i in range(16)]
    assert len(build_schedule(TODAY,time(9,0),visits,[5]*16))==16
    with pytest.raises(ValueError): build_schedule(TODAY,time(9,0),visits+[{}])
    chosen=[]
    for i in range(16): chosen=add_store(chosen,i)
    with pytest.raises(ValueError): add_store(chosen,16)


def test_rule_parser_recognizes_16_stops():
    result=parse_demo('부산에서 16곳 돌아볼래', ['부산진구'],['카페'])
    assert result.max_places==16


class Resp:
    def __init__(self,payload):self.payload=payload
    def raise_for_status(self):pass
    def json(self):return self.payload
class SessionAI:
    def __init__(self,reply):self.reply=reply;self.calls=[]
    def post(self,url,**kwargs):
        self.calls.append((url,kwargs))
        return Resp({'message':{'content':json.dumps(self.reply,ensure_ascii=False)}})
    def get(self,*args,**kwargs):return Resp({'models':[{'name':'qwen2.5:3b'}]})


def test_ollama_live_json_parser_mock():
    ai=SessionAI({'origin':'서면역','area':'부산진구','categories':['카페'],
                  'budget':30000,'max_places':12,'keyword':''})
    r=parse_request('서면역에서 12곳', ['부산진구'],['카페'],session=ai)
    assert r.method=='llm' and r.max_places==12
    assert ai.calls[0][0].endswith('/api/chat')
    assert ai.calls[0][1]['json']['format']=='json'
    assert available_models(session=ai)==['qwen2.5:3b']


def test_ollama_explain_mock_and_no_ssrf():
    ai=SessionAI({'explanation':'입력된 가게에 근거해 코스를 안내합니다.'})
    assert '근거' in explain_course([{'name':'카페','source':'카카오'}],session=ai)
    with pytest.raises(AIError):parse_request('가게 찾아줘',[],[],session=ai,base_url='http://8.8.8.8:11434')


def test_transit_session_leg_cache_reused():
    class Geo:
        def origin(self,x):return Point(x,35.1,129.0,'부산')
        def store(self,name,address):return Point(name,35.1+int(name)/100,129.0,'부산')
    class Route:
        def __init__(self):self.calls=0
        def leg(self,a,b):
            self.calls+=1
            return Leg(a,b,20,1550,0,'버스')
    cache={}; r=Route()
    pairs=[(str(i),'부산') for i in range(1,17)]
    one=build_itinerary('서면역',pairs,'x','y',geo=Geo(),route=r,leg_cache=cache)
    two=build_itinerary('서면역',pairs,'x','y',geo=Geo(),route=r,leg_cache=cache)
    assert len(one.legs)==16 and len(two.legs)==16 and r.calls==16


def test_official_kopis_ticket_range_no_guessed_price():
    assert parse_ticket_prices('VIP석 150,000원, R석 120,000원, S석 80,000원')==(80000,150000)
    assert parse_ticket_prices('전석 무료')==(0,0)
    assert parse_ticket_prices('현장 문의') is None
    assert parse_ticket_prices('성인 무료, 아동 20,000원')==(20000,20000)  # 혼합 무료를 임의 하한 0으로 처리하지 않음


def test_point_cache_for_reordered_stops():
    class Geo:
        def __init__(self):self.calls=0
        def origin(self,x):
            self.calls+=1;return Point(x,35.1,129,'busan')
        def store(self,name,address):
            self.calls+=1
            return Point(name,35.2 if name=='1' else 35.3,129,'busan')
    class Route:
        def __init__(self):self.calls=0
        def leg(self,a,b):self.calls+=1;return Leg(a,b,1,100,0,'bus')
    geo=Geo();route=Route();p={};cache={}
    build_itinerary('start',[('1','addr1'),('2','addr2')],'x','x',geo=geo,route=route,point_cache=p,leg_cache=cache)
    build_itinerary('start',[('2','addr2'),('1','addr1')],'x','x',geo=geo,route=route,point_cache=p,leg_cache=cache)
    assert geo.calls==3  # 출발지+2곳은 재조회 없음
    assert route.calls==4 # 이전 두 구간 + 순서 변경으로 새로 생긴 두 구간


def test_tour_fetch_includes_event_started_before_selected_day():
    from services.culture import fetch_tour
    from datetime import timedelta
    class ResponseFestival:
        def raise_for_status(self): pass
        def json(self):
            return {'response': {'header': {'resultCode': '0000'}, 'body': {'totalCount': 2, 'items': {'item': [
                {'contentid': '70', 'title': '부산 장기 축제', 'addr1': '부산광역시 해운대구',
                 'eventstartdate': (TODAY-timedelta(days=50)).strftime('%Y%m%d'),
                 'eventenddate': (TODAY+timedelta(days=7)).strftime('%Y%m%d')},
                {'contentid': '71', 'title': '지난 축제', 'addr1': '부산광역시',
                 'eventstartdate': '20260101','eventenddate': '20260102'}
            ]}}}}
    class SessionFestival:
        def __init__(self): self.calls=[]
        def get(self,url,**kwargs):
            self.calls.append(kwargs['params'])
            return ResponseFestival()
    sess=SessionFestival()
    stats={}
    results=fetch_tour('key',TODAY,session=sess,stats=stats)
    assert len(results)==1 and results[0].title=='부산 장기 축제'
    assert sess.calls[0]['eventStartDate'] < TODAY.strftime('%Y%m%d')
    assert sess.calls[0]['eventEndDate'] > TODAY.strftime('%Y%m%d')
    assert sess.calls[0]['lDongRegnCd']=='26'
    assert 'areaCode' not in sess.calls[0]
    assert stats['received']==2 and stats['matched']==1


def test_exhibit_statistics_identify_stale_source():
    xml=b'<response><body><totalCount>1</totalCount><items><item><title>A</title><res_no>1</res_no><op_st_dt>20200101</op_st_dt><op_ed_dt>20201231</op_ed_dt><place_nm>venue</place_nm></item></items></body></response>'
    stats={}
    results=fetch_busan_exhibits('key',TODAY,session=StubGet([xml]),stats=stats)
    assert not results
    assert stats=={'received':1,'matched':0,'earliest':'2020-01-01','latest':'2020-12-31', 'total_count':1, 'sample_capped':False}


def test_culture_http_error_is_distinguished_from_xml_parsing():
    from services.culture import _get_xml
    import requests
    class HttpSession:
        def get(self,*args,**kwargs):
            r=requests.Response()
            r.status_code=400
            r._content=b'bad request'
            r.url='https://example.org/no-secret'
            return r
    with pytest.raises(CultureError,match='HTTP 400'):
        _get_xml(HttpSession(),'https://example.org',{'service':'secret'})
