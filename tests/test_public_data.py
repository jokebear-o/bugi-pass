"""공식 공개자료의 2026-09 / 2026-06 열 구조를 모사한 표본 검증.
실제 원본 CSV 전체와의 호환성을 보장하는 테스트는 아니므로 업로드 확인 필요.
"""
import sys
from pathlib import Path
import pytest
sys.path.append(str(Path(__file__).resolve().parents[1]))
from services.public_data import (import_goodprice_csv, search_public_places,
                                   public_filters, has_public_data, DataImportError)
from services.budget import simulate_budget

NEW_CSV = ("광역,기초,구분,업종1(대분류),업종2(세분류),업소명,주소,착한가격메뉴 품목1,착한가격메뉴 가격1,착한가격메뉴 품목2,착한가격메뉴 가격2\n"
           "부산광역시,부산진구,외식업,한식,한식_일반,실제형식테스트 A,부산광역시 부산진구 테스트로1,국밥,8000,면,7\"000\"\n"
           "부산광역시,사하구,외식업,분식,분식,실제형식테스트 B,부산광역시 사하구 테스트로2,김밥,4000,,\n"
           "서울특별시,강남구,외식업,한식,한식,다른도시 C,서울시,국밥,5000,,\n")
OLD_CSV = ("시도,시군,업종,업소명,주소,메뉴1,가격1,메뉴2,가격2\n"
           "부산광역시,부산진구,한식,오래된형식 A,부산광역시 부산진구 가상로1,국밥,8000,냉면,9000\n"
           "울산광역시,남구,한식,다른도시 B,울산,냉면,7000,,\n")


def test_latest_csv_and_budget(tmp_path):
    db = tmp_path / "public.db"
    raw = NEW_CSV.replace('7\"000\"', '7000').encode('utf-8-sig')
    result = import_goodprice_csv(raw, db)
    assert result.place_count == 2
    assert result.menu_count == 3
    assert has_public_data(db)
    assert len(search_public_places(db_path=db)) == 3
    assert len(search_public_places('부산진구', db_path=db)) == 2
    assert len(search_public_places(category='분식', db_path=db)) == 1
    selected = search_public_places('부산진구', db_path=db)
    budget = simulate_budget(30000, [p.price for p in selected], [3100])
    assert budget.remain == 11900
    districts, _ = public_filters(db)
    assert districts == ['부산진구', '사하구']


def test_older_csv_cp949(tmp_path):
    db = tmp_path / "public.db"
    result = import_goodprice_csv(OLD_CSV.encode('cp949'), db)
    assert result.place_count == 1
    assert result.menu_count == 2
    assert search_public_places(keyword='냉면', db_path=db)[0].price == 9000


def test_invalid_upload_keeps_old_data(tmp_path):
    db = tmp_path / "public.db"
    import_goodprice_csv(OLD_CSV.encode('utf-8'), db)
    with pytest.raises(DataImportError):
        import_goodprice_csv('그냥,잘못된파일\n1,2'.encode(), db)
    assert len(search_public_places(db_path=db)) == 2


def test_no_busan_does_not_create_db(tmp_path):
    db = tmp_path / 'new.db'
    csv = '시도,업소명,메뉴1,가격1\n서울특별시,어떤집,국밥,9000\n'
    with pytest.raises(DataImportError):
        import_goodprice_csv(csv.encode('utf-8'), db)
    assert not db.exists()


def test_comma_price_and_multiple_menus(tmp_path):
    db = tmp_path / 'public.db'
    text = '시도,업소명,메뉴1,가격1,메뉴2,가격2\n부산광역시,테스트식당,국밥,"9,000",커피,2500\n'
    result = import_goodprice_csv(text.encode(), db)
    assert result.menu_count == 2
    assert sorted(p.price for p in search_public_places(db_path=db)) == [2500, 9000]
