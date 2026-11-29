"""부기패스 검색 결과 페이지 숫자/이전/다음 이동용 순수 함수."""
from __future__ import annotations


def clamp_page(page: int, total_pages: int) -> int:
    return min(max(int(page), 1), max(int(total_pages), 1))


def page_numbers(total_pages: int, current: int, window: int = 5) -> list[int | str]:
    """1 2 3 4 5 … n / 1 … 6 7 8 9 10 … n 등 동적 윈도우."""
    total_pages = max(1, int(total_pages))
    current = clamp_page(current, total_pages)
    window = max(3, int(window))
    if total_pages <= window + 2:
        return list(range(1, total_pages + 1))
    start = max(1, current - window // 2)
    end = start + window - 1
    if end > total_pages:
        end = total_pages
        start = end - window + 1
    pages: list[int | str] = []
    if start > 1:
        pages.append(1)
        if start > 2:
            pages.append('…')
    pages.extend(range(start, end + 1))
    if end < total_pages:
        if end < total_pages - 1:
            pages.append('…')
        pages.append(total_pages)
    return pages
