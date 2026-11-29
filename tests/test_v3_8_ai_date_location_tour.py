from datetime import date
from services.query_parser import extract_schedule_hints, infer_activity_area, normalize_query_keyword
from services.culture import fetch_tour_detail


def test_schedule_hints_exact_day_time_people():
    result=extract_schedule_hints('26일 13시에 하단역 출발. 2명, 6만원',today=date(2026,11,22))
    assert result=={'visit_date':'2026-11-26','departure_time':'13:00','people':2}


def test_am_pm_and_date_rollover():
    result=extract_schedule_hints('12월 1일 오후 1시 30분에 3명',today=date(2026,11,22))
    assert result['visit_date']=='2026-12-01'
    assert result['departure_time']=='13:30'
    assert result['people']==3
    assert extract_schedule_hints('오전 10시',today=date(2026,11,22))['departure_time']=='10:00'


def test_activity_region_is_not_departure():
    text='26일 13시에 하단역에서 출발하고 서면역 근처에서 점심 먹고 카페'
    assert infer_activity_area(text,['사하구','부산진구'])=='부산진구'


def test_multi_activity_not_forwarded_to_kakao_keyword():
    assert normalize_query_keyword('점심 먹고 팝업스토어 구경 카페',['음식점','카페','팝업스토어'])==''
    assert normalize_query_keyword('모모스커피',['카페'])=='모모스커피'

class _FakeResult:
    def __init__(self, data):self.data=data
    def raise_for_status(self):return None
    def json(self):return self.data

class _FakeSession:
    def __init__(self):self.calls=[]
    def get(self,url,params=None,timeout=None):
        self.calls.append((url,params))
        fields={'overview':'<p>크리스마스 축제</p>','homepage':'<a href="https://example.org/fest">공식 홈페이지</a>'} if 'Common' in url else {'playtime':'11:00-20:00','usetimefestival':'무료','bookingplace':'https://example.org/book'}
        return _FakeResult({'response':{'header':{'resultCode':'0000'},'body':{'items':{'item':[fields]}}}})

def test_tour_detail_field_and_booking_links():
    sess=_FakeSession()
    d=fetch_tour_detail('test','1234567',session=sess)
    assert d['overview']=='크리스마스 축제'
    assert d['usetime']=='무료'
    assert len(d['links'])==2
    assert all(x['params']['contentTypeId']=='15' for x in [{'params':args[1]} for args in sess.calls])
