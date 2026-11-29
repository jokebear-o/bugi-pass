"""선택한 가게의 공개 웹 자료에서 메뉴·가격 근거를 찾는 선택적 AI 기능.

- 네이버 API 검색결과를 모델에 전달하거나 네이버 플레이스를 크롤링하지 않음.
- OpenAI Responses 웹 검색만 사용하며, 실제 호출에는 별도 API 키/요금이 필요.
- 소스 URL이 실제 웹 검색 도구 결과에 없는 가격은 채택하지 않음.
- 검색 결과 가격은 참고값(사용자 확인 필요), 현재 매장 가격 보증 아님.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re
from typing import Any
from urllib.parse import urlsplit

import requests

OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"


class LiveMenuError(ValueError):
    """사용자에게 보여 주는 안전한 오류 설명."""


@dataclass(frozen=True)
class WebMenu:
    name: str
    price: int
    source_url: str
    source_title: str
    observed_date: str | None  # 원자료의 작성/업데이트 시점(확인 불가하면 None)


@dataclass(frozen=True)
class MenuSearchResult:
    menus: tuple[WebMenu, ...]
    searched_at: str
    sources: tuple[str, ...]
    note: str


def safe_public_url(url: object) -> str | None:
    if not isinstance(url, str) or len(url) > 2048:
        return None
    try:
        p = urlsplit(url.strip())
    except ValueError:
        return None
    if p.scheme != "https" or not p.hostname or p.username or p.password:
        return None
    host = p.hostname.lower()
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith((".local", ".internal")):
        return None
    if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", host):
        return None
    return url.strip()


def _extract_text(payload: dict) -> str:
    chunks: list[str] = []
    for item in payload.get("output", []):
        if item.get("type") != "message":
            continue
        for content in item.get("content", []):
            if content.get("type") == "output_text" and isinstance(content.get("text"), str):
                chunks.append(content["text"])
    return "\n".join(chunks)


def _cited_urls(payload: dict) -> set[str]:
    urls: set[str] = set()
    for item in payload.get("output", []):
        if not isinstance(item, dict):
            continue
        if item.get("type") == "web_search_call":
            action = item.get("action") or {}
            for source in action.get("sources", []) or []:
                if isinstance(source, dict):
                    url = safe_public_url(source.get("url"))
                    if url:
                        urls.add(url)
        if item.get("type") == "message":
            for part in item.get("content", []) or []:
                if not isinstance(part, dict):
                    continue
                for annotation in part.get("annotations", []) or []:
                    if isinstance(annotation, dict) and annotation.get("type") == "url_citation":
                        url = safe_public_url(annotation.get("url"))
                        if url:
                            urls.add(url)
    return urls


def _url_identity(url: str) -> tuple[str,str]:
    """URL이 인용된 도구 출처와 같은 문서인지 비교 (쿼리스트링은 제외)."""
    p = urlsplit(url)
    return (p.hostname.lower() if p.hostname else "", p.path.rstrip("/"))


def parse_live_menu_response(payload: dict, *, searched_at: str | None = None) -> MenuSearchResult:
    if not isinstance(payload, dict):
        raise LiveMenuError("웹 검색 응답 형식이 올바르지 않습니다.")
    cited = _cited_urls(payload)
    if not cited:
        raise LiveMenuError("실제 웹 검색 출처를 받지 못했습니다. 메뉴 가격을 표시하지 않습니다.")
    raw = _extract_text(payload).strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE).strip()
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        raise LiveMenuError("AI 검색 응답을 메뉴 목록으로 변환할 수 없었습니다. 다시 시도해 주세요.") from None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("menus"), list):
        raise LiveMenuError("AI 응답에 메뉴 목록이 없습니다.")
    allowed = {_url_identity(u) for u in cited}
    accepted: list[WebMenu] = []
    unique: set[tuple[str,int]] = set()
    for x in parsed["menus"][:25]:
        if not isinstance(x, dict):
            continue
        name = str(x.get("name") or "").strip()[:80]
        raw_price = x.get("price")
        price = raw_price if type(raw_price) is int else -1
        url = safe_public_url(x.get("source_url"))
        title = str(x.get("source_title") or "웹 검색 자료").strip()[:100]
        date = x.get("observed_date")
        date = date if isinstance(date, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", date) else None
        if not name or not 0 < price <= 500_000 or not url or _url_identity(url) not in allowed:
            continue
        key = (name.casefold(), price)
        if key in unique:
            continue
        unique.add(key)
        accepted.append(WebMenu(name, price, url, title, date))
    now = searched_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    return MenuSearchResult(tuple(accepted[:10]), now, tuple(sorted(cited)),
                            "AI 검색 참고값입니다. 메뉴·가격·지점 일치 여부를 원본에서 확인하세요.")


def search_live_menus(
    name: str, address: str, api_key: str, *, model: str = "gpt-5.6", session: Any = requests
) -> MenuSearchResult:
    if not api_key.strip():
        raise LiveMenuError("OPENAI_API_KEY가 없습니다. 이 기능은 ChatGPT 구독과 별도 유료 API가 필요합니다.")
    name, address = name.strip(), address.strip()
    if not (1 <= len(name) <= 100) or not (3 <= len(address) <= 200):
        raise LiveMenuError("검색하려는 업소명 또는 주소가 올바르지 않습니다.")
    prompt = (
        f"대한민국 부산 업소의 현재 공개 메뉴/가격 자료를 웹에서 검색하세요.\n"
        f"업소명: {name}\n주소(지점 확인 필수): {address}\n"
        "웹 검색 도구를 반드시 사용하세요. 업체 공식 홈페이지/공식 메뉴/매장이 등록한 공개 안내를 우선하세요. "
        "부정확한 리뷰·옛 가격, 동일 이름의 다른 지점, 출처가 불분명한 가격은 제외하세요. "
        "메뉴 이름과 숫자 가격(원)이 자료에 함께 명시된 경우에만 포함하세요. "
        "자료 작성/게시일을 모르면 observed_date=null로 표시하세요. "
        "가격이 없으면 menus=[]로 하세요. 가장 중요한 것은 근거 없는 가격을 만들어 내지 않는 것입니다. "
        "마크다운 없이 JSON 객체 하나만 출력하세요. 다음 형식 사용: "
        '{"menus":[{"name":"메뉴명","price":8500,"source_url":"https://...",'
        '"source_title":"출처 이름","observed_date":null}]} '
        "source_url은 실제로 웹 검색 도구에서 확인한 원자료의 URL이어야 합니다."
    )
    try:
        response = session.post(
            OPENAI_RESPONSES_URL,
            headers={"Authorization": "Bearer " + api_key.strip(), "Content-Type": "application/json"},
            json={"model": model, "input": prompt,
                  "tools": [{"type": "web_search", "search_context_size": "low"}],
                  "tool_choice": "required",
                  "include": ["web_search_call.action.sources"],
                  "max_output_tokens": 1600, "store": False},
            timeout=80,
        )
        response.raise_for_status()
        payload = response.json()
    except requests.Timeout:
        raise LiveMenuError("AI 웹 검색 시간이 초과되었습니다. 잠시 후 재시도해 주세요.") from None
    except requests.HTTPError as exc:
        code = getattr(getattr(exc, "response", None), "status_code", None)
        if code == 401:
            msg = "OpenAI API 키가 유효하지 않습니다."
        elif code == 429:
            msg = "AI API 요금/사용량 한도에 도달했습니다."
        elif code == 400:
            msg = "선택한 모델이 웹 검색을 지원하는지 또는 계정에서 사용 가능한지 확인해 주세요."
        else:
            msg = "AI 검색 서비스에서 오류가 발생했습니다."
        raise LiveMenuError(f"{msg} (HTTP {code or '?'})") from None
    except (requests.RequestException, ValueError):
        raise LiveMenuError("AI 웹 검색 연결에 실패했습니다. 네트워크와 API 설정을 확인해 주세요.") from None
    return parse_live_menu_response(payload)
