"""코스 일정 검사 및 근거 기반 최소/예상 비용 범위. API에 독립적인 순수 함수."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, date, time, timedelta
from typing import Sequence, Mapping

MAX_VISITS = 16
DEFAULT_VISITS = 8

@dataclass(frozen=True)
class PriceRange:
    lower: int
    upper: int | None
    unknown: tuple[str,...]
    reserve: int

    @property
    def upper_with_reserve(self)->int|None:
        return None if self.upper is None else self.upper+self.reserve

    def budget_status(self,budget:int)->str:
        if budget < self.lower:
            return 'insufficient'
        if self.upper_with_reserve is None:
            return 'uncertain'
        if self.upper_with_reserve>budget:
            return 'risk'
        return 'within'


def combine_costs(costs:Sequence[Mapping], *,fare: int|None=None, fare_minimum:int=0, reserve:int=0,
                  fare_label:str='교통비')->PriceRange:
    if reserve<0:
        raise ValueError('예비비는 음수가 될 수 없습니다.')
    lower=0; upper=0; unknown=[]
    for entry in costs:
        name=str(entry.get('name') or '장소')
        lo=entry.get('min'); hi=entry.get('max')
        if lo is None or hi is None:
            unknown.append(name)
            if lo is not None:
                lower+=int(lo)
            continue
        lo=int(lo); hi=int(hi)
        if lo<0 or hi<lo:
            raise ValueError('비용 범위는 0 이상이고 상한은 하한 이상이어야 합니다.')
        lower+=lo; upper+=hi
    if fare is None:
        if fare_minimum < 0:
            raise ValueError('확인된 최소 교통비는 음수가 될 수 없습니다.')
        lower += fare_minimum
        unknown.append(fare_label)
    else:
        if int(fare)<0:
            raise ValueError('교통비는 음수가 될 수 없습니다.')
        lower+=int(fare)
        upper+=int(fare)
    return PriceRange(lower, None if unknown else upper,tuple(unknown),reserve)


@dataclass(frozen=True)
class ScheduleItem:
    name:str
    arrival:datetime
    depart:datetime
    warning:str=''


def build_schedule(day:date,departure_time:time,visits:Sequence[Mapping],
                   travel_minutes:Sequence[int|None]|None=None)->list[ScheduleItem]:
    """이동 구간은 출발지→방문지1→... 순서. 조회 실패 구간은 시간 확정 불가."""
    if len(visits)>MAX_VISITS:
        raise ValueError('방문지는 최대 16곳입니다.')
    now=datetime.combine(day,departure_time)
    result=[]
    travels=travel_minutes or []
    time_unconfirmed=False
    for i,stop in enumerate(visits):
        warning=[]
        travel=travels[i] if i<len(travels) else None
        if travel is None:
            time_unconfirmed=True
        else:
            now+=timedelta(minutes=max(0,int(travel)))
        if time_unconfirmed:
            warning.append('이동시간 미확인 · 이후 시각 잠정')
        fixed=str(stop.get('fixed_start') or '').strip()
        if fixed:
            try:
                start=datetime.combine(day,time.fromisoformat(fixed))
                if now>start:
                    warning.append('예약·공연 시작시각보다 늦게 도착')
                if now<start:
                    now=start
            except ValueError:
                warning.append('시작시각 입력 오류')
        arrival=now
        dwell=int(stop.get('duration_minutes') or 60)
        now+=timedelta(minutes=max(10,min(dwell,720)))
        if now.date()>day:
            warning.append('다음 날까지 이어지는 일정')
        result.append(ScheduleItem(str(stop.get('name') or '방문지'),arrival,now,' · '.join(warning)))
    return result
