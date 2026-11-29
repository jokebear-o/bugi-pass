"""Kakao Map 대중교통 경로 조회 어댑터 (v3.14, 실 API 검증 전).

공식 문서: https://developers.kakao.com/docs/ko/kakaomap/rest-api
- 요청: WGS84 출발·도착 경도(x), 위도(y)
- totalTime: 초 -> 사용자 표시 분으로 올림
- fare: value가 없고 변동 범위만 있으면 요금을 임의 확정하지 않음
- path.points: 실제 API 반환 노선만 지도에 표시
인증키 및 원본 요청 URL은 예외·로그에 노출하지 않는다.
"""
from __future__ import annotations

import math
from urllib.parse import urlsplit

import requests

from services.transit import (Point, Leg, TransitError, TransitUnavailable,
                              _valid_coords)

KAKAO_TRANSIT_URL='https://dapi.kakao.com/v2/routing/publictraffic'
_NO_ROUTE={'STARTNODES_NULL', 'ENDNODES_NULL', 'EQUAL_POINTS', 'NO_RESULTS'}


def _nonnegative_int(value):
    if type(value) is int and value >= 0:
        return value
    return None


def _safe_kakaomap_link(value):
    if not isinstance(value,str):
        return None
    try:
        u=urlsplit(value)
        if (u.scheme=='https' and u.hostname=='map.kakao.com' and not u.username and not u.password):
            return value
    except (ValueError,TypeError):
        pass
    return None


def parse_kakao_transit(payload:dict, start:Point, end:Point, *, include_geometry=True)->Leg:
    """Kakao 응답을 기존 Leg 계약으로 변환. 사라진 정보는 임의 생성 금지."""
    if not isinstance(payload,dict):
        raise TransitError('카카오 경로 API 응답 형식이 올바르지 않습니다.')
    status=payload.get('status')
    if status in _NO_ROUTE:
        raise TransitUnavailable(f'카카오에서 이 구간의 대중교통 경로를 찾지 못했습니다({status}).')
    if status!='OK':
        raise TransitError('카카오 대중교통 경로를 조회할 수 없습니다. 요청 조건을 확인해 주세요.')
    routes=payload.get('routes')
    if not isinstance(routes,list) or not routes:
        raise TransitUnavailable('카카오가 대중교통 경로를 반환하지 않았습니다.')

    for route in routes:
        if not isinstance(route,dict):
            continue
        prop=route.get('properties')
        if not isinstance(prop,dict):
            continue
        seconds=_nonnegative_int(prop.get('totalTime'))
        if seconds is None or seconds==0:
            continue
        minutes=max(1,math.ceil(seconds/60))
        transfer=_nonnegative_int(prop.get('transfers'))
        transfer=transfer if transfer is not None else 0
        fare_info=prop.get('fare')
        fare=None
        if isinstance(fare_info,dict):
            fare=_nonnegative_int(fare_info.get('value'))
            if fare is None:
                mn=_nonnegative_int(fare_info.get('min'))
                mx=_nonnegative_int(fare_info.get('max'))
                if mn is not None and mx==mn:
                    fare=mn
        desc=[]
        polylines=[]
        steps=route.get('steps')
        for step in steps if isinstance(steps,list) else []:
            if not isinstance(step,dict):
                continue
            sp=step.get('properties')
            if not isinstance(sp,dict):
                continue
            kind=sp.get('type')
            if kind in ('BUS','SUBWAY'):
                vehicles=sp.get('vehicles')
                names=[]
                for car in vehicles if isinstance(vehicles,list) else []:
                    if isinstance(car,dict) and isinstance(car.get('name'),str):
                        name=car['name'].strip()
                        if name and name not in names: names.append(name[:40])
                text=('버스' if kind=='BUS' else '지하철')
                if names: text+=': '+ '/'.join(names[:2])
                if text not in desc: desc.append(text)
            path=step.get('path')
            if include_geometry and isinstance(path,dict) and isinstance(path.get('points'),list):
                points=[]
                # 대용량 좌표를 과도하게 화면에 전달하지 않음
                for item in path['points'][:1200]:
                    if not isinstance(item,(list,tuple)) or len(item)!=2:
                        continue
                    try:
                        lon,lat=_valid_coords(item[0],item[1])
                    except TransitError:
                        continue
                    points.append((lat,lon))
                if len(points)>1:
                    polylines.append(tuple(points))
        description=' → '.join(desc[:10]) if desc else '카카오맵 제공 대중교통 경로'
        if fare is None:
            description+=' · 요금 미확정'
        landing=(payload.get('properties') or {}).get('landingURL') if isinstance(payload.get('properties'),dict) else None
        return Leg(start,end,minutes,fare,transfer,description,tuple(polylines),
                   mode='transit',provider='kakao',route_url=_safe_kakaomap_link(landing))
    raise TransitError('카카오 경로 응답에 유효한 이동시간 정보가 없습니다.')


class KakaoTransitClient:
    def __init__(self, api_key:str, *, session=None, include_geometry=True):
        if not isinstance(api_key,str) or not api_key.strip():
            raise TransitError('카카오 REST API 키가 없습니다.')
        self.api_key=api_key.strip()
        self.session=session if session is not None else requests
        self.include_geometry=include_geometry

    def leg(self,start:Point,end:Point)->Leg:
        if start.lat==end.lat and start.lon==end.lon:
            raise TransitUnavailable('동일 위치로 대중교통 이동이 필요하지 않습니다.')
        try:
            response=self.session.get(KAKAO_TRANSIT_URL,
                headers={'Authorization':'KakaoAK '+self.api_key},
                params={'start_x':start.lon,'start_y':start.lat,
                        'end_x':end.lon,'end_y':end.lat,'input_coord':'WGS84'},
                timeout=12)
            if response.status_code==429:
                raise TransitError('카카오맵 경로 API 호출량 제한(HTTP 429). 이용 현황을 확인해 주세요.')
            response.raise_for_status()
            payload=response.json()
        except TransitError:
            raise
        except (requests.RequestException,ValueError,TypeError):
            raise TransitError('카카오맵 경로 API 연결에 실패했습니다. REST API 키 권한과 쿼터를 확인해 주세요.') from None
        return parse_kakao_transit(payload,start,end,include_geometry=self.include_geometry)
