"""STEP10: ODcloud 자동 갱신, 페이지 검증, 캐시/오류 복구 테스트.
외부 실 API 키가 없어 모든 응답은 테스트용 모의값이다.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.public_data import import_goodprice_rows, search_public_places, public_last_updated
from services.catalog import search_stores, get_store_menus
from services.public_data_api import (ensure_public_data, fetch_goodprice_rows,
                                       PublicApiError)


def rec(region, name, menu="국밥", price="9000", district="부산진구"):
    return {"광역": region, "기초": district, "업소명": name,
            "업종2(세분류)": "한식", "주소": f"{region} {district} 연습로 1 {name}",
            "착한가격메뉴 품목1": menu, "착한가격메뉴 가격1": price,
            "착한가격메뉴 품목2": "", "착한가격메뉴 가격2": ""}

class MockResponse:
    def __init__(self, payload=None, code=200):
        self.payload, self.status_code = payload, code
    def json(self): return self.payload


def test_fetch_every_page_with_busan_filter_and_safe_key_encoding():
    rows = [rec("부산광역시", "A"), rec("서울특별시", "B"),
            rec("부산광역시", "C"), rec("부산광역시", "D"),
            rec("서울특별시", "E")]
    calls = []
    def fake_get(url, *, params, timeout):
        calls.append(params.copy())
        p, size = params["page"], params["perPage"]
        return MockResponse({"data": rows[(p-1)*size:p*size], "totalCount": len(rows)})
    fetched = fetch_goodprice_rows("abc%2F123", get=fake_get, page_size=2)
    assert [r["업소명"] for r in fetched] == ["A", "C", "D"]
    assert [c["page"] for c in calls] == [1,2,3]
    assert all(c["serviceKey"] == "abc/123" for c in calls)
    assert all(c["perPage"] == 2 for c in calls)


def test_auto_initial_population_cache_reuse_and_refresh(tmp_path):
    db = tmp_path / "public.db"
    t0 = datetime(2026,11,20,9,tzinfo=timezone.utc)
    called = []
    def fake_get(url, *, params, timeout):
        called.append(1)
        return MockResponse({"data": [rec("부산광역시", "A"), rec("부산광역시", "B")], "totalCount": 2})
    first = ensure_public_data("valid", db_path=db, now=t0, get=fake_get)
    assert first.state == "updated" and first.place_count == 2 and first.menu_count == 2
    assert len(search_stores("public", db_path=db)) == 2
    cached = ensure_public_data("valid", db_path=db, now=t0+timedelta(hours=1), get=fake_get)
    assert cached.state == "cached" and len(called) == 1
    changed = ensure_public_data("valid", db_path=db, now=t0+timedelta(days=2), get=fake_get)
    assert changed.state == "updated" and len(called) == 2
    assert public_last_updated(db) == t0+timedelta(days=2)


def test_failed_api_keeps_last_good_data(tmp_path):
    db = tmp_path / "db.sqlite"
    t0 = datetime(2026,11,10,tzinfo=timezone.utc)
    import_goodprice_rows([rec("부산광역시", "원본")], db_path=db, imported_at=t0)
    def broken(url, *, params, timeout): return MockResponse({"error": "no"}, code=403)
    result = ensure_public_data("secret", db_path=db,
                                now=t0+timedelta(days=3), get=broken, force=True)
    assert result.state == "cached" and "403" in result.message
    assert search_stores("public",db_path=db)[0].name == "원본"
    assert "secret" not in result.message


def test_failure_without_cache_does_not_create_fake_data(tmp_path):
    db = tmp_path / "empty.db"
    def broken(url, *, params, timeout): return MockResponse({"error": "no"}, code=401)
    result = ensure_public_data("secret", db_path=db, get=broken, force=True)
    assert result.state == "unavailable" and not db.exists()


def test_no_menu_still_registered_and_ids_stable(tmp_path):
    db = tmp_path / "public.db"
    a=rec("부산광역시", "가격없음", "", "")
    b=rec("부산광역시", "가격있음", "국밥", "8000")
    import_goodprice_rows([a,b], db_path=db)
    before = {s.name:s.id for s in search_stores("public", db_path=db)}
    assert set(before) == {"가격없음","가격있음"}
    assert get_store_menus("public",before["가격없음"],db) == []
    import_goodprice_rows([b,a], db_path=db)
    after = {s.name:s.id for s in search_stores("public", db_path=db)}
    assert before == after
    assert len(search_public_places(db_path=db)) == 1


def test_truncated_payload_does_not_replace_existing_data(tmp_path):
    db = tmp_path / "db.sqlite"
    import_goodprice_rows([rec("부산광역시", "정상")],db_path=db)
    def incomplete(url, *, params, timeout):
        if params["page"]==1:
            return MockResponse({"data":[rec("부산광역시","새로운")],"totalCount":2})
        return MockResponse({"data":[],"totalCount":2})
    ret = ensure_public_data("key",db_path=db,get=incomplete,force=True)
    assert ret.state=="cached"
    assert search_stores("public",db_path=db)[0].name=="정상"
