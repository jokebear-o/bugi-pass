"""NFR-005 v3.13 안전 진단: 실측 전 명시 승인, 한 번 최대 3개 구간.

실행 예:
  py check_nfr005_v313.py                   # API 요청 없이 설정 안내
  py check_nfr005_v313.py --live --start 1  # 1~3번 구간만 직접 조회

주의: ODsay 서비스 정책에 일일/초당 한도가 있으며 대량/분석 목적 사용은 사전 협의가
필요할 수 있습니다. 동일 표본에 대한 무조건 반복 시험을 피하세요.
"""
from __future__ import annotations

import argparse
import csv
import os
import time
from datetime import datetime
from itertools import permutations
from pathlib import Path

from dotenv import load_dotenv

ROOT=Path(__file__).resolve().parent
PLACES=('서면역','하단역','해운대역','부산시청','국제시장')
PAIRS=list(permutations(PLACES,2))
COLUMNS=('시각','시험번호','출발','도착','판정','시간_분','1인운임_원','사유')


def main(args=None):
    parser=argparse.ArgumentParser(description='NFR-005 v3.13 안전 실측 (최대 3구간/회)')
    parser.add_argument('--live',action='store_true',help='명시적으로 실제 API 호출 허용')
    parser.add_argument('--start',type=int,default=1,help='시작 번호 (1~20)')
    parser.add_argument('--count',type=int,default=3,help='이번 회차 조회 개수 (1~3)')
    options=parser.parse_args(args)
    if not (1<=options.start<=20 and 1<=options.count<=3 and options.start+options.count-1<=20):
        parser.error('--start/--count는 1~20 범위의 최대 3구간이어야 합니다.')
    selected=list(enumerate(PAIRS,1))[options.start-1:options.start-1+options.count]
    print('=== v3.13 NFR-005 안전 진단 ===')
    print('이번 구간:', ', '.join(f'{i} {a}→{b}' for i,(a,b) in selected))
    if not options.live:
        print('API 호출 없음. ODsay LAB 잔여 호출량·허용 범위를 확인한 뒤 --live를 지정하세요.')
        return 0
    load_dotenv(ROOT/'.env',override=True)
    kakao=os.getenv('KAKAO_REST_API_KEY','').strip()
    odsay=os.getenv('ODSAY_API_KEY','').strip()
    if not (kakao and odsay):
        print('.env의 카카오/ODsay 키 설정이 필요합니다. 키는 출력하거나 공유하지 마세요.')
        return 2
    from services.transit import KakaoGeocoder, ODsayClient, TransitError, TransitRateLimited
    geo=KakaoGeocoder(kakao)
    try:
        points={name:geo.origin(name) for pair in selected for name in pair}
    except TransitError as exc:
        print('위치 조회 실패: ',str(exc))
        return 2
    client=ODsayClient(odsay,include_geometry=False)
    filename=ROOT/f'nfr005_v313_{datetime.now():%Y%m%d_%H%M%S_%f}_batch{options.start}.csv'
    success=fail=0
    with filename.open('x',newline='',encoding='utf-8-sig') as f:
        writer=csv.writer(f)
        writer.writerow(COLUMNS)
        for idx,(a,b) in selected:
            reason=''
            minutes=fare=''
            try:
                leg=client.leg(points[a],points[b])
                minutes,fare=leg.minutes,leg.fare
                status='성공';success+=1
            except TransitRateLimited as exc:
                status='실패';fail+=1;reason=str(exc)
                writer.writerow([datetime.now().astimezone().isoformat(timespec='seconds'),idx,a,b,status,minutes,fare,reason])
                f.flush()
                print(f'{idx}: {a} → {b}: 호출 제한 감지 · 후속 구간은 실행하지 않음')
                break
            except TransitError as exc:
                status='실패';fail+=1;reason=str(exc)
            writer.writerow([datetime.now().astimezone().isoformat(timespec='seconds'),idx,a,b,status,minutes,fare,reason]);f.flush()
            print(f'{idx}: {a} → {b}: {status} {reason}')
    print(f'실제 호출 결과: 성공 {success}, 실패 {fail} (선택한 {options.count}구간 중).')
    print('측정 파일:',filename.name)
    print('주의: 회차별 테스트는 원본 v3.12의 연속 20회 시험과 호출 조건이 달라 직접 비교할 수 없습니다.')
    return 0


if __name__=='__main__':
    raise SystemExit(main())
