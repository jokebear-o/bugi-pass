import json
import pytest
from services.query_parser import (parse_demo, validate_llm_fields,
                                   parse_with_llm, QueryParserError)

DISTRICTS = ["부산진구", "사하구", "해운대구"]
CATEGORIES = ["한식", "카페", "분식"]


def test_demo_budget_district_keyword_and_count():
    r = parse_demo("부산진구에서 국밥 먹고 3만 원 안에 2곳 방문", DISTRICTS, CATEGORIES)
    assert (r.area, r.keyword, r.budget, r.max_places, r.method) == ("부산진구", "국밥", 30000, 2, "demo")


def test_demo_origin_and_fractional_budget():
    r = parse_demo("서면에서 출발, 예산 3.5만원, 카페 두 곳", DISTRICTS, CATEGORIES)
    assert r.origin == "서면" and r.budget == 35000
    assert r.categories == ("카페",) and r.max_places == 2


def test_demo_no_hallucination_and_empty_text():
    r = parse_demo("토요일 오후에 둘러보고 싶어", DISTRICTS, CATEGORIES)
    assert r.area is None and r.budget is None and r.categories == ()
    with pytest.raises(QueryParserError):
        parse_demo("   ", DISTRICTS, CATEGORIES)


def test_llm_whitelist_and_missing_values():
    r = validate_llm_fields({"origin": "서면", "categories": ["카페", "없는업종"],
                             "area": "없는구", "budget": 25000, "max_places": 3,
                             "keyword": "아메리카노"}, DISTRICTS, CATEGORIES)
    assert r.origin == "서면" and r.area is None
    assert r.categories == ("카페",) and r.keyword == "아메리카노"
    assert len(r.notes) == 2


@pytest.mark.parametrize("overrides", [{"budget": -1}, {"budget": "3만원"},
                                       {"budget": True}, {"max_places": 17},
                                       {"max_places": 0}, {"categories": "카페"}])
def test_llm_rejects_invalid_fields(overrides):
    d = {"origin": None, "categories": [], "area": None,
         "budget": 30000, "max_places": 2, "keyword": ""}
    d.update(overrides)
    with pytest.raises(QueryParserError):
        validate_llm_fields(d, DISTRICTS, CATEGORIES)


def test_llm_requires_key(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    with pytest.raises(QueryParserError, match="LLM_API_KEY"):
        parse_with_llm("부산진구", DISTRICTS, CATEGORIES)


def test_llm_api_mock_response(monkeypatch):
    class DummyResponse:
        def raise_for_status(self):
            pass
        def json(self):
            return {"choices": [{"message": {"content": json.dumps({
                "origin": "서면", "categories": ["한식"], "area": "부산진구",
                "budget": 30000, "max_places": 2, "keyword": "국밥"
            })}}]}
    def fake_post(url, headers, json, timeout):
        assert headers["Authorization"] == "Bearer TEST_ONLY"
        assert json["messages"][1]["content"] == "국밥 먹고 3만원"
        assert timeout <= 20
        return DummyResponse()
    monkeypatch.setattr("services.query_parser.requests.post", fake_post)
    r = parse_with_llm("국밥 먹고 3만원", DISTRICTS, CATEGORIES, api_key="TEST_ONLY")
    assert r.method == "llm" and r.budget == 30000 and r.area == "부산진구"
