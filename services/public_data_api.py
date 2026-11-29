
"""행정안전부 착한가격업소 등록현황 ODcloud OpenAPI 자동 갱신.

공식 API: https://www.data.go.kr/data/15172358/fileData.do
서버 시작/데이터 갱신 필요시 인증키로 조회해 부산 업소를 SQLite에 저장한다.
키/쿼리 스트링은 로그나 오류 메시지에 노출하지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from datetime import datetime, timedelta, timezone
from pathlib import Path
import threading
import time
from urllib.parse import unquote
import requests
import sqlite3

from services.public_data import (PUBLIC_DB_PATH, SOURCE_LABEL, DataImportError,
                                  has_public_data, import_goodprice_rows, public_last_updated)

ENDPOINT = "https://api.odcloud.kr/api/15172358/v1/uddi:d45599dd-2090-4bbb-abde-dbe9f9c6e75a"
PAGE_SIZE = 1000
MAX_PAGES = 50
MAX_ROWS = 50000
REFRESH_AFTER = timedelta(hours=24)
RETRY_COOLDOWN_SECONDS = 1800

class PublicApiError(RuntimeError):
    """비밀키·내부 요청 URL이 포함되지 않은 안전한 오류만 보관한다."""

@dataclass(frozen=True)
class SyncStatus:
    state: str  # updated / cached / unavailable
    message: str
    last_updated: datetime | None
    place_count: int = 0
    menu_count: int = 0

_sync_lock = threading.Lock()
_failed_until: dict[str, float] = {}

def fetch_goodprice_rows(service_key: str, *, get=None, page_size: int = PAGE_SIZE) -> list[dict]:
    """분기별 전국 등록현황을 모두 읽고 부산 레코드만 반환한다.

    API 서버 측 필터 지원 여부에 의존하지 않고 전체 페이지를 검증한다.
    정확히 모든 페이지를 받지 못한 경우 기존 DB를 덮어쓰지 않는다.
    """
    if not service_key.strip():
        raise PublicApiError("공공데이터 인증키가 설정되지 않았습니다.")
    get = get or requests.get
    # 포털의 인코딩키를 붙여넣어도 requests가 %를 두 번 인코딩하지 않도록 한다.
    key = unquote(service_key.strip())
    rows: list[dict] = []
    total: int | None = None
    page_signatures: set[str] = set()
    for page in range(1, MAX_PAGES + 1):
        try:
            response = get(ENDPOINT, params={"page": page, "perPage": page_size,
                                             "returnType": "JSON", "serviceKey": key}, timeout=20)
        except requests.RequestException as exc:
            raise PublicApiError("공공데이터 서버 연결에 실패했습니다. 인터넷 연결을 확인해 주세요.") from None
        if response.status_code in (401, 403):
            raise PublicApiError(f"공공데이터 인증이 거부되었습니다(HTTP {response.status_code}). 활용신청 상태와 인증키를 확인해 주세요.")
        if response.status_code == 429:
            raise PublicApiError("공공데이터 호출 한도에 도달했습니다(HTTP 429). 나중에 재시도합니다.")
        if response.status_code != 200:
            raise PublicApiError(f"공공데이터 서버 응답 오류(HTTP {response.status_code}).")
        try:
            payload = response.json()
        except ValueError:
            raise PublicApiError("공공데이터에서 JSON 응답을 받지 못했습니다.") from None
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise PublicApiError("공공데이터 응답 구조가 예상과 다릅니다. 기존 자료를 유지합니다.")
        block = payload["data"]
        if block:
            # 잘못된 페이지 파라미터로 매 페이지 같은 자료가 반환되는 경우 감지.
            # 일부 자료를 전체로 오인해 DB를 덮어쓰지 않는다.
            import json
            signature = json.dumps((block[0], block[-1]), sort_keys=True, ensure_ascii=False)
            if signature in page_signatures:
                raise PublicApiError("API에서 중복된 페이지가 반환되었습니다. 기존 자료를 유지합니다.")
            page_signatures.add(signature)
        if block and not all(isinstance(rec, dict) for rec in block):
            raise PublicApiError("공공데이터 레코드 형식이 예상과 다릅니다.")
        try:
            current_total = int(payload.get("totalCount")) if payload.get("totalCount") is not None else None
        except (TypeError, ValueError):
            raise PublicApiError("공공데이터 전체 건수 정보가 잘못되었습니다.") from None
        if current_total is not None:
            if total is not None and current_total != total:
                raise PublicApiError("공공데이터 수집 중 전체 건수가 변경되었습니다. 다시 시도해 주세요.")
            total = current_total
        rows.extend(block)
        if len(rows) > MAX_ROWS:
            raise PublicApiError("공공데이터 행 수가 안전 한도를 넘었습니다. 기존 자료를 유지합니다.")
        if total is not None:
            if len(rows) >= total:
                break
            if not block:
                raise PublicApiError("공공데이터 일부 페이지를 받지 못했습니다. 기존 자료를 유지합니다.")
        elif len(block) < page_size:
            break
    else:
        raise PublicApiError("페이지 수 제한으로 공공데이터를 끝까지 수집하지 못했습니다.")
    if total is not None and len(rows) != total:
        raise PublicApiError("공공데이터 전체 건수가 일치하지 않습니다. 기존 자료를 유지합니다.")
    if not rows:
        raise PublicApiError("공공데이터에 등록된 업소가 없습니다. 기존 자료를 유지합니다.")
    # 부산 외 업소가 섞여 있어도 import 단계에서 다시 검증한다.
    return [rec for rec in rows if "부산" in str(rec.get("광역") or rec.get("시도") or "")]

def _db_counts(db_path: Path) -> tuple[int, int]:
    import sqlite3
    if not has_public_data(db_path):
        return 0, 0
    try:
        with sqlite3.connect(db_path) as conn:
            p = conn.execute("SELECT COUNT(*) FROM places").fetchone()[0]
            m = conn.execute("SELECT COUNT(*) FROM menus").fetchone()[0]
            return p, m
    except sqlite3.Error:
        return 0, 0

def ensure_public_data(service_key: str, *, db_path: Path = PUBLIC_DB_PATH,
                       now: datetime | None = None, get=None, force: bool = False) -> SyncStatus:
    """서버에서 자동으로 데이터 확보. 새 자료 실패 시 성공한 캐시를 유지한다."""
    db_path = Path(db_path)
    now = now or datetime.now(timezone.utc)
    with _sync_lock:
        last = public_last_updated(db_path)
        present = has_public_data(db_path)
        counts = _db_counts(db_path)
        if not force and present and last and now - last.astimezone(timezone.utc) < REFRESH_AFTER:
            return SyncStatus("cached", "기존 자료 사용", last, *counts)
        if not service_key.strip():
            return SyncStatus("cached" if present else "unavailable",
                              "공공데이터 API 키가 설정되지 않았습니다.", last, *counts)
        cache_id = str(db_path.resolve()) + ":" + sha256(service_key.strip().encode("utf-8")).hexdigest()[:16]
        if not force and time.monotonic() < _failed_until.get(cache_id, 0):
            return SyncStatus("cached" if present else "unavailable",
                              "공공데이터 재시도 대기 중", last, *counts)
        try:
            rows = fetch_goodprice_rows(service_key, get=get)
            result = import_goodprice_rows(rows, db_path=db_path, source_label=SOURCE_LABEL, imported_at=now)
        except (PublicApiError, DataImportError, OSError, ValueError, sqlite3.Error) as exc:
            _failed_until[cache_id] = time.monotonic() + RETRY_COOLDOWN_SECONDS
            return SyncStatus("cached" if present else "unavailable", str(exc), last, *counts)
        _failed_until.pop(cache_id, None)
        return SyncStatus("updated", "공식 착한가격업소 자료를 자동 갱신했습니다.", now,
                          result.place_count, result.menu_count)
