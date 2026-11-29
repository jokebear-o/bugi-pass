from pathlib import Path

from services.query_parser import validate_llm_fields
from services.local_ai import parse_request


class FakeResponse:
    status_code = 200
    def raise_for_status(self):
        pass
    def json(self):
        return {'message': {'content': '{"origin":"서면역","area":"부산진구","categories":["카페"],"budget":30000,"max_places":null,"keyword":""}'}}


class FakeSession:
    def post(self, *args, **kwargs):
        return FakeResponse()


def test_null_max_places_uses_eight():
    result=validate_llm_fields({'origin':'서면역','area':'부산진구','categories':['카페'],'budget':30000,'max_places':None,'keyword':''},['부산진구'],['카페'])
    assert result.method == 'llm'
    assert result.max_places == 8
    assert result.budget == 30000


def test_local_llm_null_max_places_not_fallback():
    result=parse_request('토요일 오후 1시에 서면역에서 출발해 무료 전시 보고 카페에 가고 싶어. 2명이고 예산은 3만 원이야.', ['부산진구'], ['카페'], session=FakeSession())
    assert result.method == 'llm'
    assert result.max_places == 8


def test_llm_failure_survives_streamlit_rerun():
    app=(Path(__file__).resolve().parents[1]/'app'/'main.py').read_text('utf-8')
    assert "ss['_ai_failure']=str(exc)" in app
    assert "ai_failure=ss.pop('_ai_failure', None)" in app
