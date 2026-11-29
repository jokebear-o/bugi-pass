"""FR-003: 검증된 좌표로 ODsay 대중교통 경로 조회/요금/지도용 좌표.

- 출발지 및 업소 위치는 Kakao Local API로 조회 (실제로 존재하는 부산 장소만).
- 대중교통 요금/시간은 ODsay 응답에서만 가져온다.
- 가까운 도보 이동은 실제 경로가 아닌 직선거리 기반 보행시간 **추정치**로 명시한다.
- API 키 없는 경우 결과를 꾸며내지 않는다.
- 개인정보 및 출발지 문자열은 디스크/공유 캐시에 저장하지 않는다.
- 네트워크 호출은 UI의 '실제 경로 조회' 버튼을 눌렀을 때만 한다.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import os
from pathlib import Path
from typing import Callable, Iterable

from services.odsay_limit import get_odsay_guard, CooldownActive, ODsayRequestGuard

import requests
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / '.env')

KAKAO_ADDRESS_URL = 'https://dapi.kakao.com/v2/local/search/address.json'
KAKAO_KEYWORD_URL = 'https://dapi.kakao.com/v2/local/search/keyword.json'
ODSAY_ROUTE_URL = 'https://api.odsay.com/v1/api/searchPubTransPathT'
ODSAY_GEOMETRY_URL = 'https://api.odsay.com/v1/api/loadLane'


class TransitError(ValueError):
    """사용자에게 표시해도 안전한 메시지로만 생성한다."""


class TransitRateLimited(TransitError):
    """ODsay 429 (HTTP 또는 JSON) 또는 해당 제한의 재호출 차단."""


class TransitUnavailable(TransitError):
    """인증·네트워크 문제가 아닌, 해당 구간에 대중교통 경로가 없다는 응답."""


@dataclass(frozen=True)
class Point:
    name: str
    lat: float
    lon: float
    address: str = ''


@dataclass(frozen=True)
class Leg:
    start: Point
    end: Point
    minutes: int | None
    fare: int | None
    transfers: int
    description: str
    polylines: tuple[tuple[tuple[float,float],...], ...] = ()
    mode: str = 'transit'  # transit / walking_estimate / unknown
    provider: str = 'ODsay'  # 'ODsay' | 'kakao'; 실 API 결과인 경우에만 표시
    route_url: str | None = None # 확인된 카카오맵 경로 정보 링크
    # 노선 도형은 실제 ODsay loadLane이 제공할 때만 보존한다.


@dataclass(frozen=True)
class Itinerary:
    stops: tuple[Point, ...]  # 출발지 포함, 방문 순서 유지
    legs: tuple[Leg, ...]

    @property
    def total_fare(self)->int | None:
        if any(leg.fare is None for leg in self.legs):
            return None
        return sum(leg.fare for leg in self.legs)

    @property
    def total_minutes(self)->int | None:
        if any(leg.minutes is None for leg in self.legs):
            return None
        return sum(leg.minutes for leg in self.legs)

    @property
    def confirmed_fare(self)->int:
        """요금이 확인된 구간의 합. 전체 요금이라는 뜻이 아니다."""
        return sum(leg.fare for leg in self.legs if leg.fare is not None)

    @property
    def unresolved_count(self)->int:
        return sum(leg.mode=='unknown' for leg in self.legs)


def keys_available(provider: str = 'odsay') -> bool:
    kakao=bool(os.getenv('KAKAO_REST_API_KEY','').strip())
    return kakao if provider=='kakao' else bool(kakao and os.getenv('ODSAY_API_KEY','').strip())


def _valid_coords(lon: object, lat: object)->tuple[float,float]:
    try:
        x,y=float(lon),float(lat)
    except (ValueError,TypeError):
        raise TransitError('좌표 응답 형식이 올바르지 않습니다.') from None
    if not math.isfinite(x) or not math.isfinite(y) or not (124 <= x <= 132 and 33 <= y <= 39):
        raise TransitError('대한민국 범위의 좌표를 찾지 못했습니다.')
    return (x,y)


def straight_distance_m(start: Point, end: Point)->float:
    """Haversine 직선거리. 도로·보행 경로 거리와 다르다."""
    a1,a2=math.radians(start.lat),math.radians(end.lat)
    da=a2-a1
    dl=math.radians(end.lon-start.lon)
    v=math.sin(da/2)**2+math.cos(a1)*math.cos(a2)*math.sin(dl/2)**2
    return 6371000*2*math.asin(min(1,math.sqrt(max(0,v))))


def estimated_walk(start: Point, end: Point)->Leg:
    """실제 길찾기가 아닌 직선거리 기반 대략적인 보행시간. 요금은 0원."""
    dist=straight_distance_m(start,end)
    if dist<2:
        return Leg(start,end,0,0,0,'동일 위치 · 이동 불필요',mode='walking_estimate')
    # 실보행거리는 길찾기 없이 알 수 없으므로 1.3배의 여유계수, 70m/분 가정.
    minutes=max(1,math.ceil(dist*1.3/70))
    description=f'도보 약 {minutes}분 (직선거리 {dist:.0f}m 기준 추정 · 실제 보행 경로 미확인)'
    return Leg(start,end,minutes,0,0,description,mode='walking_estimate')


class KakaoGeocoder:
    def __init__(self, api_key: str, *, session=None):
        if not api_key.strip():
            raise TransitError('카카오 REST API 키가 없습니다.')
        self.api_key=api_key.strip()
        self.session=session if session is not None else requests

    def _search(self, url: str, query: str)->dict | None:
        try:
            resp=self.session.get(url, headers={'Authorization': 'KakaoAK '+self.api_key},
                                  params={'query':query[:120],'size':5}, timeout=9)
            resp.raise_for_status()
            data=resp.json()
        except (requests.RequestException, ValueError):
            raise TransitError('카카오 위치 검색에 실패했습니다. 키 권한과 네트워크를 확인해 주세요.') from None
        docs=data.get('documents') if isinstance(data,dict) else None
        if not isinstance(docs,list):
            raise TransitError('카카오 위치 검색 응답 형식이 올바르지 않습니다.')
        for doc in docs:
            if not isinstance(doc,dict):
                continue
            address=' '.join(str(doc.get(k) or '') for k in ('road_address_name','address_name','address'))
            if '부산' not in address:
                continue
            try:
                lon,lat=_valid_coords(doc.get('x'),doc.get('y'))
            except TransitError:
                continue
            display=next((str(doc[k]) for k in ('road_address_name','address_name','address') if doc.get(k)), '')
            return {'lat':lat,'lon':lon,'address':display}
        return None

    def origin(self, text: str)->Point:
        name=text.strip()
        if not name or len(name)>80:
            raise TransitError('출발지를 1~80자로 입력해 주세요. 예: 서면역')
        query=name if '부산' in name else f'부산 {name}'
        info=self._search(KAKAO_KEYWORD_URL,query)
        if info is None:
            info=self._search(KAKAO_ADDRESS_URL,query)
        if info is None:
            raise TransitError(f'출발지 위치를 찾지 못했습니다: {name}. 부산 내 역명 또는 주소로 다시 입력해 주세요.')
        return Point(name,info['lat'],info['lon'],info['address'])

    def venue(self, name: str)->Point:
        """행사 시설명으로 실제 부산 Kakao 장소 검색 후 제목 일치를 확인한다."""
        import re
        if not name.strip() or len(name)>100:
            raise TransitError('공연장·전시장 이름을 확인해 주세요.')
        try:
            resp=self.session.get(KAKAO_KEYWORD_URL,
                headers={'Authorization':'KakaoAK '+self.api_key},
                params={'query':'부산 '+name.strip(),'size':10},timeout=9)
            resp.raise_for_status()
            docs=resp.json().get('documents',[])
        except (requests.RequestException, ValueError):
            raise TransitError('문화시설 위치 확인에 실패했습니다.') from None
        target=re.sub(r'\W+','',''.join(name.split())).lower()
        for doc in docs if isinstance(docs,list) else []:
            if not isinstance(doc,dict): continue
            title=re.sub(r'\W+','',str(doc.get('place_name') or '')).lower()
            address=str(doc.get('road_address_name') or doc.get('address_name') or '')
            if not target or not title or not (target in title or title in target) or '부산' not in address:
                continue
            try: lon,lat=_valid_coords(doc.get('x'),doc.get('y'))
            except TransitError: continue
            return Point(name,lat,lon,address)
        raise TransitError(f'{name}: 부산 내 동일한 시설 이름을 확인하지 못했습니다. 행사장 주소를 직접 확인해 주세요.')

    def store(self,name: str,address: str)->Point:
        # CSV의 업소명만으로 좌표를 추측하지 않는다. 실제 주소가 필수.
        if not address.strip():
            raise TransitError(f'{name}: 등록된 주소가 없어 경로를 조회할 수 없습니다.')
        query=address.strip()
        if '부산' not in query:
            query='부산 '+query
        info=self._search(KAKAO_ADDRESS_URL,query)
        if info is None:
            # 도로명 주소의 상세층수 등 불일치 시 키워드로 같은 주소 재확인
            info=self._search(KAKAO_KEYWORD_URL,query)
        if info is None:
            raise TransitError(f'{name}: 주소를 좌표로 변환하지 못했습니다. 공공데이터의 주소를 확인해 주세요.')
        return Point(name,info['lat'],info['lon'],info['address'])


def _get_safe(session, url: str, params: dict, *, guard: ODsayRequestGuard | None = None)->dict:
    """429이면 추가 요청을 멈춘다. 서버의 민감 응답·요청 URL은 노출하지 않는다."""
    if guard is not None:
        try:
            guard.before_request()
        except CooldownActive as exc:
            raise TransitRateLimited(
                f'ODsay 호출 제한으로 추가 요청 중단(재확인까지 약 {exc.remaining_seconds}초). '
                '기존 확인 구간은 유지하고 ODsay LAB 이용 현황을 확인해 주세요.'
            ) from None
    try:
        r=session.get(url,params=params,timeout=12)
        status=getattr(r,'status_code',200)
        if status == 429:
            if guard is not None:
                guard.on_rate_limit(getattr(r,'headers',{}))
            raise TransitRateLimited('ODsay 호출 제한(HTTP 429): 새 경로 요청을 중단했습니다. '
                                     'ODsay LAB 호출량·서비스 상태를 확인해 주세요.')
        # ODsay는 실패 때도 JSON 본문을 보낼 수 있으므로 HTTP 오류에서 즉시 종료하지 않는다.
        try:
            r.raise_for_status()
            http_status=None
        except requests.HTTPError:
            http_status=status
        try:
            data=r.json()
        except (ValueError, TypeError):
            raise TransitError(f'ODsay HTTP 오류({http_status}) 또는 읽을 수 없는 응답입니다.') from None
        if http_status and (not isinstance(data,dict) or not data.get('error')):
            raise TransitError(f'ODsay HTTP 오류({http_status}). 키·플랫폼·서비스 상태를 확인해 주세요.')
    except TransitRateLimited:
        raise
    except requests.RequestException:
        raise TransitError('ODsay 경로 API 통신 실패. 네트워크·서버 상태를 확인해 주세요.') from None
    if not isinstance(data,dict):
        raise TransitError('ODsay가 올바르지 않은 응답을 반환했습니다.')
    if data.get('error'):
        error=data['error']
        if isinstance(error,list):
            error=error[0] if error else {}
        code=str(error.get('code', '')) if isinstance(error,dict) else ''
        if code == '429':
            if guard is not None:
                guard.on_rate_limit(getattr(r,'headers',{}))
            raise TransitRateLimited('ODsay 호출 제한(API 코드 429): 새 경로 요청을 중단했습니다. '
                                     'ODsay LAB 호출량·서비스 상태를 확인해 주세요.')
        # ODsay v1.8 문서에서 대중교통 경로 없음으로 알려진 경우만 분리
        if code in {'3','4','5','6','-98','-99'}:
            raise TransitUnavailable(f'ODsay 대중교통 경로 없음 (코드 {code}).')
        if code == '500':
            raise TransitError('ODsay 인증·플랫폼/IP 설정 또는 서버 문제 (코드 500). ODsay LAB 설정을 확인해 주세요.')
        raise TransitError(f'ODsay가 경로 요청을 거부했습니다 (코드 {code or "미확인"}).')
    return data


def parse_odsay_path(payload: dict) -> tuple[int,int,int,str,str | None]:
    """ODsay v1.8 첫 번째 유효한 시내 경로. 반환: minutes, fare, transfers, steps, mapObj.

    경로/요금 누락 시 임의 숫자를 생성하지 않는다.
    """
    result=payload.get('result') if isinstance(payload,dict) else None
    paths=result.get('path') if isinstance(result,dict) else None
    if not isinstance(paths,list) or not paths:
        raise TransitUnavailable('선택 구간에 대중교통 경로가 없습니다.')
    for candidate in paths:
        if not isinstance(candidate,dict) or candidate.get('pathType') not in (1,2,3):
            continue
        info=candidate.get('info')
        if not isinstance(info,dict):
            continue
        minutes=info.get('totalTime')
        fare=info.get('payment',info.get('totalPayment'))
        if type(minutes) is not int or minutes<1 or type(fare) is not int or fare<0:
            continue
        subpaths=candidate.get('subPath',[])
        if not isinstance(subpaths,list):
            subpaths=[]
        parts=[]
        transit_legs=0
        for item in subpaths:
            if not isinstance(item,dict):
                continue
            typ=item.get('trafficType')
            if typ not in (1,2):
                continue
            transit_legs+=1
            lane=item.get('lane')
            names=[]
            if isinstance(lane,list):
                for ln in lane[:3]:
                    if isinstance(ln,dict):
                        v=ln.get('name') if typ==1 else ln.get('busNo')
                        if isinstance(v,str) and v.strip(): names.append(v.strip())
            parts.append(('지하철' if typ==1 else '버스') + (': '+ '/'.join(names) if names else ''))
        # ODsay 에서 제공하는 총 환승 수가 없으면 실제 승차 구간 수를 기반으로 표시
        transfers=max(0,transit_legs-1)
        desc=' → '.join(parts) if parts else 'ODsay 제공 대중교통 경로'
        map_obj=info.get('mapObj')
        if not isinstance(map_obj,str) or not map_obj.strip():
            map_obj=None
        return (minutes,fare,transfers,desc,map_obj)
    raise TransitError('경로는 받았지만 요금 또는 시간 정보가 누락되어 자동 계산할 수 없습니다.')


def parse_lane_geometry(payload: dict) -> tuple[tuple[tuple[float,float],...], ...]:
    """loadLane response: lane[].section[].graphPos[] => folium (lat,lon)"""
    result=payload.get('result') if isinstance(payload,dict) else None
    lanes=result.get('lane') if isinstance(result,dict) else None
    if not isinstance(lanes,list): return ()
    lines=[]
    for lane in lanes[:30]:
        if not isinstance(lane,dict): continue
        for section in lane.get('section',[])[:50]:
            if not isinstance(section,dict): continue
            path=[]
            for p in section.get('graphPos',[])[:1500]:
                if not isinstance(p,dict): continue
                try:
                    lon,lat=_valid_coords(p.get('x'),p.get('y'))
                except TransitError:
                    continue
                path.append((lat,lon))
            if len(path)>=2: lines.append(tuple(path))
    return tuple(lines)


class ODsayClient:
    def __init__(self,api_key: str, *,session=None,include_geometry:bool=True,
                 guard: ODsayRequestGuard | None = None):
        if not api_key.strip():
            raise TransitError('ODsay API 키가 없습니다.')
        self.api_key=api_key.strip()
        self.session=session if session is not None else requests
        self.include_geometry=include_geometry
        # 실제 requests 호출은 프로세스에서 키별 공통 가드 사용.
        # 모의 session 기반 기존 단위 시험은 네트워크 호출이 없으므로 가드 비활성.
        self.guard=guard if guard is not None else (get_odsay_guard(self.api_key) if session is None else None)

    def leg(self,start:Point,end:Point)->Leg:
        if start.lat==end.lat and start.lon==end.lon:
            raise TransitUnavailable('동일 위치이므로 대중교통 경로가 필요하지 않습니다.')
        data=_get_safe(self.session, ODSAY_ROUTE_URL, {
            'SX':start.lon,'SY':start.lat,'EX':end.lon,'EY':end.lat,
            'apiKey':self.api_key,'lang':0,
        }, guard=self.guard)
        minutes,fare,transfers,desc,map_obj=parse_odsay_path(data)
        lines=()
        if map_obj and self.include_geometry:
            # 노선 그래픽만 실패하면 시간/요금 결과는 그대로 사용한다.
            try:
                geo=_get_safe(self.session,ODSAY_GEOMETRY_URL,
                              {'mapObject':map_obj,'apiKey':self.api_key,'lang':0},guard=self.guard)
                lines=parse_lane_geometry(geo)
            except TransitError:
                pass
        return Leg(start,end,minutes,fare,transfers,desc,lines)


def build_itinerary(origin_text:str,stores:Iterable[tuple[str,str]],
                    kakao_key:str,odsay_key:str, *, geo=None,route=None,leg_cache=None,
                    point_cache=None,include_geometry:bool=True,allow_partial:bool=False,
                    cache_provider:str='odsay')->Itinerary:
    """선택한 업소 순서대로 [출발지→가게1→가게2...] 대중교통 조회.
    테스트에서는 geo/route를 Mock으로 대체해 실제 외부 호출 없이 검증.
    """
    pairs=list(stores)
    if not 1<=len(pairs)<=16:
        raise TransitError('방문지는 1~16곳을 선택해야 합니다.')
    geocoder=geo if geo is not None else KakaoGeocoder(kakao_key)
    client=route if route is not None else ODsayClient(odsay_key,include_geometry=include_geometry)
    # 위치 좌표도 세션 내에서 캐시하므로 순서 변경 시 재지오코딩하지 않는다.
    origin_key=('origin',origin_text)
    start=point_cache.get(origin_key) if point_cache is not None else None
    if start is None:
        start=geocoder.origin(origin_text)
        if point_cache is not None: point_cache[origin_key]=start
    stops=[start]
    for name,address in pairs:
        key=('place',name,address)
        point=point_cache.get(key) if point_cache is not None else None
        if point is None:
            point=geocoder.store(name,address)
            if point_cache is not None: point_cache[key]=point
        stops.append(point)
    # 호출 비용을 줄이기 위한 세션 내 구간 캐시 (경로 방향과 좌표 함께 키로 사용).
    # API 연동이 정상적일 때만 캐시에 저장; 오류 응답은 저장하지 않는다.
    legs=[]
    for a,b in zip(stops,stops[1:]):
        cache_key=(cache_provider,round(a.lon,6), round(a.lat,6), round(b.lon,6), round(b.lat,6))
        saved=leg_cache.get(cache_key) if leg_cache is not None else None
        if saved is not None:
            leg=saved
        elif allow_partial and straight_distance_m(a,b)<=700:
            # ODsay는 700m 이내 단거리 구간에 -98을 반환할 수 있고,
            # 도보만의 경로는 제공하지 않는다. 별도 추정임을 명확히 표시한다.
            leg=estimated_walk(a,b)
        else:
            try:
                leg=client.leg(a,b)
            except TransitUnavailable as exc:
                # 인근 정류장 부재 등 대중교통 경로가 없는 경우만 짧은
                # 보행 이동으로 제안한다. 장거리는 경로 미확정으로 남긴다.
                if not allow_partial:
                    raise
                if straight_distance_m(a,b)<=2000:
                    leg=estimated_walk(a,b)
                else:
                    leg=Leg(a,b,None,None,0,'대중교통 경로 미확인 · '+str(exc),mode='unknown')
            except TransitError as exc:
                if not allow_partial:
                    raise
                # 인증/네트워크 실패를 도보 가능하다고 오인하지 않는다.
                leg=Leg(a,b,None,None,0,'대중교통 조회 실패 · '+str(exc),mode='unknown')
        # 실패 구간은 다음 시도에서 재조회 가능하도록 캐시하지 않는다.
        if leg_cache is not None and saved is None and leg.mode!='unknown':
            leg_cache[cache_key]=leg
        legs.append(leg)
    return Itinerary(tuple(stops),tuple(legs))
