"""ODsay 실제 호출의 보수적 속도 조절 및 429 재호출 차단.

ODsay의 초당 정확한 한도는 미공개다. 이 모듈은 성공률을 보장하지 않는다.
프로세스 메모리 기반 보호이므로 다중 서버·프로세스 환경은 별도 공유 제어가 필요하다.
응답/키/좌표를 저장하거나 콘솔에 노출하지 않는다.
"""
from __future__ import annotations

import hashlib
import math
import os
import threading
import time
from collections.abc import Mapping


class CooldownActive(RuntimeError):
    def __init__(self, remaining_seconds: int):
        self.remaining_seconds = remaining_seconds
        super().__init__('ODsay 호출 대기 중')


def _seconds(name: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value=float(os.getenv(name,str(default)))
        return max(minimum,min(value,maximum)) if math.isfinite(value) else default
    except (ValueError,TypeError):
        return default


class ODsayRequestGuard:
    def __init__(self, *, min_interval=2.0, cooldown=900.0, clock=None, sleeper=None):
        self.min_interval=max(0.0,float(min_interval))
        self.cooldown=max(0.0,float(cooldown))
        self.clock=clock if clock is not None else time.monotonic
        self.sleeper=sleeper if sleeper is not None else time.sleep
        self._lock=threading.Lock()
        self._next_allowed=0.0
        self._blocked_until=0.0

    def before_request(self):
        with self._lock:
            now=self.clock()
            if now < self._blocked_until:
                raise CooldownActive(max(1,math.ceil(self._blocked_until-now)))
            remaining=max(0,self._next_allowed-now)
            if remaining:
                self.sleeper(remaining)
            now=self.clock()
            if now < self._blocked_until:
                raise CooldownActive(max(1,math.ceil(self._blocked_until-now)))
            self._next_allowed=now+self.min_interval

    def on_rate_limit(self, response_headers: Mapping | None = None):
        # Retry-After가 없더라도 성급하게 재호출하지 않는다. 숫자(초) 헤더만 사용.
        wait=self.cooldown
        if response_headers:
            try:
                candidate=float(response_headers.get('Retry-After',''))
                if math.isfinite(candidate) and candidate>0:
                    wait=max(wait,min(candidate,86400.0))
            except (ValueError,TypeError):
                pass
        with self._lock:
            self._blocked_until=max(self._blocked_until,self.clock()+wait)

    def seconds_remaining(self)->int:
        with self._lock:
            return max(0,math.ceil(self._blocked_until-self.clock()))


_GUARDS: dict[str,ODsayRequestGuard]={}
_GLOBAL_LOCK=threading.Lock()


def get_odsay_guard(api_key: str)->ODsayRequestGuard:
    # 원본 키를 전역 딕셔너리 키/로그에 저장하지 않음.
    digest=hashlib.sha256(api_key.encode('utf-8')).hexdigest()
    with _GLOBAL_LOCK:
        if digest not in _GUARDS:
            _GUARDS[digest]=ODsayRequestGuard(
                min_interval=_seconds('ODSAY_MIN_INTERVAL_SEC',2.0,1.0,30.0),
                cooldown=_seconds('ODSAY_COOLDOWN_SEC',900.0,60.0,86400.0))
        return _GUARDS[digest]
