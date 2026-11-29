"""행안부 착한가격업소 자료를 부산만 추려 SQLite에 저장한다.

CSV 가져오기(레거시)와 OpenAPI 자동 수집이 같은 검증·저장 로직을 사용한다.
API 오류 시 마지막 정상 수집 자료를 유지한다.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from datetime import datetime
from pathlib import Path
import csv
import io
import re
import sqlite3

PUBLIC_DB_PATH = Path(__file__).resolve().parents[1] / "data" / "bugi_public.db"
SOURCE_LABEL = "행정안전부 공공데이터포털 — 착한가격업소 등록현황"
SOURCE_URL = "https://www.data.go.kr/data/15172358/fileData.do"
MAX_FILE_BYTES = 25 * 1024 * 1024


class DataImportError(ValueError):
    """가져올 수 없는 CSV를 업로드했을 때 보여줄 오류."""


@dataclass(frozen=True)
class PublicPlace:
    id: int
    name: str
    district: str
    category: str
    menu: str
    price: int
    source: str
    address: str


@dataclass(frozen=True)
class ImportResult:
    place_count: int
    menu_count: int
    skipped_menus: int
    source_rows: int


def _norm(text: str) -> str:
    return re.sub(r"[\s_()（）·․]+", "", (text or "")).strip().lower()


def _detect_csv(raw: bytes) -> list[dict[str, str]]:
    if not raw:
        raise DataImportError("파일 내용이 비어 있어요. CSV를 다시 확인해 주세요.")
    if len(raw) > MAX_FILE_BYTES:
        raise DataImportError("CSV가 너무 큽니다(25MB 초과). 원본 파일을 확인해 주세요.")
    text = None
    for enc in ("utf-8-sig", "cp949", "euc-kr", "utf-16"):
        try:
            candidate = raw.decode(enc)
        except UnicodeError:
            continue
        if "\x00" not in candidate:
            text = candidate
            break
    if text is None:
        raise DataImportError("CSV 문자 인코딩을 읽지 못했어요. UTF-8 또는 CP949 CSV로 저장해 주세요.")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
        delim = dialect.delimiter
    except csv.Error:
        delim = ","
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delim)
    if not reader.fieldnames:
        raise DataImportError("첫 번째 줄에 열 이름이 있어야 해요.")
    rows = list(reader)
    if len(rows) > 100000:
        raise DataImportError("최대 10만 행까지만 가져올 수 있어요.")
    return rows


def _col(keys: list[str], *names: str) -> str | None:
    normalized = {_norm(key): key for key in keys if key is not None}
    for name in names:
        if _norm(name) in normalized:
            return normalized[_norm(name)]
    return None


def _price(value: str) -> int | None:
    v = str(value or "").strip().replace(" ", "").replace("₩", "")
    v = v.removesuffix("원")
    # 금액이 한 개의 숫자로 명확하지 않다면 임의로 해석하지 않고 제외한다.
    if not re.fullmatch(r"\d{1,3}(?:,\d{3})+|\d+", v):
        return None
    n = int(v.replace(",", ""))
    return n if 0 < n <= 1000000 else None


def _menu_columns(keys: list[str]) -> list[tuple[str, str]]:
    # 메뉴1/가격1 또는 착한가격메뉴 품목1/착한가격메뉴 가격1
    menus: dict[str, str] = {}
    prices: dict[str, str] = {}
    for key in keys:
        if key is None:
            continue
        n = _norm(key)
        match = re.search(r"(\d+)$", n)
        if not match:
            continue
        index = match.group(1)
        if "품목" in n or ("메뉴" in n and "가격" not in n):
            menus[index] = key
        elif "가격" in n:
            prices[index] = key
    return [(menus[k], prices[k]) for k in sorted(menus, key=int) if k in prices]


def _category(text: str) -> str:
    """포털 세부 업종을 사용자 검색에서 쓰는 대표 업종에 대응한다."""
    value = (text or "").strip()
    if value.startswith("한식"):
        return "한식"
    if value.startswith("중식"):
        return "중식"
    if value.startswith("일식"):
        return "일식"
    if value.startswith("양식"):
        return "양식"
    if "분식" in value:
        return "분식"
    if "커피" in value or "카페" in value:
        return "카페"
    if "제과" in value or "베이커리" in value or "제빵" in value:
        return "베이커리"
    if "요식" in value or value == "외식업":
        return "음식점"
    return value or "미분류"


def _parse_records(rows: list[dict[str, str]]) -> tuple[list[tuple[str, str, str, str]], list[tuple[int, str, int]], int, int]:
    if not rows:
        raise DataImportError("표에 데이터 행이 없어요.")
    keys = list(rows[0].keys())
    region_key = _col(keys, "광역", "시도", "시도명", "광역시도", "광역단체")
    name_key = _col(keys, "업소명", "상호명", "업체명")
    district_key = _col(keys, "기초", "시군", "시군구", "시군구명", "기초단체")
    address_key = _col(keys, "주소", "도로명주소", "상세주소", "소재지")
    category_key = _col(keys, "업종2(세분류)", "업종2", "업종", "업종1(대분류)", "업종1", "구분")
    menu_cols = _menu_columns(keys)
    if not region_key or not name_key or not menu_cols:
        readable = ", ".join(str(x) for x in keys[:12])
        raise DataImportError(
            "필요한 열을 찾을 수 없어요. '광역/시도', '업소명', '메뉴1·가격1' 또는 "
            "'착한가격메뉴 품목1·가격1' 형식의 CSV가 필요해요. "
            f"현재 파일 열 이름: {readable}"
        )
    places: list[tuple[str, str, str, str]] = []
    menus: list[tuple[int, str, int]] = []
    seen_place: dict[tuple[str, str], int] = {}
    seen_menu: set[tuple[int, str, int]] = set()
    skipped = 0
    for row in rows:
        if "부산" not in str(row.get(region_key) or ""):
            continue
        name = str(row.get(name_key) or "").strip()
        address = str(row.get(address_key) or "").strip() if address_key else ""
        if not name:
            continue
        district = str(row.get(district_key) or "").strip() if district_key else ""
        if not district and address:
            m = re.search(r"(부산진구|[가-힣]+구|기장군)", address)
            if m:
                district = m.group(1)
        category = str(row.get(category_key) or "").strip() if category_key else "미분류"
        district = district or "기타"
        category = _category(category)
        key = (name, address)
        entries = []
        for menu_key, price_key in menu_cols:
            item = str(row.get(menu_key) or "").strip()
            amount = _price(row.get(price_key))
            if item and amount is not None:
                entries.append((item, amount))
            elif item or str(row.get(price_key) or "").strip():
                skipped += 1
        # 가격이 없는 등록 업소도 방문지로 선택 가능하게 유지한다.
        # 가격은 만들지 않고 기존 UI에서 '직접 입력 메뉴'를 제공한다.
        if key not in seen_place:
            seen_place[key] = len(places)
            places.append((name, district, category, address))
        pidx = seen_place[key]
        for item, amount in entries:
            mk = (pidx, item, amount)
            if mk not in seen_menu:
                seen_menu.add(mk)
                menus.append(mk)
    if not places:
        raise DataImportError("부산 착한가격업소를 찾지 못했어요. 자료의 지역·업소명 열을 확인해 주세요.")
    return places, menus, skipped, len(rows)




def _id_for(parts: tuple[str, ...]) -> int:
    # 동일 업소/메뉴에 대해서는 갱신 전후에도 같은 ID를 사용한다.
    digest = sha256("\x1f".join(parts).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") & ((1 << 63) - 1)


def _replace_db(places, menus, skipped: int, n_rows: int, *,
                db_path: Path, imported_at: datetime, source_label: str) -> ImportResult:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path, timeout=30) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript("""CREATE TABLE IF NOT EXISTS places (
          place_id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          district TEXT NOT NULL,
          category TEXT NOT NULL,
          address TEXT NOT NULL,
          source TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS menus (
          menu_id INTEGER PRIMARY KEY,
          place_id INTEGER NOT NULL REFERENCES places(place_id),
          item_name TEXT NOT NULL,
          price INTEGER NOT NULL CHECK (price > 0));
        CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        # CREATE 이후 쓰기 작업을 트랜잭션으로 수행. 실패하면 이전 데이터 유지.
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM menus")
            conn.execute("DELETE FROM places")
            ids = []
            for name, district, category, address in places:
                ident = _id_for((name.strip().casefold(), address.strip().casefold(), district.strip().casefold()))
                ids.append(ident)
                conn.execute(
                    "INSERT INTO places(place_id,name,district,category,address,source) VALUES (?,?,?,?,?,?)",
                    (ident, name, district, category, address, source_label))
            for pidx, item, amount in menus:
                store_id = ids[pidx]
                menu_id = _id_for((str(store_id), item.strip().casefold()))
                conn.execute("INSERT OR REPLACE INTO menus(menu_id,place_id,item_name,price) VALUES (?,?,?,?)",
                             (menu_id, store_id, item, amount))
            conn.executemany("INSERT OR REPLACE INTO metadata(key,value) VALUES (?,?)", [
                ("imported_at", imported_at.astimezone().isoformat(timespec="seconds")),
                ("source", source_label),
                ("source_rows", str(n_rows)),
            ])
        except Exception:
            conn.rollback()
            raise
    return ImportResult(len(places), len(menus), skipped, n_rows)


def import_goodprice_rows(rows: list[dict], db_path: Path = PUBLIC_DB_PATH,
                          *, source_label: str = SOURCE_LABEL,
                          imported_at: datetime | None = None) -> ImportResult:
    # OpenAPI JSON의 dict 데이터도 CSV와 동일하게 열 이름으로 검증한다.
    normalized = [{str(k): "" if v is None else str(v) for k, v in row.items()}
                  for row in rows if isinstance(row, dict)]
    places, menus, skipped, n_rows = _parse_records(normalized)
    return _replace_db(places, menus, skipped, n_rows, db_path=db_path,
                       imported_at=imported_at or datetime.now().astimezone(),
                       source_label=source_label)


def import_goodprice_csv(raw: bytes, db_path: Path = PUBLIC_DB_PATH) -> ImportResult:
    """레거시·관리용 CSV 수동 데이터 주입. 사용자 화면에서는 사용하지 않는다."""
    return import_goodprice_rows(_detect_csv(raw), db_path)


def public_last_updated(db_path: Path = PUBLIC_DB_PATH) -> datetime | None:
    if not Path(db_path).is_file():
        return None
    try:
        with sqlite3.connect(db_path) as conn:
            row = conn.execute("SELECT value FROM metadata WHERE key='imported_at'").fetchone()
        return datetime.fromisoformat(row[0]) if row else None
    except (sqlite3.Error, ValueError):
        return None


def has_public_data(db_path: Path = PUBLIC_DB_PATH) -> bool:
    db_path = Path(db_path)
    if not db_path.is_file():
        return False
    try:
        with sqlite3.connect(db_path) as conn:
            return conn.execute("SELECT COUNT(*) FROM places").fetchone()[0] > 0
    except sqlite3.Error:
        return False


def public_filters(db_path: Path = PUBLIC_DB_PATH) -> tuple[list[str], list[str]]:
    with sqlite3.connect(db_path) as conn:
        district = [r[0] for r in conn.execute("SELECT DISTINCT district FROM places ORDER BY district")]
        category = [r[0] for r in conn.execute("SELECT DISTINCT category FROM places ORDER BY category")]
    return district, category


def search_public_places(district: str = "전체", category: str = "전체", keyword: str = "",
                         db_path: Path = PUBLIC_DB_PATH, limit: int = 250) -> list[PublicPlace]:
    query = """SELECT m.menu_id, p.name, p.district, p.category,
                      m.item_name, m.price, p.source, p.address
               FROM places p JOIN menus m ON m.place_id = p.place_id
               WHERE 1=1"""
    params: list[object] = []
    if district != "전체":
        query += " AND p.district = ?"
        params.append(district)
    if category != "전체":
        query += " AND p.category = ?"
        params.append(category)
    if keyword.strip():
        query += " AND (p.name LIKE ? OR m.item_name LIKE ? OR p.address LIKE ?)"
        needle = "%" + keyword.strip() + "%"
        params.extend([needle] * 3)
    query += " ORDER BY p.district, p.name, m.item_name LIMIT ?"
    params.append(min(max(int(limit), 1), 1000))
    with sqlite3.connect(db_path) as conn:
        return [PublicPlace(*r) for r in conn.execute(query, params).fetchall()]
