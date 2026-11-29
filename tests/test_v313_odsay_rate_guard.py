"""v3.13 ODsay 호출 제한 대응 회귀 테스트: 실 API 요청 없음."""
from __future__ import annotations

import pytest

from services.odsay_limit import ODsayRequestGuard, CooldownActive, get_odsay_guard
from services.transit import (ODsayClient, Point, Leg, TransitRateLimited,
                              build_itinerary, TransitError)


class Clock:
    def __init__(self): self.t=100.0
    def __call__(self): return self.t
    def sleep(self, seconds): self.t+=seconds


class FakeResponse:
    def __init__(self,data=None,status=200,headers=None):
        self._data=data;self.status_code=status;self.headers=headers or {}
    def json(self):
        if isinstance(self._data,ValueError): raise self._data
        return self._data
    def raise_for_status(self):
        if self.status_code>=400:
            import requests
            raise requests.HTTPError('mock error')


class FakeHTTP:
    def __init__(self,responses): self.responses=list(responses);self.calls=[]
    def get(self,url,**kwargs):
        self.calls.append((url,kwargs))
        return self.responses.pop(0)


def a(): return Point('a',35.16,129.05)
def b(): return Point('b',35.17,129.07)


def normal(minutes=15,fare=1550):
    return FakeResponse({'result':{'path':[{'pathType':1,'info':{'totalTime':minutes,'payment':fare}}]}})


def test_guard_spaces_requests_without_real_sleep():
    clk=Clock();guard=ODsayRequestGuard(min_interval=3.0,cooldown=900,clock=clk,sleeper=clk.sleep)
    guard.before_request();assert clk.t==100
    guard.before_request();assert clk.t==103
    guard.before_request();assert clk.t==106


def test_json_429_opens_circuit_no_repeat_call():
    clk=Clock(); guard=ODsayRequestGuard(min_interval=2,cooldown=900,clock=clk,sleeper=clk.sleep)
    fake=FakeHTTP([FakeResponse({'error':{'code':429,'message':'private-secret'}})])
    client=ODsayClient('test-secret-key',session=fake,include_geometry=False,guard=guard)
    with pytest.raises(TransitRateLimited,match='429') as err:client.leg(a(),b())
    assert 'private-secret' not in str(err.value)
    assert 'test-secret-key' not in str(err.value)
    with pytest.raises(TransitRateLimited,match='중단'):client.leg(a(),b())
    assert len(fake.calls)==1 and guard.seconds_remaining()==900


def test_http429_with_html_opens_circuit_without_json():
    clk=Clock();guard=ODsayRequestGuard(min_interval=1,cooldown=600,clock=clk,sleeper=clk.sleep)
    fake=FakeHTTP([FakeResponse(ValueError('not json'),status=429,headers={'Retry-After':'1200'})])
    client=ODsayClient('k',session=fake,include_geometry=False,guard=guard)
    with pytest.raises(TransitRateLimited,match='429'):client.leg(a(),b())
    assert guard.seconds_remaining()==1200
    assert len(fake.calls)==1


def test_guard_unlocks_only_after_cooldown_without_automatic_retry():
    clk=Clock(); guard=ODsayRequestGuard(min_interval=1,cooldown=30,clock=clk,sleeper=clk.sleep)
    guard.before_request(); guard.on_rate_limit()
    with pytest.raises(CooldownActive):guard.before_request()
    clk.t+=30
    guard.before_request()
    assert clk.t==130


def test_confirmed_cost_survives_quota_rejection_and_remaining_calls_are_skipped():
    class Geo:
        def origin(self,name):return Point(name,35.16,129.05)
        def store(self,name,address):
            idx=int(name[-1]);return Point(name,35.16+idx/100,129.05+idx/100,address)
    fake=FakeHTTP([normal(25,1600),FakeResponse({'error':{'code':429}})])
    clk=Clock();guard=ODsayRequestGuard(min_interval=1,cooldown=900,clock=clk,sleeper=clk.sleep)
    client=ODsayClient('k',session=fake,include_geometry=False,guard=guard)
    stops=[(f'가게{i}',f'부산 {i}') for i in range(1,5)]
    cache={}
    result=build_itinerary('시작',stops,'k','k',geo=Geo(),route=client,leg_cache=cache,allow_partial=True)
    assert len(fake.calls)==2 # 2번째 429 이후 3·4번째는 네트워크 미호출
    assert result.confirmed_fare==1600 and result.total_fare is None
    assert result.total_minutes is None
    assert result.unresolved_count==3
    assert result.legs[0].minutes==25
    assert '호출 제한' in result.legs[1].description
    assert '호출 제한' in result.legs[3].description
    assert len(cache)==1 # 성공한 구간만 캐시, 429·쿨다운 실패는 미저장


def test_geometry_rate_limit_does_not_discard_confirmed_route():
    fake=FakeHTTP([FakeResponse({'result':{'path':[{'pathType':1,'info':{'totalTime':14,'payment':1600,'mapObj':'m'}}]}}),
                   FakeResponse({'error':{'code':429}})])
    clk=Clock();guard=ODsayRequestGuard(min_interval=1,cooldown=900,clock=clk,sleeper=clk.sleep)
    client=ODsayClient('k',session=fake,include_geometry=True,guard=guard)
    result=client.leg(a(),b())
    assert result.minutes==14 and result.fare==1600 and result.polylines==()
    with pytest.raises(TransitRateLimited):client.leg(a(),b())
    assert len(fake.calls)==2


def test_script_defaults_to_dry_run(capsys):
    import check_nfr005_v313 as diag
    assert diag.main([])==0
    assert 'API 호출 없음' in capsys.readouterr().out


def test_script_disallows_bulk_requests_without_override():
    import check_nfr005_v313 as diag
    with pytest.raises(SystemExit):diag.main(['--count','20','--live'])
