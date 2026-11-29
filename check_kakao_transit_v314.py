"""Kakao 대중교통 REST API 사전 점검 (실제 API 호출은 --live 지정 시 1회만).

터미널에 키·전체 URL·원본 응답을 출력하지 않습니다.
"""
from __future__ import annotations
import argparse
import os
from pathlib import Path
from dotenv import load_dotenv
from services.transit import Point, TransitError
from services.kakao_transit import KakaoTransitClient


def main(args=None):
    parser=argparse.ArgumentParser(description='Kakao 대중교통 1회 연결 진단')
    parser.add_argument('--live', action='store_true',help='실제 카카오 경로 API를 1회 호출')
    ns=parser.parse_args(args)
    load_dotenv(Path(__file__).resolve().parent / '.env')
    if not ns.live:
        print('DRY RUN: 실제 API 호출 없음. 호출하려면 --live를 명시하세요.')
        return 0
    key=os.getenv('KAKAO_REST_API_KEY','').strip()
    if not key:
        print('실패: .env에 KAKAO_REST_API_KEY가 설정되지 않았습니다.')
        return 2
    start=Point('서면역 인근',35.158,129.059)
    end=Point('부산시청 인근',35.179,129.075)
    try:
        result=KakaoTransitClient(key,include_geometry=False).leg(start,end)
    except TransitError as exc:
        print('실패:',str(exc))
        return 1
    print('카카오 대중교통 조회: 성공')
    print('구간: 서면역 인근 → 부산시청 인근 (진단용 좌표)')
    print('시간:',f'{result.minutes}분' if result.minutes is not None else '미확정')
    print('요금:',f'{result.fare:,}원' if result.fare is not None else '미확정')
    print('환승:',result.transfers,'회')
    print('노선:',result.description)
    print('공식 경로 링크:', '제공됨' if result.route_url else '없음')
    return 0


if __name__=='__main__':
    raise SystemExit(main())
