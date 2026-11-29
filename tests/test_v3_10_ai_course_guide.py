"""v3.10 course guide: grounded text + local Ollama editorial selection + source integration."""
import re
from datetime import date,time
from pathlib import Path
from services.ai_course_guide_v310 import Stop, GuideContext, make_brief, render_guide, build_app_guide
from services.planning import build_schedule
from services.transit import Point,Leg,Itinerary


STOPS = [
 {'name':'흰여울 해안터널','category':'관광지','arrival':'11:33','stay_minutes':60},
 {'name':'할매김밥','category':'음식점','price_won':9000,'price_verified':False},
 {'name':'여울책장','category':'북카페','stay_minutes':45},
]


def test_order_and_markdown_sections():
 text,used=render_guide(STOPS, GuideContext(origin='서면역'))
 assert not used
 assert text.index('01. 흰여울')<text.index('02. 할매김밥')<text.index('03. 여울책장')
 assert '비용·이동 확인' in text and '예상 도착 11:33' in text
 assert '산책 → 식사 → 카페' in text


def test_unverified_price_and_hype_not_invented():
 text,_=render_guide(STOPS)
 assert '9,000원' not in text
 assert '무료' not in text and '인기' not in text and 'SNS' not in text
 assert '카카오 로컬에서 확인한 정보야' not in text


def test_price_verified_only():
 text,_=render_guide([dict(STOPS[1],price_verified=True,price_label='공식 가격')])
 assert '9,000원' in text and '공식 가격' in text


def test_more_than_sixteen_fails():
 import pytest
 with pytest.raises(ValueError):make_brief([{'name':str(i)} for i in range(17)])
 assert len(make_brief([{'name':str(i)} for i in range(16)])['stops'])==16


def test_local_only_ollama_and_safe_fallback():
 def bad(*a,**k):raise AssertionError('should not call remote endpoint')
 text,used=render_guide(STOPS,use_ai=True,ollama_url='https://example.com',post=bad)
 assert not used and '흰여울' in text


def test_invalid_model_reply_falls_back_without_hallucination():
 class Resp:
  def raise_for_status(self):pass
  def json(self):return {'message': {'content':'{"headline":"SNS 인기! 9,000원","intro":"무료"}'}}
 text,used=render_guide(STOPS,use_ai=True,post=lambda *a,**k:Resp())
 assert not used and 'SNS 인기' not in text and '무료' not in text


def test_valid_ai_selects_only_whitelisted_copy():
 class Resp:
  def raise_for_status(self):pass
  def json(self):return {'message': {'content':'{"headline_index":1,"intro_index":2}'}}
 calls=[]
 def call(url,**kwargs):calls.append((url,kwargs));return Resp()
 text,used=render_guide(STOPS,use_ai=True,post=call)
 assert used and '부산 3곳 방문 코스' in text
 assert '확인할 부분' not in text # selected intro 2, not 1
 assert '장소별 일정과 미확정 정보' in text
 assert calls[0][0].startswith('http://127.0.0.1:11434/api/chat')
 assert calls[0][1]['json']['format']=='json'
 assert '할매김밥' in text and '9,000원' not in text


def test_invalid_index_does_not_claim_ai_success():
 class Resp:
  def raise_for_status(self):pass
  def json(self):return {'message': {'content':'{"headline_index":99,"intro_index":0}'}}
 text,used=render_guide(STOPS,use_ai=True,post=lambda *a,**k:Resp())
 assert not used and '흰여울 해안터널부터 여울책장까지' in text


def test_markdown_and_html_sanitized():
 text,_=render_guide([{'name':'<b>가게</b> **특가** [링크](javascript:alert(1))','category':'카페'}])
 assert '[링크](javascript:alert(1))' not in text  # Markdown markup is escaped
 assert '\\[' in text


def test_unknown_costs_not_presented_as_free():
 text,_=render_guide(STOPS,GuideContext(confirmed_total_won=0,upper_cost_won=None,unknown_costs=('교통비','관람료')))
 assert '최소 필요 비용: 0원' in text and '상한: 미확정' in text
 assert '금액 미확정' in text and '교통비' in text
 assert '무료 관람' not in text


def test_event_free_from_source_only():
 places=[{'key':'ev','name':'부산 행사','category':'축제','kind':'event','source':'한국관광공사','start':'2026-11-26','end':'2026-11-30','fixed_start':'','duration_minutes':50,'cost_status':'free'}]
 times=build_schedule(date(2026,11,28),time(11,0),places,[15])
 data,ctx=build_app_guide(places,times,None,[{'name':'부산 행사','min':0,'max':0}],origin='서면역',day='2026-11-28',people=2,budget=50000,minimum=0,upper=0,unknown=[])
 text,_=render_guide(data,ctx)
 assert '공공 행사정보의 관람료 표기' in text and '0원' in text
 assert '2026-11-26' in text


def test_user_entered_zero_for_shop_is_not_claimed_official_free():
 places=[{'key':'a','name':'가게','category':'카페','kind':'general','source':'카카오','duration_minutes':45}]
 sched=build_schedule(date(2026,11,28),time(11,0),places,[15])
 data,ctx=build_app_guide(places,sched,None,[{'name':'가게','min':0,'max':0}],origin='서면역',day='2026-11-28',people=2,budget=20000,minimum=0,upper=0,unknown=[])
 text,_=render_guide(data,ctx)
 assert '무료' not in text and '공공 행사정보' not in text


def test_real_itinerary_is_reflected_without_invented_fares():
 p0=Point('서면역',35.15,129.06)
 p1=Point('첫 카페',35.16,129.07)
 p2=Point('서점',35.18,129.09)
 itinerary=Itinerary((p0,p1,p2),(
   Leg(p0,p1,7,0,0,'도보 약 7분',mode='walking_estimate'),
   Leg(p1,p2,39,1550,0,'버스: 83',mode='transit'),
 ))
 places=[{'key':'x','name':'첫 카페','category':'카페','kind':'general','duration_minutes':45},
         {'key':'y','name':'서점','category':'독립서점','kind':'general','duration_minutes':30}]
 sched=build_schedule(date(2026,11,28),time(13,0),places,[7,39])
 data,ctx=build_app_guide(places,sched,itinerary,[{'min':None,'max':None},{'min':None,'max':None}],origin='서면역',day='2026-11-28',people=2,budget=60000,minimum=3100,upper=None,unknown=['카페','서점'])
 text,_=render_guide(data,ctx)
 assert '도보 약 7분' in text and '직선거리 기반 추정' in text
 assert '버스: 83' in text and '1인 1,550원' in text
 assert '최소 필요 비용: 3,100원' in text and '예상 상한: 미확정' in text


def test_unknown_route_does_not_show_false_arrival():
 places=[{'key':'x','name':'첫 가게','category':'음식점','kind':'general','duration_minutes':60}]
 sched=build_schedule(date(2026,11,28),time(13,0),places,None)
 data,ctx=build_app_guide(places,sched,None,[{'min':None,'max':None}],origin='하단역',day='2026-11-28',people=2,budget=30000,minimum=0,upper=None,unknown=['첫 가게','교통비'])
 text,_=render_guide(data,ctx)
 assert '예상 도착 13:00' not in text
 assert '이동시간 미확인' in text
 assert '경로 미확인' in text


def test_app_wiring_uses_markdown_not_info_and_invalidation():
 text=(Path(__file__).resolve().parents[1]/'app/main.py').read_text(encoding='utf-8')
 assert 'build_app_guide(' in text
 assert 'ss.get(\'_ai_guide_signature\') != guide_signature' in text
 assert "st.markdown(ss['ai_explanation'])" in text
 assert "st.info(ss['ai_explanation'])" not in text
 assert "AI가 응답하지 않아 확인된 자료" in text


def test_new_guide_not_required_for_original_parser_and_model():
 from services.local_ai import explain_course,parse_request
 assert callable(explain_course) and callable(parse_request)
