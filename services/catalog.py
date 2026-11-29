"""STEP 4: SQLite 업소 단위 검색과 해당 업소 메뉴 전체 조회.

업소(places)와 메뉴(menus)는 1:N 관계이다.
'최대 3곳'은 업소 ID 기준이지 메뉴 개수가 아니다.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sqlite3
from typing import Literal, Sequence

from services.places import DB_PATH
from services.public_data import PUBLIC_DB_PATH

Source = Literal["public", "demo"]


@dataclass(frozen=True)
class Store:
    id: int
    name: str
    district: str
    category: str
    address: str
    source: str


@dataclass(frozen=True)
class Menu:
    id: int
    store_id: int
    name: str
    price: int


def _database(source: Source, db_path: Path | None) -> Path:
    if source not in ("public", "demo"):
        raise ValueError("데이터 종류는 public 또는 demo여야 합니다.")
    return Path(db_path) if db_path is not None else (PUBLIC_DB_PATH if source == "public" else DB_PATH)


def store_filters(source: Source, db_path: Path | None = None) -> tuple[list[str], list[str]]:
    """사용 가능한 지역과 업종 목록."""
    with sqlite3.connect(_database(source, db_path)) as conn:
        districts = [r[0] for r in conn.execute("SELECT DISTINCT district FROM places ORDER BY district")]
        categories = [r[0] for r in conn.execute("SELECT DISTINCT category FROM places ORDER BY category")]
    return districts, categories


def search_stores(
    source: Source,
    district: str = "전체",
    categories: Sequence[str] = (),
    keyword: str = "",
    db_path: Path | None = None,
    limit: int = 100,
) -> list[Store]:
    """가게 단위 검색. 메뉴 이름으로 검색해도 그 가게 전체 메뉴를 볼 수 있다."""
    # SQL 식별자 / 조건 조립은 고정된 문자열만 사용하고 사용자 값은 ?로 전달한다.
    address_column = "p.address" if source == "public" else "''"
    query = f"""SELECT p.place_id, p.name, p.district, p.category,
                      {address_column} AS address, p.source
                 FROM places p WHERE 1=1"""
    params: list[object] = []
    if district and district != "전체":
        query += " AND p.district = ?"
        params.append(district)
    if categories:
        query += " AND p.category IN (" + ",".join("?" for _ in categories) + ")"
        params.extend(categories)
    if keyword.strip():
        needle = "%" + keyword.strip() + "%"
        query += " AND (p.name LIKE ? OR " + address_column + " LIKE ? OR EXISTS ("                  "SELECT 1 FROM menus m WHERE m.place_id=p.place_id AND m.item_name LIKE ?))"
        params.extend([needle, needle, needle])
    query += " ORDER BY p.district, p.name, p.place_id LIMIT ?"
    params.append(min(max(int(limit), 1), 300))
    with sqlite3.connect(_database(source, db_path)) as conn:
        return [Store(*r) for r in conn.execute(query, params).fetchall()]


def get_store(source: Source, store_id: int, db_path: Path | None = None) -> Store | None:
    address_column = "p.address" if source == "public" else "''"
    query = f"""SELECT p.place_id, p.name, p.district, p.category,
                       {address_column} AS address, p.source
                FROM places p WHERE p.place_id=?"""
    with sqlite3.connect(_database(source, db_path)) as conn:
        row = conn.execute(query, (store_id,)).fetchone()
    return Store(*row) if row else None


def get_store_menus(source: Source, store_id: int, db_path: Path | None = None) -> list[Menu]:
    with sqlite3.connect(_database(source, db_path)) as conn:
        rows = conn.execute("""SELECT menu_id, place_id, item_name, price FROM menus
                               WHERE place_id=? ORDER BY menu_id""", (store_id,)).fetchall()
    return [Menu(*row) for row in rows]
