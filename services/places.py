"""FR-002 사용처 검색의 첫 단계: SQLite로 가상 연습 데이터를 검색한다.

주의: 이 파일의 업소명/메뉴/가격은 모두 학습용 가상 자료이다.
부산 공공데이터포털의 실제 업소 정보로 주장하면 안 된다.
"""
from dataclasses import dataclass
from pathlib import Path
import sqlite3

DB_PATH = Path(__file__).resolve().parents[1] / "data" / "bugi_demo.db"

# (업소명, 구·군, 업종, 대표 메뉴, 원 단위 가격)
_DEMO_PLACES = [
    ("연습 식당 A", "부산진구", "한식", "국밥", 9000),
    ("연습 식당 A", "부산진구", "한식", "수육", 12000),
    ("연습 카페 B", "부산진구", "카페", "아메리카노", 4500),
    ("연습 카페 B", "부산진구", "카페", "카페라떼", 5000),
    ("연습 카페 B", "부산진구", "카페", "케이크", 6500),
    ("연습 식당 C", "해운대구", "한식", "비빔밥", 8500),
    ("연습 카페 D", "해운대구", "카페", "라떼", 5000),
    ("연습 식당 E", "사하구", "분식", "김밥", 4000),
    ("연습 식당 E", "사하구", "분식", "떡볶이", 4500),
    ("연습 카페 F", "사하구", "카페", "차", 3500),
]


@dataclass(frozen=True)
class Place:
    id: int
    name: str
    district: str
    category: str
    menu: str
    price: int
    source: str


def initialize_demo_db(db_path: Path = DB_PATH) -> None:
    """DB와 표를 만들고, 기존 업소가 하나도 없을 때에만 예시 자료를 넣는다."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS places (
            place_id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            district TEXT NOT NULL,
            category TEXT NOT NULL,
            source TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS menus (
            menu_id INTEGER PRIMARY KEY AUTOINCREMENT,
            place_id INTEGER NOT NULL REFERENCES places(place_id),
            item_name TEXT NOT NULL,
            price INTEGER NOT NULL CHECK (price >= 0)
        )""")
        if conn.execute("SELECT COUNT(*) FROM places").fetchone()[0] == 0:
            name_to_id: dict[str, int] = {}
            for name, district, category, menu, price in _DEMO_PLACES:
                if name not in name_to_id:
                    cur = conn.execute(
                        "INSERT INTO places(name,district,category,source) VALUES (?,?,?,?)",
                        (name, district, category, "DEMO(가상 데이터)"),
                    )
                    name_to_id[name] = cur.lastrowid
                conn.execute(
                    "INSERT INTO menus(place_id,item_name,price) VALUES (?,?,?)",
                    (name_to_id[name], menu, price),
                )


def search_places(district: str = "전체", category: str = "전체", db_path: Path = DB_PATH) -> list[Place]:
    """구·군과 업종을 조건으로 검색한다. ? 자리표시자로 SQL 입력값을 안전하게 전달한다."""
    query = """SELECT p.place_id, p.name, p.district, p.category,
                      m.item_name, m.price, p.source
               FROM places AS p JOIN menus AS m ON m.place_id = p.place_id
               WHERE 1 = 1"""
    params: list[str] = []
    if district != "전체":
        query += " AND p.district = ?"
        params.append(district)
    if category != "전체":
        query += " AND p.category = ?"
        params.append(category)
    query += " ORDER BY p.name, m.item_name"
    with sqlite3.connect(db_path) as conn:
        return [Place(*row) for row in conn.execute(query, params).fetchall()]
