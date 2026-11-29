"""부기패스 v3.10 · 근거 중심 외출 코스 설명.

- 확인된 사실(장소 순서, 예정 시각, 경로, 사용자가 입력한 비용)은 Python에서 조립한다.
- 로컬 LLM은 *사전 작성된 제목/도입문* 중 표현만 고른다. 모델이 장소·비용을 생성하지 못한다.
- 원본 'explain_course' 시그니처는 호환성을 위해 다른 모듈에서 유지한다.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from html import unescape
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlparse


@dataclass(frozen=True)
class Stop:
    name: str
    category: str = ''
    arrival: str = ''
    stay_minutes: int | None = None
    transport_from_previous: str = ''
    confirmed_facts: tuple[str, ...] = ()
    price_won: int | None = None
    price_verified: bool = False
    price_label: str = ''
    warning: str = ''
    source: str = ''


@dataclass(frozen=True)
class GuideContext:
    origin: str = ''
    date: str = ''
    people: int | None = None
    budget_won: int | None = None
    unknown_costs: tuple[str, ...] = ()
    confirmed_total_won: int | None = None  # Legacy alias: treated only as confirmed *minimum*
    travel_time_confirmed: bool = False
    upper_cost_won: int | None = None
    reserve_won: int | None = None


# Escape Markdown metacharacters from external shop names and official descriptions.
_MD_PUNCT = re.compile(r'([\\`*_{}\[\]()#+.!|><~])')
_TAG = re.compile(r'<[^>]*>')
_SPACE = re.compile(r'\s+')


def clean(value: Any, limit: int = 110) -> str:
    """Remove markup/control chars. Text remains *data*, not instructions."""
    s = unescape(_TAG.sub(' ', str(value or '')))
    s = s.replace('~', '～')
    s = ''.join(c for c in s if c.isprintable() or c in '\t\n')
    return _SPACE.sub(' ', s).strip()[:limit]


def md(value: Any, limit: int = 110) -> str:
    return _MD_PUNCT.sub(r'\\\1', clean(value, limit))


def _positive_int(value: Any, minimum: int = 0, maximum: int = 10**9) -> int | None:
    return value if type(value) is int and minimum <= value <= maximum else None


def safe_stop(raw: Stop | Mapping[str, Any]) -> Stop:
    if isinstance(raw, Stop):raw = raw.__dict__
    if not isinstance(raw, Mapping):raise TypeError('방문지는 dict 또는 Stop이어야 합니다.')
    if not clean(raw.get('name')):raise ValueError('장소명이 없습니다.')
    facts = raw.get('confirmed_facts') or ()
    if isinstance(facts, str): facts=(facts,)
    if not isinstance(facts, (list, tuple)):facts=()
    return Stop(
        name=clean(raw.get('name'), 70), category=clean(raw.get('category'), 45),
        arrival=clean(raw.get('arrival'), 30),
        stay_minutes=_positive_int(raw.get('stay_minutes'), 0, 1440),
        transport_from_previous=clean(raw.get('transport_from_previous'), 145),
        confirmed_facts=tuple(clean(x, 150) for x in facts if clean(x))[:4],
        price_won=_positive_int(raw.get('price_won')),
        price_verified=bool(raw.get('price_verified', False)),
        price_label=clean(raw.get('price_label'), 70),
        warning=clean(raw.get('warning'), 140),
        source=clean(raw.get('source'), 65),
    )


def make_brief(stops: Sequence[Stop | Mapping[str, Any]], ctx: GuideContext | None = None) -> dict:
    ctx=ctx or GuideContext()
    selected=[safe_stop(s) for s in stops]
    if not selected:raise ValueError('방문지를 먼저 선택해 주세요.')
    if len(selected)>16:raise ValueError('방문지는 최대 16곳입니다.')
    return {
      'origin':clean(ctx.origin),'date':clean(ctx.date),
      'people':_positive_int(ctx.people,1,16),
      'budget_won':_positive_int(ctx.budget_won),
      'minimum_won':_positive_int(ctx.confirmed_total_won),
      'upper_won':_positive_int(ctx.upper_cost_won),
      'reserve_won':_positive_int(ctx.reserve_won),
      'unknown_costs':[clean(x,70) for x in ctx.unknown_costs],
      'travel_time_confirmed':bool(ctx.travel_time_confirmed),
      'stops':[s.__dict__ for s in selected]
    }


def _kind(category: str) -> str:
    c=category.lower()
    if any(x in c for x in ('카페','커피','베이커리','북카페','디저트')):return '휴식'
    if any(x in c for x in ('음식점','식당','한식','일식','중식','양식','분식','국밥','김밥')):return '식사'
    if any(x in c for x in ('공연','전시','박물관','축제','체험','팝업','문화')):return '문화'
    if any(x in c for x in ('소품','문구','편집','쇼핑','서점','장식','가게')):return '구경'
    if any(x in c for x in ('관광','산책','터널','해변','공원','전망','여행')):return '산책'
    return '방문'


_ACTION={
 '식사':('식사 시간을 넣었어요. 메뉴와 주문 금액은 방문 전 확인해 주세요.',
          '이곳에서 식사를 계획했어요. 운영 여부와 메뉴는 미리 살펴보는 편이 좋아요.',
          '식사 장소로 선택한 곳이에요. 실제 메뉴와 가격은 확인이 필요해요.'),
 '휴식':('이동 중 잠시 쉬어가는 일정으로 넣었어요.',
          '차 한잔하며 쉬어갈 수 있도록 잡아둔 일정이에요.',
          '여기서는 잠깐 쉬는 시간을 가져보세요.'),
 '문화':('공연·행사 방문 일정이에요. 회차나 입장 조건은 공식 안내를 확인해 주세요.',
          '행사 방문을 계획한 곳이에요. 시작시간과 예약 여부를 먼저 확인하세요.',
          '관람 또는 체험할 장소예요. 운영 일정은 출처에서 확인이 필요해요.'),
 '구경':('관심 있던 물건이나 공간을 둘러볼 순서예요.',
          '매장이나 전시 공간을 살펴보는 일정으로 잡았어요.',
          '구경할 시간을 따로 마련했어요.'),
 '산책':('주변을 둘러보는 일정으로 잡아두었어요.',
          '걸으며 구경할 수 있도록 넣은 방문지예요.',
          '산책하고 둘러볼 시간을 계획했어요.'),
 '방문':('선택한 방문 순서에 맞춰 들르는 곳이에요.',
          '이 장소를 방문하는 일정으로 잡아두었어요.',
          '다음 방문지로 추가해 둔 곳이에요.')
}


def _intro_candidates(selected: list[Stop]) -> list[str]:
    kinds=[_kind(s.category) for s in selected]
    phrase={'식사':'식사','휴식':'카페','문화':'문화행사','구경':'쇼핑','산책':'산책','방문':'방문'}
    descriptions=[]
    for kind in kinds:
        p=phrase[kind]
        if p not in descriptions:descriptions.append(p)
    if len(descriptions)>=3:
        a,b,c=descriptions[:3]
        flow=f'{a} → {b} → {c}로 이어지는 코스예요.'
    elif len(descriptions)==2:
        a,b=descriptions
        flow=f'{a}와 {b}를 함께 즐기도록 구성한 코스예요.'
    else:
        flow=f'선택한 {len(selected)}곳을 방문 순서대로 정리했어요.'
    return [
      flow,
      f'{len(selected)}곳을 차례로 둘러보도록 정리했어요. 이동과 지출에서 확인할 부분도 함께 표시했어요.',
      '선택한 순서 그대로 둘러보는 계획이에요. 장소별 일정과 미확정 정보부터 확인해 보세요.'
    ]


def _headline_candidates(selected: list[Stop]) -> list[str]:
    k={_kind(s.category) for s in selected}
    names=[s.name for s in selected]
    generic=' · '.join({ '식사':'식사','휴식':'카페','문화':'문화','구경':'쇼핑','산책':'산책','방문':'외출'}[a] for a in ['산책','문화','식사','구경','휴식','방문'] if a in k)
    return [
        f'{names[0]}부터 {names[-1]}까지' if len(names)>1 else f'{names[0]} 방문 계획',
        f'부산 {len(names)}곳 방문 코스',
        f'{generic}을 함께하는 날' if generic else f'부산 {len(names)}곳 둘러보기'
    ]


def _choice_index(x: Any, n: int) -> int | None:
    if type(x) is int and 0 <= x < n:return x
    return None


def _pick_with_ollama(brief: dict, headlines: list[str], intros: list[str], *, endpoint: str,
                      model: str, post: Callable[..., Any] | None = None) -> tuple[int,int] | None:
    """LLM chooses only indices; no model-generated factual claims enter the output."""
    parsed=urlparse(endpoint)
    if parsed.scheme!='http' or parsed.hostname not in ('localhost','127.0.0.1','::1') or parsed.username or parsed.password:
        return None
    if post is None:
        import requests
        post=requests.post
    instructions=(
        '너는 부산 나들이 안내문 편집자야. 사용자가 확정한 장소·방문순서를 바꾸지 마. '
        '새로운 장소명, 사실, 시간, 가격, 후기, 인기 여부는 만들지 마. '
        '제시한 후보 문구 중에서 가장 자연스러운 제목과 도입문 하나씩 숫자로 선택해. '
        'JSON 오브젝트 {"headline_index":0,"intro_index":0} 형식만 답해. 후보의 인덱스는 0부터 시작해.'
    )
    data={'kinds':[s['category'] for s in brief['stops']], 'headlines':headlines,'intros':intros}
    try:
        resp=post(endpoint.rstrip('/')+'/api/chat', json={
            'model':model,'stream':False,'format':'json',
            'messages':[{'role':'system','content':instructions},
                        {'role':'user','content':json.dumps(data,ensure_ascii=False)}],
            'options':{'temperature':0,'num_predict':80}
        }, timeout=35)
        resp.raise_for_status()
        obj=json.loads(resp.json()['message']['content'])
        if not isinstance(obj,dict):return None
        hi=_choice_index(obj.get('headline_index'),len(headlines))
        ii=_choice_index(obj.get('intro_index'),len(intros))
        if hi is None or ii is None:return None
        return hi,ii
    except Exception:
        # Any LLM/network issue triggers a transparent deterministic fallback.
        return None


def render_guide(stops: Sequence[Stop | Mapping[str, Any]], ctx: GuideContext | None = None,
                 *, use_ai: bool = False, ollama_url: str = 'http://127.0.0.1:11434',
                 model: str = 'qwen2.5:3b', post: Callable[...,Any] | None = None) -> tuple[str,bool]:
    """Return (Markdown, whether local Ollama supplied a *valid editorial selection*)."""
    brief=make_brief(stops,ctx)
    sel=[safe_stop(x) for x in stops]
    headlines=_headline_candidates(sel)
    intros=_intro_candidates(sel)
    choice=_pick_with_ollama(brief,headlines,intros,endpoint=ollama_url,model=model,post=post) if use_ai else None
    hi,ii=choice if choice else (0,0)
    lines=[f'### {md(headlines[hi])}', '', md(intros[ii]), '']
    meta=[]
    if brief['date']:meta.append('방문일 '+md(brief['date']))
    if brief['origin']:meta.append('출발지 '+md(brief['origin']))
    if brief['people']:meta.append(f'{brief["people"]}명')
    if meta:lines.extend(['**기본 일정** · ' + ' / '.join(meta),''])

    for i,s in enumerate(sel):
        lines.append(f'**{i+1:02d}. {md(s.name,70)}**')
        kind=_kind(s.category)
        lines.append(_ACTION[kind][i%3])
        details=[]
        if s.arrival:details.append('예상 도착 '+md(s.arrival))
        if s.stay_minutes is not None:details.append(f'예정 체류 {s.stay_minutes}분')
        if details:lines.append(' · '.join(details))
        if s.confirmed_facts:
            for fact in s.confirmed_facts[:3]:lines.append('- '+md(fact))
        if s.transport_from_previous:
            lines.append('- 이동: '+md(s.transport_from_previous,145))
        elif i==0 and brief['origin']:
            lines.append('- 출발지에서 이동: 경로 미확인')
        if s.price_won is not None and s.price_verified:
            lines.append(f'- {md(s.price_label or "자료상 가격")}: {s.price_won:,}원 (현장 재확인 필요)')
        if s.warning:lines.append('- ⚠️ '+md(s.warning))
        lines.append('')

    lines.extend(['**비용·이동 확인**',''])
    if brief['budget_won'] is not None:lines.append(f'- 설정 예산: {brief["budget_won"]:,}원 (전체)')
    if brief['minimum_won'] is not None:lines.append(f'- 입력·조회 자료 기준 최소 필요 비용: {brief["minimum_won"]:,}원 (전체)')
    if brief['upper_won'] is not None:
        lines.append(f'- 예상 상한: {brief["upper_won"]:,}원 (예비비 제외, 전체)')
    else:
        lines.append('- 예상 상한: 미확정')
    if brief['unknown_costs']:
        lines.append('- 금액 미확정: '+', '.join(md(x,70) for x in brief['unknown_costs'][:8]))
    if not brief['travel_time_confirmed']:
        lines.append('- 일부 이동시간 또는 경로 미확인: 시간표는 잠정적이에요.')
    lines.append('- 가격·영업·공연 회차·예약 여부는 방문 전 공식 안내에서 최종 확인해 주세요.')
    return '\n\n'.join(x for x in lines if x!='')+'\n', bool(choice)


def build_app_guide(stops: Sequence[Mapping[str,Any]], scheduled: Sequence[Any],
                    itinerary: Any, costs: Sequence[Mapping[str,Any]], *,
                    origin: str, day: str, people: int, budget: int,
                    minimum: int, upper: int | None, unknown: Sequence[str], reserve: int = 0,
                    details_by_key: Mapping[str,Mapping] | None = None) -> tuple[list[dict],GuideContext]:
    """Map actual v3.9 app values into truthful v3.10 guide fields."""
    if len(stops)>16:raise ValueError('방문지 16곳 제한')
    enriched=[]
    details_by_key=details_by_key or {}
    legs=itinerary.legs if itinerary is not None else ()
    for i,place in enumerate(stops):
        schedule=scheduled[i]
        cost=costs[i] if i<len(costs) else {}
        min_cost,max_cost=cost.get('min'),cost.get('max')
        kind=str(place.get('kind',''))
        price=None; verified=False;label=''
        # Verify only explicit free status from culture source; never declare user-estimated prices verified.
        if kind=='event' and place.get('cost_status')=='free' and min_cost==max_cost==0:
            price,verified,label=0,True,'공공 행사정보의 관람료 표기'
        event_facts=[]
        if kind=='event':
            dates=(clean(place.get('start'),12),clean(place.get('end'),12))
            if dates[0] and dates[1]:event_facts.append('행사 기간: '+dates[0]+'–'+dates[1])
            if place.get('fixed_start'):event_facts.append('사용자 지정 시작 시각: '+clean(place['fixed_start'],15))
            detail=details_by_key.get(str(place.get('key','')),{})
            overview=clean(detail.get('overview'),160)
            if overview:event_facts.append('공식 소개 발췌: '+overview)
        warning=clean(getattr(schedule,'warning',''),140)
        arrival=str(schedule.arrival.strftime('%H:%M')) if not warning else ''
        desc=''
        if i<len(legs):
            leg=legs[i]
            if getattr(leg,'mode','')=='unknown' or getattr(leg,'minutes',None) is None:
                desc='경로 조회 실패 · 이동시간/요금 미확정'
            elif getattr(leg,'mode','')=='walking_estimate':
                desc=f'도보 약 {leg.minutes}분 (직선거리 기반 추정, 실보행 미확인)'
            else:
                transport=clean(getattr(leg,'description',''),75)
                fare=getattr(leg,'fare',None)
                desc=transport + f' · {leg.minutes}분' + (f' · 1인 {fare:,}원' if fare is not None else ' · 운임 미확정')
        enriched.append({
            'name':place.get('name'), 'category':place.get('category',''),
            'arrival':arrival, 'stay_minutes':place.get('duration_minutes'),
            'transport_from_previous':desc, 'confirmed_facts':tuple(event_facts),
            'price_won':price,'price_verified':verified,'price_label':label,
            'source':place.get('source',''), 'warning':warning,
        })
    ctx=GuideContext(origin=origin,date=day,people=people,budget_won=budget,
                     confirmed_total_won=minimum,upper_cost_won=upper,
                     unknown_costs=tuple(unknown),travel_time_confirmed=bool(itinerary is not None and itinerary.total_minutes is not None),
                     reserve_won=reserve)
    return enriched,ctx
