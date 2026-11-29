"""부기패스 v3.14: 카카오맵 기본 경로 및 ODsay 선택 연동.

공공데이터와 실제 API만 사실정보에 사용한다. 실험용 AI 응답은 사실의 원천이 아니다.
"""
from __future__ import annotations

from datetime import date, time
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote_plus, quote

import streamlit as st
from streamlit_folium import st_folium

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.catalog import search_stores, store_filters, get_store_menus
from services.general_places import search_general_places, GeneralPlaceError, GeneralPlace, confirmed_duplicate
from services.places import initialize_demo_db
from services.public_data import has_public_data
from services.public_data_api import ensure_public_data
from services.query_parser import parse_demo, QueryParserError
from services.local_ai import available_models, parse_request, AIError
from services.ai_course_guide_v310 import build_app_guide, render_guide
from services.culture import (fetch_kopis, fetch_tour, fetch_tour_detail,
                              fetch_kopis_detail, parse_ticket_prices, CultureError)
from services.planning import combine_costs, build_schedule
from services.transit import build_itinerary, TransitError, keys_available, KakaoGeocoder, Point, _valid_coords
from services.kakao_transit import KakaoTransitClient
from services.route_map import make_route_map
from services.pagination import clamp_page, page_numbers

st.set_page_config(page_title='부기패스 | 부산 외출 플래너', page_icon='🚌', layout='wide')
st.markdown('''<style>
.block-container {padding-top: 1.3rem; max-width: 1450px;}
h1 {letter-spacing: -0.035em;}
/* 좁은 화면에서 카드/페이지 이동이 지나치게 커지지 않도록 여백 정리 */
[data-testid="stMainBlockContainer"] {padding-bottom: 2rem;}
[data-testid="stPills"] {max-width: 100%;}

[data-testid="stMetricValue"] {font-size: 1.65rem;}
div[data-testid="stVerticalBlockBorderWrapper"] {border-radius: 14px;}
</style>''', unsafe_allow_html=True)

ss=st.session_state
ss.setdefault('visits', [])
ss.setdefault('directory', {})
ss.setdefault('menus', {})
ss.setdefault('results', [])
ss.setdefault('search_categories', [])
ss.setdefault('events', [])
ss.setdefault('route', None)
ss.setdefault('transit_provider','카카오맵 (권장)')
ss.setdefault('route_cache', {})
ss.setdefault('point_cache', {})
ss.setdefault('search_area', '전체')
ss.setdefault('search_query', '')
ss.setdefault('origin_text', '서면역')
ss.setdefault('people', 2)
ss.setdefault('budget', 80000)
ss.setdefault('visit_limit', 8)
ss.setdefault('date', date.today())
ss.setdefault('start_time', time(11,0))
ss.setdefault('_ai_reco', False)
ss.setdefault('places_page', 1)
ss.setdefault('events_page', 1)

# Streamlit requires widget-backed session-state values to be updated
# before the corresponding widgets are instantiated in each rerun.
# An AI request is made after the sidebar widgets have been rendered,
# so queue its results and apply them at the start of the next run.
pending_ai=ss.pop('_pending_ai', None)
if pending_ai is not None:
    ss['search_area']=pending_ai.area or '전체'
    if pending_ai.visit_date:
        try:
            parsed_day=date.fromisoformat(pending_ai.visit_date)
            if parsed_day >= date.today():ss['date']=parsed_day
        except ValueError:pass
    if pending_ai.departure_time:
        try:ss['start_time']=time.fromisoformat(pending_ai.departure_time)
        except ValueError:pass
    if pending_ai.people is not None:
        ss['people']=pending_ai.people
    ss['_ai_reco']=True
    ss['search_query']=pending_ai.keyword
    if pending_ai.origin:
        ss['origin_text']=pending_ai.origin
    if pending_ai.budget is not None:
        ss['budget']=pending_ai.budget
    ss['visit_limit']=min((v for v in (3,5,8,12,16) if v>=pending_ai.max_places),default=16)
    ss['search_categories']=list(pending_ai.categories)
    ss['_general_fingerprint']=None
    ss['_ai_feedback']=('AI 분석 결과를 적용했어요.' if pending_ai.method=='llm'
                        else '로컬 AI 대신 규칙 기반 검색 조건을 적용했어요.')

BUSAN_DISTRICTS=['강서구','금정구','기장군','남구','동구','동래구','부산진구','북구',
                 '사상구','사하구','서구','수영구','연제구','영도구','중구','해운대구']
CATS=['음식점','한식','중식','일식','양식','분식','카페','베이커리','소품샵','문구점','편집숍','독립서점','관광지','팝업스토어']


def invalidate_route():
    ss['route']=None


def selected_stops()->list[dict]:
    out=[]
    for k in list(ss['visits']):
        d=ss['directory'].get(k)
        if d is not None:
            out.append(d)
    return out


def add_stop(place:dict):
    key=place['key']
    if key in ss['visits']:
        st.toast('이미 코스에 있는 장소예요.')
    elif len(ss['visits'])>=int(ss['visit_limit']):
        st.warning('현재 설정한 방문지 한도에 도달했어요. 최대 16곳까지 변경할 수 있습니다.')
    else:
        ss['visits'].append(key)
        ss['directory'][key]=place
        invalidate_route()
        st.rerun()


def visible_link(url:str)->bool:
    return isinstance(url,str) and url.startswith(('https://','http://'))


def search_page(total: int, page_size: int, page_state: str, signature: tuple) -> tuple[int,int]:
    """Filter/sort changes reset page, but pressing the number buttons does not."""
    total_pages = max(1, (total + page_size - 1) // page_size)
    fp_key = '_' + page_state + '_fingerprint'
    if ss.get(fp_key) != signature:
        ss[fp_key] = signature
        ss[page_state] = 1
    ss[page_state] = clamp_page(ss[page_state], total_pages)
    return ss[page_state], total_pages


def md_escape(value: str) -> str:
    """카카오·공공데이터 장소명을 마크다운에서 문자 그대로 표시."""
    return re.sub(r'([\\`*_{}\[\]()#+.!|><~-])', r'\\\1', str(value))


def show_page_buttons(total_pages: int, current: int, page_state: str, prefix: str) -> None:
    """좁은 창에서도 잘리지 않는 반응형 숫자 페이지 내비게이션.

    기존 다수 st.columns 버튼은 창 폭이 줄면 한 칸이 너무 좁아졌다.
    st.pills는 선택지의 줄바꿈이 가능하므로 별도의 가로 스크롤이 필요 없다.
    """
    if total_pages <= 1:
        return
    numbers = [n for n in page_numbers(total_pages, current) if isinstance(n, int)]
    tokens = ['‹', *(str(n) for n in numbers), '›']
    nav_key = f'_{prefix}_nav_{current}_{total_pages}'

    def navigate() -> None:
        clicked = ss.get(nav_key)
        if clicked == '‹':
            target = current - 1
        elif clicked == '›':
            target = current + 1
        elif clicked is None:
            return
        else:
            target = int(clicked)
        ss[page_state] = clamp_page(target, total_pages)

    st.caption(f'페이지 {current} / {total_pages} · 숫자를 누르면 해당 페이지로 이동')
    st.pills('페이지 이동', tokens, selection_mode='single', default=str(current),
             key=nav_key, label_visibility='collapsed', on_change=navigate)


def load_event_list(day: date, data_key: str, kopis_key: str):
    result=[]; errors=[]; report={}
    # 부산시 전시 목록은 조회 범위가 오래되어 최신 방문 행사에 사용하지 않음.
    for name,fn,key in [('KOPIS 공연',fetch_kopis,kopis_key),
                        ('한국관광공사 축제',fetch_tour,data_key)]:
        if not key:
            errors.append(f'{name}: 인증키 없음')
            report[name]={'error':'인증키 없음'}
            continue
        stat={}
        try:
            with st.spinner(name+' 정보 조회 중...'):
                data=fn(key,day,stats=stat)
            result.extend(data)
            report[name]=stat
        except CultureError as exc:
            errors.append(name+': '+str(exc))
            report[name]={'error':str(exc)}
    return result,errors,report


@st.cache_data(ttl=3600,show_spinner=False)
def cached_tour_detail(ident: str):
    return fetch_tour_detail(os.getenv('DATA_GO_KR_SERVICE_KEY',''),ident)


@st.cache_data(ttl=30,show_spinner=False)
def cached_model_names():
    return available_models()

with st.sidebar:
    st.markdown('### 외출 설정')
    ss['date']=st.date_input('방문 날짜',value=ss['date'],min_value=date.today())
    ss['start_time']=st.time_input('출발 예정',value=ss['start_time'],step=1800)
    st.text_input('출발지 · 부산',key='origin_text',placeholder='예: 서면역')
    st.number_input('동행 인원',1,16,key='people')
    st.number_input('보유 예산 · 전체 (원)',0,10000000,step=5000,key='budget')
    st.select_slider('방문지 한도',options=[3,5,8,12,16],key='visit_limit')
    st.caption(f'현재 {len(ss["visits"])} / {ss["visit_limit"]}곳 · 최대 16곳')
    with st.expander('연동 상태 · 출처'):
        st.write('장소: 카카오 로컬, 행안부 착한가격업소')
        st.write('문화: 한국관광공사, KOPIS (연결 상태 확인 필요)')
        st.write('경로: 카카오맵 또는 ODsay / 지도: OpenStreetMap')
        st.caption('각 API는 개별 활용승인이 필요할 수 있습니다.')
        model_names=cached_model_names()
        st.write('로컬 AI: '+(', '.join(model_names[:3]) if model_names else '연결 안 됨'))

st.title('부기패스 🚌')
st.caption('부산의 장소와 문화행사를 발견하고, 이동·시간·예산을 함께 계획하세요.')
feedback=ss.pop('_ai_feedback', None)
if feedback:
    if feedback.startswith('AI 분석'):
        st.success(feedback)
    else:
        st.info(feedback)
# Keep the actual failure reason across st.rerun() so fallback does not mask it.
ai_failure=ss.pop('_ai_failure', None)
if ai_failure:
    st.warning('로컬 AI 진단: ' + ai_failure)

# 실제 데이터/일반 장소는 별개: 한 곳이 실패해도 다른 기능 사용 가능
with st.spinner('장소 자료 확인 중...'):
    sync=ensure_public_data(os.getenv('DATA_GO_KR_SERVICE_KEY',''))
initialize_demo_db()
public_ok=has_public_data()
if not public_ok:
    st.caption('착한가격업소 자료를 불러오지 못했습니다. 일반 장소 검색은 계속 사용할 수 있습니다.')

districts=BUSAN_DISTRICTS
search_cat_choices=CATS + sorted(set(store_filters('public' if public_ok else 'demo')[1])-set(CATS))

with st.container(border=True):
    qcol,btncol=st.columns([6,1.4],vertical_alignment='bottom')
    with qcol:
        query=st.text_input('이런 하루를 원해요',placeholder='토요일 서면에서 무료 전시 보고 카페 들르기. 3만원 이내',key='natural_query')
    with btncol:
        ai_click=st.button('AI 조건 적용',type='primary',use_container_width=True)
    if ai_click:
        try:
            ss.pop('_ai_failure', None)
            ai=parse_request(query,districts,search_cat_choices)
        except AIError as exc:
            ss['_ai_failure']=str(exc)
            st.warning('로컬 AI 진단: ' + str(exc))
            if query.strip():
                try:
                    fallback=parse_demo(query,districts,search_cat_choices)
                    st.info('AI 대신 인식 가능한 검색조건을 적용했습니다. 직접 수정해 주세요.')
                    ai=fallback
                except QueryParserError:
                    ai=None
            else:
                ai=None
        if ai:
            ss['_pending_ai']=ai
            st.rerun()

left,right=st.columns([1.13,1],gap='large')
with left:
    st.subheader('장소 탐색')
    tab_places,tab_events=st.tabs(['맛집 · 카페 · 쇼핑 · 관광','공연 · 전시 · 축제 · 체험'])
    with tab_places:
        with st.form('search_places'):
            area=st.selectbox('부산 지역',['전체',*districts],key='search_area')
            with st.expander('특정 장소·메뉴 직접 검색 (선택)'):
                word=st.text_input('장소·메뉴 검색',key='search_query',placeholder='특정 상호명 또는 메뉴명만 입력하세요')
            cat=st.pills('관심 분야 · 여러 개 선택',search_cat_choices,
                         selection_mode='multi',key='search_categories',
                         help='원하는 분야를 바로 눌러 선택·해제할 수 있어요.')
            c1,c2=st.columns(2)
            kind=c1.selectbox('검색 범위',['전체','착한가격업소만','일반 장소만'])
            order=c2.selectbox('정렬',['관련성순','이름순','착한가격 우선','가격 낮은순','가까운순'])
            submit=st.form_submit_button('장소 검색',type='primary',use_container_width=True)
        cat=list(cat or [])
        fp=(area,word,tuple(cat),kind)
        kakao_key=os.getenv('KAKAO_REST_API_KEY','').strip()
        if kind!='착한가격업소만' and kakao_key and (submit or ss.get('_general_fingerprint')!=fp):
            try:
                general=search_general_places(kakao_key,district=area,categories=cat,keyword=word)
                ss['results']=[{'key':p.key.replace('k:','kakao:'),'kind':'kakao',
                                 'name':p.name,'category':p.category,'district':p.district,
                                 'address':p.address,'source':'카카오 로컬','map_url':p.map_url,
                                 'lat':p.lat,'lon':p.lon} for p in general]
            except GeneralPlaceError as exc:
                ss['results']=[]
                st.warning(str(exc))
            ss['_general_fingerprint']=fp
        candidates=[]
        if public_ok and kind!='일반 장소만':
            public_cats=[c for c in cat if c in store_filters('public')[1]]
            if not cat or public_cats:
                for p in search_stores('public',district=area,categories=public_cats,
                                       keyword=word,limit=300):
                    candidates.append({'key':f'public:{p.id}','kind':'public','id':p.id,
                                      'name':p.name,'category':p.category,'district':p.district,
                                      'address':p.address,'source':'착한가격업소','map_url':'',
                                      'lat':None,'lon':None})
        if kind!='착한가격업소만':
            officials=search_stores('public',limit=300) if public_ok else []
            for p in ss['results']:
                gp=GeneralPlace('k:'+p['key'].split(':')[-1],p['name'],p['category'],p['district'],
                                p['address'],p['map_url'])
                if not confirmed_duplicate(gp,officials):
                    candidates.append(p)
        # 관련성순 기본 화면에서 착한가격업소 300곳이 일반 업소를 가리지 않도록
        # 공공데이터와 카카오 검색 결과를 번갈아 보여 준다.
        if order=='관련성순':
            from itertools import zip_longest
            official=[x for x in candidates if x['kind']=='public']
            general=[x for x in candidates if x['kind']!='public']
            candidates=[p for pair in zip_longest(official,general) for p in pair if p is not None]
        known_prices={}
        if order=='가격 낮은순':
            for p in candidates:
                if p['kind']=='public':
                    prices=[m.price for m in get_store_menus('public',p['id']) if m.price>=0]
                    known_prices[p['key']]=min(prices) if prices else None
            candidates.sort(key=lambda p:(known_prices.get(p['key']) is None, known_prices.get(p['key']) or 0,p['name']))
        elif order=='이름순':
            candidates.sort(key=lambda p:p['name'])
        elif order=='착한가격 우선':
            candidates.sort(key=lambda p:(p['kind']!='public',p['name']))
        elif order=='가까운순':
            # 좌표 미제공 공공데이터의 거리는 추측하지 않음.
            st.caption('가까운순은 좌표가 확인된 일반 장소를 우선 정렬해요. 좌표 없는 장소는 뒤에 표시합니다.')
            # 출발지 좌표는 실제 조회된 경우에만 사용
            origin_coords=ss.get('_origin_coords')
            if origin_coords and ss.get('_origin_coords_text')==ss['origin_text']:
                from math import radians,sin,cos,asin,sqrt
                def dist(p):
                    if p.get('lat') is None or p.get('lon') is None: return float('inf')
                    la1,lo1=origin_coords;la2,lo2=p['lat'],p['lon']
                    x=sin(radians(la2-la1)/2)**2+cos(radians(la1))*cos(radians(la2))*sin(radians(lo2-lo1)/2)**2
                    return 12742*asin(sqrt(x))
                candidates.sort(key=dist)
            else:
                st.caption('거리순 사용을 위해 아래 위치 확인 버튼을 눌러 주세요.')
                if st.button('출발지 위치 확인',key='origin_coords_button'):
                    try:
                        o=KakaoGeocoder(kakao_key).origin(ss['origin_text'])
                        ss['_origin_coords']=(o.lat,o.lon)
                        ss['_origin_coords_text']=ss['origin_text']
                        st.rerun()
                    except TransitError as exc:
                        st.warning(str(exc))
        st.caption(f'불러온 검색 후보 {len(candidates)}곳 · 카카오 결과는 전체 업소가 아닌 일부 후보예요.')
        if ss.get('_ai_reco'):
            st.markdown('##### AI 조건에 맞는 실제 장소 후보')
            st.caption('AI가 해석한 업종·활동 지역을 사용해 카카오·공공데이터에서 조회한 후보예요. 방문지에 자동으로 추가하지 않습니다.')
            if '팝업스토어' in ss.get('search_categories',[]):
                st.caption('팝업 관련 장소명은 개최 날짜를 보장하지 않아요. 공식 행사 기간을 확인한 뒤 방문하세요.')
            if not candidates:
                st.info('조건에 맞는 장소를 찾지 못했어요. 검색지역이나 관심 분야를 조정해 주세요.')
            else:
                for rec in candidates[:min(3,len(candidates))]:
                    title,act=st.columns([4,1.6],gap='small',vertical_alignment='center')
                    title.write('**'+md_escape(rec['name'])+'**  · '+md_escape(rec['district']))
                    act.button('코스 추가',key='rec_'+rec['key'],use_container_width=True,
                               disabled=rec['key'] in ss['visits'] or len(ss['visits'])>=ss['visit_limit'],
                               on_click=add_stop,args=(rec,))
        if not candidates: st.info('검색 결과가 없습니다. 지역이나 검색어를 변경해 보세요.')
        # 한 화면에 5곳만 노출하여 오른쪽 코스 영역도 함께 살펴볼 수 있게 한다.
        per_page=5
        page,total_pages=search_page(len(candidates),per_page,'places_page',
                                     (fp,order))
        for p in candidates[(page-1)*per_page:page*per_page]:
            with st.container(border=True):
                one,two=st.columns([4.6,1.4],gap='small',vertical_alignment='center')
                with one:
                    label=' · 착한가격' if p['kind']=='public' else ''
                    title=f"**{md_escape(p['name'])}**{label}"
                    if visible_link(p.get('map_url','')):
                        url=quote(p['map_url'], safe=':/?&=%#.-_~')
                        title+=f' · [장소 정보]({url})'
                    st.markdown(title)
                    detail=f"{p['category']} · {p['district']} · {p['address']}"
                    if p['key'] in known_prices and known_prices[p['key']] is not None:
                        detail+=f" · 등록 메뉴 최저 {known_prices[p['key']]:,}원 (가격 확인 필요)"
                    st.caption(detail)
                with two:
                    st.button('＋ 추가',key='add_'+p['key'],use_container_width=True,
                              disabled=p['key'] in ss['visits'] or len(ss['visits'])>=ss['visit_limit'],
                              on_click=add_stop,args=(p,))
        if candidates:
            show_page_buttons(total_pages,page,'places_page','places')
    with tab_events:
        st.caption('행사 날짜에 실제 진행 중인 항목만 표시해요. 회차·관람료·예약 여부는 상세 확인이 필요할 수 있습니다.')
        if st.button('선택 날짜의 문화행사 검색',type='primary',use_container_width=True):
            result,errors,report=load_event_list(ss['date'],os.getenv('DATA_GO_KR_SERVICE_KEY',''),
                                                 os.getenv('KOPIS_API_KEY',''))
            ss['events']=result
            ss['event_errors']=errors
            ss['event_report']=report
            ss['events_day']=ss['date']
        if ss.get('events_day')!=ss['date']:
            st.info('선택한 날짜의 문화행사 정보를 검색해 주세요.')
        else:
            for error in ss.get('event_errors',[]):
                st.caption(error)
            with st.expander('데이터 수집 및 날짜 필터 확인'):
                st.caption('원본 수신 건수와 선택 날짜에 실제 진행하는 행사 건수를 구분해요.')
                for src,info in ss.get('event_report',{}).items():
                    if info.get('error'):
                        st.write(f"{src}: 요청 실패 — {info['error']}")
                    else:
                        msg=f"{src}: 원본 {info.get('received',0)}건 → 방문일 해당 {info.get('matched',0)}건"
                        if info.get('earliest') or info.get('latest'):
                            msg+=f" · 수집 자료 기간 {info.get('earliest','미상')} ~ {info.get('latest','미상')}"
                        if info.get('total_count'):
                            msg+=f" · 서버 전체 {info['total_count']}건"
                        if info.get('sample_capped'):
                            msg+=' · 일부 페이지만 조회됨'
                        st.write(msg)
                        if src=='부산시 전시' and info.get('latest') and info['latest']<ss['date'].isoformat():
                            st.caption('이 전시 API에서 조회한 범위에는 선택 날짜에 진행되는 전시가 없습니다. 최신 행사 목록으로 오인하지 않도록 별도 출처를 함께 확인해 주세요.')
            evtypes=['전체','전시','공연','축제·체험']
            evtype=st.selectbox('행사 분류',evtypes)
            freeonly=st.checkbox('무료로 확인된 행사만',value=False)
            search_ev=st.text_input('행사·공연장 검색',key='event_filter')
            events=[ev for ev in ss['events'] if (evtype=='전체' or
                    (evtype=='공연' and ev.source=='KOPIS 공연') or ev.category==evtype) and
                    (not freeonly or ev.cost_status=='free') and
                    (not search_ev or search_ev in ev.title or search_ev in ev.venue)]
            events.sort(key=lambda e:(e.end,e.title))
            st.caption(f'확인된 문화행사 {len(events)}건 · 기간 및 장소 정보 제공 기준')
            if not events: st.info('방문 날짜에 맞는 행사 정보가 없습니다. 위의 데이터 수집·날짜 필터 내역을 확인해 주세요. 행사 데이터가 오래됐거나 실제로 해당 날짜에 진행되는 항목이 없을 수 있습니다.')
            event_page_size=5
            event_page,event_pages=search_page(len(events),event_page_size,'events_page',
                    (ss.get('events_day'),evtype,freeonly,search_ev))
            for ev in events[(event_page-1)*event_page_size:event_page*event_page_size]:
                with st.container(border=True):
                    has_poster=ev.image_url.startswith('https://')
                    if has_poster:
                        pic,info,action=st.columns([1.25,4.2,1.35],gap='small',vertical_alignment='center')
                        with pic:
                            st.image(ev.image_url,width=76)
                    else:
                        info,action=st.columns([4.6,1.4],gap='small',vertical_alignment='center')
                    with info:
                        st.markdown('**'+md_escape(ev.title)+'**')
                        st.caption(f'{ev.category} · {ev.venue} · {ev.start} ~ {ev.end}')
                        price_label={'free':'무료','paid_unknown':'유료 · 금액 미확인','unknown':'관람료 미확인'}[ev.cost_status]
                        st.caption(price_label+' · 자료 제공 · '+ev.source)
                    with action:
                        st.button('＋ 추가',key='add_'+ev.key,use_container_width=True,
                                  disabled=ev.key in ss['visits'] or len(ss['visits'])>=ss['visit_limit'],
                                  on_click=add_stop,args=(ev.as_place(),))
                    with st.expander('상세정보 · 출처 · 예매처'):
                        if ev.source=='KOPIS 공연':
                            if st.button('공연 상세 조회',key='detail_'+ev.key):
                                try:
                                    ss['_detail_'+ev.key]=fetch_kopis_detail(os.getenv('KOPIS_API_KEY',''),ev.detail_id)
                                except CultureError as exc:
                                    st.warning(str(exc))
                            detail=ss.get('_detail_'+ev.key)
                            if detail:
                                for field,lab in [('time','회차'),('price_text','관람료'),('duration','공연시간')]:
                                    if detail.get(field): st.caption(lab+': '+detail[field])
                                for i,link in enumerate(detail.get('links',[])[:3]):
                                    st.link_button('관련 페이지: '+link['name'],link['url'])
                        elif ev.source=='한국관광공사':
                            if st.button('관람·요금·공식 링크 확인',key='tour_detail_'+ev.key):
                                try:
                                    ss['_detail_'+ev.key]=cached_tour_detail(ev.detail_id)
                                except CultureError as exc:st.warning(str(exc))
                            detail=ss.get('_detail_'+ev.key)
                            if detail:
                                st.caption('진행시간')
                                st.text(detail.get('playtime') or '제공된 진행시간이 없습니다.')
                                for field,lab in [('overview','행사 소개'),
                                                  ('usetime','이용요금'),('booking','예약·예매 안내'),
                                                  ('age','관람연령'),('contact','문의')]:
                                    if detail.get(field):st.caption(lab+': '+detail[field])
                                if not detail.get('links'):
                                    st.caption('공식 링크가 제공되지 않았어요.')
                                for link in detail.get('links',[]):
                                    st.link_button(link['name'],link['url'])
                        elif visible_link(ev.source_url):
                            st.link_button('공식 데이터 정보',ev.source_url)
            if any(ev.source=='KOPIS 공연' for ev in ss.get('events',[])):
                st.caption('KOPIS 공연정보 출처: (재)예술경영지원센터 공연예술통합전산망 (www.kopis.or.kr)')
            if events:
                show_page_buttons(event_pages,event_page,'events_page','events')

with right:
    st.subheader('나의 방문 코스')
    stops=selected_stops()
    if not stops:
        st.info('왼쪽에서 장소나 문화행사를 추가하면 여기에서 방문 순서와 비용을 관리할 수 있어요.')
    costs=[]; evidence=[]
    for i,p in enumerate(stops):
        key=p['key']
        with st.expander(f"{i+1:02d}  {p['name']}  ·  {p['category']}",expanded=i<2):
            st.caption(p.get('address') or (p.get('venue','')+' · 주소 확인 필요'))
            c1,c2,c3=st.columns(3)
            if c1.button('↑ 위',key='up_'+key,disabled=i==0):
                ss['visits'][i-1],ss['visits'][i]=ss['visits'][i],ss['visits'][i-1]
                invalidate_route(); st.rerun()
            if c2.button('↓ 아래',key='down_'+key,disabled=i==len(stops)-1):
                ss['visits'][i+1],ss['visits'][i]=ss['visits'][i],ss['visits'][i+1]
                invalidate_route(); st.rerun()
            if c3.button('삭제',key='remove_'+key):
                ss['visits'].remove(key)
                invalidate_route(); st.rerun()
            p['duration_minutes']=st.number_input('체류시간 · 분',min_value=10,max_value=720,step=10,
                                                   value=int(p.get('duration_minutes',60)),key='duration_'+key)
            if p['kind']=='event':
                if p.get('end') and not p['start']<=ss['date'].isoformat()<=p['end']:
                    st.warning('선택 날짜가 행사 기간 밖입니다.')
                p['fixed_start']=st.text_input('공연·체험 고정 시작시간 (선택, HH:MM)',
                                                value=p.get('fixed_start',''),key='fixed_'+key,
                                                placeholder='예: 19:00')
                kopis_detail=ss.get('_detail_'+key) if p['source']=='KOPIS 공연' else None
                official_price=parse_ticket_prices((kopis_detail or {}).get('price_text',''))
                if p.get('cost_status')=='free':
                    st.caption('공식 자료상 무료 관람')
                    cost={'name':p['name'],'min':0,'max':0}
                elif official_price is not None:
                    st.caption(f'KOPIS 가격안내 기준: 1인 {official_price[0]:,}~{official_price[1]:,}원 · 좌석별/할인별 실제 가격 확인')
                    cost={'name':p['name'],'min':official_price[0]*ss['people'],
                          'max':official_price[1]*ss['people']}
                else:
                    st.caption('관람료 미확정 · 예매처/공식 자료를 확인해 주세요.')
                    checked=st.checkbox('가격을 직접 확인했어요',key='event_cost_known_'+key)
                    if checked:
                        low=st.number_input('1인 최소 관람료',0,1000000,step=1000,key='event_min_'+key)
                        high=st.number_input('1인 최대 관람료',min_value=int(low),max_value=1000000,step=1000,
                                             value=int(low),key='event_max_'+key)
                        cost={'name':p['name'],'min':int(low)*ss['people'],'max':int(high)*ss['people']}
                    else:
                        cost={'name':p['name'],'min':None,'max':None}
                if p.get('source')=='KOPIS 공연':
                    detail=ss.get('_detail_'+key)
                    for link in (detail or {}).get('links',[])[:2]:
                        if visible_link(link.get('url','')):
                            st.link_button(link.get('name') or '예매·관련 정보',link['url'])
                st.link_button('행사 장소 찾기', 'https://map.kakao.com/?q='+quote_plus('부산 '+p.get('venue','')))
            else:
                p['fixed_start']=''
                db_menus=get_store_menus('public',p['id']) if p['kind']=='public' else []
                known_price=0; menu_selected=False
                if db_menus:
                    st.caption('공공데이터 등록 메뉴 · 실제 가격은 매장 확인 필요')
                    for menu in db_menus[:12]:
                        aa,bb=st.columns([5,1.3])
                        aa.caption(f'{menu.name} · {menu.price:,}원')
                        qty=bb.number_input('수량',0,30,key=f'qty_{key}_{menu.id}',label_visibility='collapsed')
                        if qty:
                            known_price+=menu.price*int(qty)
                            menu_selected=True
                if menu_selected:
                    cost={'name':p['name'],'min':known_price,'max':known_price}
                else:
                    no_cost=st.checkbox('금전 지출 없음 (관람·구경만)',key='no_cost_'+key)
                    if no_cost:
                        cost={'name':p['name'],'min':0,'max':0}
                    else:
                        estimate=st.checkbox('예상 지출 범위 입력',key='estimate_'+key)
                        if estimate:
                            low=st.number_input('이 장소 최소 지출 · 전체',0,5000000,step=1000,key='min_'+key)
                            high=st.number_input('이 장소 최대 지출 · 전체',min_value=int(low),max_value=5000000,
                                                 value=int(low),step=1000,key='max_'+key)
                            cost={'name':p['name'],'min':int(low),'max':int(high)}
                        else:
                            cost={'name':p['name'],'min':None,'max':None}
                if visible_link(p.get('map_url','')):
                    st.link_button('가게 상세정보',p['map_url'])
                else:
                    st.link_button('지도·매장 정보', 'https://map.kakao.com/?q='+quote_plus(p['name']+' '+p.get('address','')))
            st.link_button('블로그 후기 검색 · 최신 정보 직접 확인',
                'https://search.naver.com/search.naver?where=blog&query='+quote_plus(p['name']+' 부산 후기'))
            costs.append(cost)
            evidence.append({'name':p['name'],'category':p['category'],'source':p['source'],
                             'price':str(cost['min']) if cost['max'] is not None else None,
                             'date':p.get('start',''), 'address':p.get('address',''),
                             'official_info':(ss.get('_detail_'+key) or {}).get('overview','')})
    st.divider()
    st.markdown('#### 이동 경로')
    st.radio('대중교통 경로 제공처', ['카카오맵 (권장)','ODsay (기존)'],
             key='transit_provider',horizontal=True,
             help='카카오맵을 기본으로 사용합니다. ODsay는 직접 선택한 경우에만 호출합니다.')
    route_provider='kakao' if ss['transit_provider'].startswith('카카오') else 'odsay'
    st.caption(('카카오 위치확인 + 카카오맵 실제 대중교통 경로' if route_provider=='kakao'
                else '카카오 위치확인 + ODsay 실제 대중교통 경로')+' · 구간 캐시 재사용')
    current_signature=(route_provider,ss['origin_text'],tuple((p['key'],p.get('address',''),p.get('venue','')) for p in stops))
    if ss.get('route') and ss['route'][0]!=current_signature:
        invalidate_route()
    if st.button('대중교통 경로 계산',disabled=not bool(stops) or not bool(ss['origin_text'].strip()) or not keys_available(route_provider),
                 use_container_width=True):
        try:
            geo=KakaoGeocoder(os.getenv('KAKAO_REST_API_KEY',''))
            # 행사 장소 정보에 주소가 없을 경우, 카카오 키워드 결과의 시설명이
            # 일치하는지 확인한 뒤 결과 주소를 반영한다. 실패 시 사용자에게 안내.
            for p in stops:
                if p['kind']=='event' and not p.get('address'):
                    point=geo.venue(p.get('venue',''))
                    p['address']=point.address
            pairs=[(p['name'],p['address']) for p in stops]
            # 카카오 장소 검색에서 이미 확인된 좌표를 우선 재사용한다.
            # 단순 주소 재검색은 동명 업소가 다른 지점으로 매칭될 수 있다.
            for p in stops:
                if p.get('lat') is not None and p.get('lon') is not None:
                    try:
                        lon,lat=_valid_coords(p['lon'],p['lat'])
                        ss['point_cache'][('place',p['name'],p['address'])]=Point(
                            p['name'],lat,lon,p['address'])
                    except TransitError:
                        pass
            current_signature=(route_provider,ss['origin_text'],tuple((p['key'],p.get('address',''),p.get('venue','')) for p in stops))
            client=(KakaoTransitClient(os.getenv('KAKAO_REST_API_KEY',''),include_geometry=len(stops)<=8)
                    if route_provider=='kakao' else None)
            with st.spinner(f'실제 대중교통 경로 계산 · {len(stops)}개 구간'):
                itinerary=build_itinerary(ss['origin_text'],pairs,os.getenv('KAKAO_REST_API_KEY',''),
                                          os.getenv('ODSAY_API_KEY',''),leg_cache=ss['route_cache'],point_cache=ss['point_cache'],
                                          include_geometry=len(stops)<=8,allow_partial=True,
                                          route=client,cache_provider=route_provider)
            ss['route']=(current_signature,itinerary)
            st.rerun()
        except TransitError as exc:
            st.warning(str(exc))
    itinerary=ss['route'][1] if ss.get('route') and ss['route'][0]==current_signature else None
    if itinerary:
        colx,coly=st.columns(2)
        colx.metric('전체 이동시간',f'{itinerary.total_minutes}분' if itinerary.total_minutes is not None else '미확정')
        coly.metric('교통비 · 1인 기준',f'{itinerary.total_fare:,}원' if itinerary.total_fare is not None else '미확정')
        if any(leg.mode=='walking_estimate' for leg in itinerary.legs):
            st.caption('도보 구간은 실제 길찾기가 아닌 직선거리 기반 예상시간입니다. 도보 경로를 지도에서 확인하세요.')
        if itinerary.unresolved_count:
            st.warning(f'대중교통 경로를 확인하지 못한 구간이 {itinerary.unresolved_count}개 있어요. '
                       '확인된 구간만 표시하며 전체 교통비·소요시간은 확정하지 않습니다.')
            if route_provider=='odsay' and any('호출 제한' in leg.description for leg in itinerary.legs):
                st.info('ODsay 호출 제한(429)을 감지해 추가 연속 요청을 중지했어요. '
                        '확인된 구간 정보는 유지하고 미조회 구간은 미확정으로 남깁니다. '
                        '자동으로 재시도하지 않으니 ODsay LAB 호출량·서비스 상태를 확인한 뒤 다시 계산해 주세요.')
        with st.expander('구간별 경로 상세',expanded=bool(itinerary.unresolved_count)):
            for i,leg in enumerate(itinerary.legs,1):
                interval=((f'{leg.minutes}분' if leg.minutes is not None else '시간 미확정') + ' / ' +
                          (f'{leg.fare:,}원' if leg.fare is not None else '요금 미확정'))
                st.caption(f'{i}. {leg.start.name} → {leg.end.name}: {interval} · {leg.description}')
                if getattr(leg,'route_url',None):
                    st.link_button(f'{i}구간 카카오맵 경로 보기',leg.route_url)
                elif leg.mode!='transit':
                    st.link_button(f'{i}구간 지도 길찾기',
                        'https://map.kakao.com/?sName='+quote_plus(leg.start.name)+'&eName='+quote_plus(leg.end.name))
    else:
        st.caption('아직 확인된 교통 경로가 없습니다. 예산에는 교통비가 미확정으로 남아요.')
    st.markdown('#### 비용 범위')
    reserve=st.number_input('예비비 · 전체 (원)',0,1000000,value=5000,step=1000)
    full_fare=(itinerary.total_fare*ss['people']
               if itinerary and itinerary.total_fare is not None else None)
    known_partial_fare=(itinerary.confirmed_fare*ss['people'] if itinerary else 0)
    combined=combine_costs(costs,fare=full_fare,fare_minimum=known_partial_fare if full_fare is None else 0,
                           reserve=reserve)
    st.metric('확인된 최소 필요 비용',f'{combined.lower:,}원')
    if combined.upper is None:
        st.markdown('**예상 상한: 미확정**')
        st.caption('미확정 항목: '+', '.join(combined.unknown))
    else:
        st.metric('예비비 포함 상한',f'{combined.upper_with_reserve:,}원')
    status=combined.budget_status(ss['budget'])
    if status=='insufficient':
        st.error('확인된 최소 비용만으로 예산을 초과해요.')
    elif status=='risk':
        st.warning('설정한 예상 상한이 예산을 초과해요.')
    elif status=='within':
        st.success('입력한 예상 지출 범위는 예산 안에 들어와요.')
    else:
        st.info('가격·교통비 미확정 항목이 있어 예산 충족 여부는 아직 판단할 수 없어요.')
    st.markdown('#### 방문 일정')
    times=[leg.minutes for leg in itinerary.legs] if itinerary else None
    scheduled=build_schedule(ss['date'],ss['start_time'],stops,times)
    for item in scheduled:
        st.caption(f'{item.arrival:%H:%M}–{item.depart:%H:%M} · {item.name}'+
                   (f' ⚠️ {item.warning}' if item.warning else ''))
    # v3.10: 코스 설명은 검증된 현재 장소·시간·경로·비용 데이터에서만 구성한다.
    # 세션의 구 코스 설명이 방문지/경로/금액 변경 후 남지 않게 서명으로 관리한다.
    guide_stops, guide_context = build_app_guide(
        stops, scheduled, itinerary, costs,
        origin=ss['origin_text'], day=ss['date'].isoformat(), people=int(ss['people']),
        budget=int(ss['budget']), minimum=combined.lower, upper=combined.upper,
        unknown=combined.unknown, reserve=reserve,
        details_by_key={p['key']:ss.get('_detail_'+p['key']) or {} for p in stops},
    ) if stops else ([], None)
    guide_signature=repr((guide_stops,guide_context))
    if ss.get('_ai_guide_signature') != guide_signature:
        ss.pop('ai_explanation',None)
        ss.pop('_ai_guide_llm_used',None)
    if st.button('선택한 장소로 AI 코스 설명',disabled=not bool(stops),use_container_width=True):
        try:
            explanation, ai_used = render_guide(
                guide_stops, guide_context, use_ai=True,
                ollama_url=os.getenv('OLLAMA_URL') or 'http://127.0.0.1:11434',
                model=os.getenv('OLLAMA_MODEL') or 'qwen2.5:3b',
            )
            ss['ai_explanation']=explanation
            ss['_ai_guide_signature']=guide_signature
            ss['_ai_guide_llm_used']=ai_used
        except (ValueError,TypeError) as exc:
            st.warning('코스 설명 입력정보 확인이 필요합니다: '+str(exc))
    if ss.get('ai_explanation') and ss.get('_ai_guide_signature')==guide_signature:
        with st.container(border=True):
            st.markdown(ss['ai_explanation'])
        if ss.get('_ai_guide_llm_used'):
            st.caption('로컬 AI가 제목·도입 문구를 선택했어요. 장소·시간·비용은 조회·입력 자료를 기준으로 구성했어요.')
        else:
            st.caption('AI가 응답하지 않아 확인된 자료로 코스를 정리했어요. 예매·운영·교통정보는 방문 전에 재확인해 주세요.')
    st.markdown('#### 계획 저장')
    export=['부기패스 · 부산 외출 계획',f'날짜: {ss["date"]}',f'출발지: {ss["origin_text"]}',
            f'인원: {ss["people"]}명',f'예산: {ss["budget"]:,}원','']
    for idx,p in enumerate(stops):
        t=scheduled[idx]
        export.append(f'{idx+1}. {p["name"]} ({p.get("address") or p.get("venue") or "주소 미확인"})')
        export.append(f'   예정 {t.arrival:%Y-%m-%d %H:%M} ~ {t.depart:%H:%M}; {t.warning or "시간 검토 필요"}')
        export.append(f'   출처: {p["source"]}')
    export.extend(['',f'최소 확인 비용: {combined.lower:,}원',
                   '예상 상한: '+(f'{combined.upper:,}원' if combined.upper is not None else '미확정'),
                   '비용 미확정: '+(', '.join(combined.unknown) or '없음'),
                   '주의: 방문 전 행사 운영·티켓·메뉴·요금을 반드시 확인하세요.'])
    st.download_button('일정표 TXT 저장',data='\n'.join(export).encode('utf-8-sig'),
                       file_name='bugipass_plan.txt',mime='text/plain',disabled=not bool(stops),
                       use_container_width=True)

if ss.get('route') and selected_stops():
    st.divider()
    st.subheader('방문 경로 지도')
    st_folium(make_route_map(ss['route'][1]),height=410,returned_objects=[],use_container_width=True,key='map_step11')
    st.caption('경로 제공 API가 반환한 실제 노선 좌표만 표시합니다. 지도: OpenStreetMap')
