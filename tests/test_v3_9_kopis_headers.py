"""KOPIS 진단에서 검증한 HTTP 헤더를 앱에도 전달하는지 회귀 검사."""
from datetime import date
from services.culture import fetch_kopis, fetch_kopis_detail, KOPIS_HEADERS

class Resp:
    def __init__(self, content):
        self.content=content
    def raise_for_status(self):
        pass

class FakeSession:
    def __init__(self, content):
        self.content=content
        self.calls=[]
    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return Resp(self.content)

def test_kopis_list_uses_verified_headers():
    fake=FakeSession(b'<dbs/>')
    assert fetch_kopis('test-key',date(2026,11,22),session=fake)==[]
    url,kw=fake.calls[0]
    assert url.startswith('https://kopis.or.kr/')
    assert kw['headers']==KOPIS_HEADERS
    assert 'application/xml' in kw['headers']['Accept']
    assert kw['params']['rows']==100
    assert kw['params']['signgucode']=='26'

def test_kopis_detail_uses_verified_headers():
    fake=FakeSession(b'<dbs><db><dtguidance>19:00</dtguidance></db></dbs>')
    assert fetch_kopis_detail('test-key','PF123',session=fake)['time']=='19:00'
    url,kw=fake.calls[0]
    assert url.endswith('/PF123')
    assert kw['headers']==KOPIS_HEADERS
    assert kw['params']['service']=='test-key'
