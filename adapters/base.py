"""COMP-08: 외부 서비스 연동을 위한 추상 인터페이스.

현재 v3.14에서는 services/ 내부의 실제 구현체를 직접 사용한다.
이 파일은 설계상 인터페이스 정의를 보존하기 위한 것으로,
실행 시 필수적으로 호출되는 계층은 아니다.
"""
from abc import ABC, abstractmethod


class AIService(ABC):
    """LLM/VLM 호출 추상화 (API-104). 시간 제한 10초, 실패 시 1회 재시도."""

    @abstractmethod
    def complete(self, prompt: str, schema: dict | None = None, image: bytes | None = None) -> dict | str:
        ...


class RouteClient(ABC):
    """대중교통 경로 조회 (API-101, ODsay)."""

    @abstractmethod
    def route(self, from_xy: tuple[float, float], to_xy: tuple[float, float]) -> dict:
        """반환: {"minutes": int, "fare": int, "transfers": int, "path": list}"""
        ...


class GeoClient(ABC):
    """업소명·주소 → 좌표 변환 (API-102, Kakao Local)."""

    @abstractmethod
    def geocode(self, keyword: str) -> tuple[float, float] | None:
        ...
