"""부산 문화행사: 부산 전시, KOPIS 공연, 관광공사 축제/체험.

정확한 비용·회차·주소·예매링크가 없는 경우 추측하지 않는다.
각 소스는 독립적이며 API 인증 실패는 다른 소스를 중단시키지 않는다.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from datetime import date, datetime, timedelta
from urllib.parse import unquote
from xml.etree import ElementTree as ET
import re
import requests
from html import unescape
from urllib.parse import urlparse

BUSAN_EXHIBIT_URL = 'https://apis.data.go.kr/6260000/BusanCultureExhibitService/getBusanCultureExhibit'
KOPIS_URL = 'https://kopis.or.kr/openApi/restful/pblprfr'
# 2026-11-22 Windows 실측: 동일 요청에 기본 requests 헤더는 HTTP 400,
# 다음 Accept/User-Agent 조합은 HTTP 200 및 정상 XML을 반환함.
# 운영 환경 실측 전까지 성공한 진단기의 헤더값을 그대로 유지한다.
KOPIS_HEADERS = {
    'Accept': 'application/xml, text/xml;q=0.9, */*;q=0.5',
    'User-Agent': 'BugiPass-Local-Diagnostic/1.0',
}

TOUR_URL = 'https://apis.data.go.kr/B551011/KorService2/searchFestival2'
SOURCE_LINKS = {
    '부산시 전시': 'https://www.data.go.kr/data/15063737/openapi.do',
    'KOPIS 공연': 'https://kopis.or.kr/',
    '한국관광공사': 'https://www.data.go.kr/data/15101578/openapi.do',
}

class CultureError(RuntimeError):
    pass

@dataclass(frozen=True)
class Event:
    key: str
    title: str
    category: str
    venue: str
    address: str
    start: str
    end: str
    cost_status: str  # free / paid_unknown / unknown
    source: str
    source_url: str
    image_url: str = ''
    detail_id: str = ''

    def as_place(self) -> dict:
        # 공연장 명칭만 알면 경로조회 전에 실제 주소 여부를 확인해야 한다.
        return {'key': self.key, 'kind': 'event', 'name': self.title,
                'district': '부산', 'category': self.category,
                'address': self.address, 'venue': self.venue,
                'source': self.source, 'map_url': self.source_url,
                'start': self.start, 'end': self.end,
                'cost_status': self.cost_status,
                'image_url': self.image_url, 'detail_id': self.detail_id}


def normal_date(raw: str | None) -> str:
    if not raw:
        return ''
    s = str(raw).strip()
    match = re.search(r'(\d{4})[.\-/년\s]*(\d{1,2})[.\-/월\s]*(\d{1,2})', s)
    if not match:
        return ''
    try:
        return date(*map(int, match.groups())).isoformat()
    except ValueError:
        return ''


def active_on(event: Event, day: date) -> bool:
    # 알 수 없는 날짜는 코스용 추천 데이터로 채택하지 않는다.
    if not event.start or not event.end:
        return False
    return event.start <= day.isoformat() <= event.end


def _get_xml(session, url, params: dict, *, headers: dict | None=None) -> ET.Element:
    try:
        request_kwargs = {'params': params, 'timeout': 12}
        if headers is not None:
            request_kwargs['headers'] = headers
        res = session.get(url, **request_kwargs)
        res.raise_for_status()
        root = ET.fromstring(res.content)
        # 공공데이터 오류 페이로드를 빈 목록으로 오해하지 않는다.
        result_code = root.findtext('.//resultCode')
        if result_code and result_code not in ('00', '0', '0000'):
            raise CultureError('문화행사 API 접근이 거부되었거나 응답 오류가 발생했습니다.')
        if root.tag.lower().endswith('openapi_serviceresponse') or root.find('.//returnAuthMsg') is not None:
            raise CultureError('문화행사 API 이용 승인을 확인해 주세요.')
        return root
    except requests.HTTPError as exc:
        status = getattr(getattr(exc, 'response', None), 'status_code', '미확인')
        raise CultureError(f'API 서버가 요청을 거부했습니다 (HTTP {status}).') from None
    except requests.RequestException:
        raise CultureError('문화행사 API 통신에 실패했습니다.') from None
    except ET.ParseError:
        raise CultureError('문화행사 API가 읽을 수 없는 XML을 반환했습니다.') from None


def _extract_items(root: ET.Element) -> list[ET.Element]:
    # 부산/관광공사 응답 item, KOPIS db 모두 처리
    return root.findall('.//item') or root.findall('.//db')


def _value(el: ET.Element, *fields: str) -> str:
    for f in fields:
        value = el.findtext(f)
        if value and value.strip():
            return value.strip()
    return ''


def parse_busan_exhibits(root: ET.Element, day: date) -> list[Event]:
    events = []
    for idx, item in enumerate(_extract_items(root)):
        title = _value(item, 'title')
        start, end = normal_date(_value(item, 'op_st_dt')), normal_date(_value(item, 'op_ed_dt'))
        venue = _value(item, 'place_nm')
        if not title or not venue:
            continue
        free = _value(item, 'pay_at').upper()
        event = Event(
            'exhibit:' + (_value(item,'res_no') or f'{idx}_{title}'), title, '전시', venue, '',
            start, end, 'free' if free == 'N' else ('paid_unknown' if free == 'Y' else 'unknown'),
            '부산시 전시', SOURCE_LINKS['부산시 전시'])
        if active_on(event, day):
            events.append(event)
    return events


def fetch_busan_exhibits(key: str, day: date, *, session=requests,
                         max_pages: int=5, stats: dict | None=None) -> list[Event]:
    if not key.strip():
        raise CultureError('공공데이터 인증키가 없습니다.')
    found: dict[str,Event] = {}
    received=0
    earliest=''
    latest=''
    total=0
    for page in range(1,max_pages+1):
        root = _get_xml(session, BUSAN_EXHIBIT_URL,
                        {'ServiceKey': unquote(key.strip()), 'pageNo': page, 'numOfRows': 100})
        records = _extract_items(root)
        received += len(records)
        for item in records:
            start = normal_date(_value(item, 'op_st_dt'))
            end = normal_date(_value(item, 'op_ed_dt'))
            if start and (not earliest or start<earliest): earliest=start
            if end and end>latest: latest=end
        for ev in parse_busan_exhibits(root, day):
            found[ev.key] = ev
        try:
            total=int(root.findtext('.//totalCount') or 0)
        except ValueError:
            total=0
        if not records or (total and page*100>=total) or (not total and len(records)<100):
            break
    if stats is not None:
        stats.update({'received':received, 'matched':len(found),
                      'earliest':earliest,'latest':latest,
                      'total_count':total, 'sample_capped':bool(total and received < total)})
    return list(found.values())


def parse_kopis_list(root: ET.Element, day: date) -> list[Event]:
    events=[]
    for item in _extract_items(root):
        title = _value(item, 'prfnm')
        ident = _value(item, 'mt20id')
        venue = _value(item, 'fcltynm')
        start = normal_date(_value(item,'prfpdfrom'))
        end = normal_date(_value(item,'prfpdto'))
        if not (title and ident and venue):
            continue
        # KOPIS 목록의 'area'는 부산광역시여야 한다 (가끔 API 지역필터 무시 방어).
        area = _value(item, 'area')
        if area and '부산' not in area:
            continue
        event=Event('kopis:'+ident,title,_value(item,'genrenm') or '공연',venue,'',start,end,
                    'unknown','KOPIS 공연',SOURCE_LINKS['KOPIS 공연'],
                    _value(item,'poster'), ident)
        if active_on(event,day):
            events.append(event)
    return events


def fetch_kopis(key: str, day: date, *,session=requests,
                max_pages: int=3, stats:dict | None=None) -> list[Event]:
    if not key.strip():
        raise CultureError('KOPIS 전용 API 키가 없습니다.')
    found: dict[str,Event]={}
    received=0
    for page in range(1,max_pages+1):
        root=_get_xml(session,KOPIS_URL,{
            'service':key.strip(), 'stdate':day.strftime('%Y%m%d'),
            'eddate':day.strftime('%Y%m%d'), 'cpage':page,'rows':100,'signgucode':'26'},
            headers=KOPIS_HEADERS)
        records=_extract_items(root)
        received += len(records)
        for ev in parse_kopis_list(root,day):
            found[ev.key]=ev
        if len(records)<100:
            break
    if stats is not None:
        stats.update({'received':received, 'matched':len(found)})
    return list(found.values())


def parse_tour_festivals(payload: dict, day: date) -> list[Event]:
    try:
        items=payload['response']['body']['items']['item']
    except (KeyError,TypeError):
        return []
    if isinstance(items,dict):
        items=[items]
    found=[]
    for item in items if isinstance(items,list) else []:
        if not isinstance(item,dict):
            continue
        title=str(item.get('title') or '').strip()
        ident=str(item.get('contentid') or '').strip()
        start=normal_date(item.get('eventstartdate'))
        end=normal_date(item.get('eventenddate'))
        venue=str(item.get('addr1') or '').strip()
        if not (title and ident and venue and venue.startswith('부산')):
            continue
        ev=Event('tour:'+ident,title,'축제·체험',venue,venue,start,end,'unknown',
                 '한국관광공사',SOURCE_LINKS['한국관광공사'],str(item.get('firstimage') or ''),ident)
        if active_on(ev,day):
            found.append(ev)
    return found


def fetch_tour(key: str, day: date, *,session=requests,
               max_pages:int=3, lookback_days:int=180,
               stats:dict | None=None) -> list[Event]:
    """진행 중인 행사도 수집한다.

    TourAPI의 eventStartDate는 조회 시작 조건이므로 선택 날짜만
    사용하면 이전에 시작한 장기 축제를 놓칠 수 있다.
    과거 기간부터 목록을 조회하고 실제 행사 날짜로 최종 필터링한다.
    """
    if not key.strip():
        raise CultureError('공공데이터 인증키가 없습니다.')
    query_start=day-timedelta(days=lookback_days)
    # 최신 국문 TourAPI 4.0 검색 규격: eventStartDate / eventEndDate와
    # 법정동 시도코드(lDongRegnCd=26). 기존 areaCode=6은 이 조회의
    # 최신 문서에 없는 레거시 검색조건으로, 0건 원인이 될 수 있다.
    query_end=day+timedelta(days=90)
    found:dict[str,Event]={}
    received=0
    earliest=''
    latest=''
    page_size=300
    total=0
    for page in range(1,max_pages+1):
        try:
            response=session.get(TOUR_URL,params={
                'serviceKey':unquote(key.strip()),'MobileOS':'ETC','MobileApp':'BugiPass',
                '_type':'json','eventStartDate':query_start.strftime('%Y%m%d'),
                'eventEndDate':query_end.strftime('%Y%m%d'),
                'lDongRegnCd':'26',
                'numOfRows':page_size,'pageNo':page},timeout=12)
            response.raise_for_status()
            payload=response.json()
        except (requests.RequestException,ValueError):
            raise CultureError('관광공사 행사정보 조회 실패: HTTP 또는 JSON 응답을 확인해 주세요.') from None
        if str(payload.get('response',{}).get('header',{}).get('resultCode','0000')) not in ('0000','00','0'):
            raise CultureError('관광공사 API가 조회를 거부했습니다. 활용신청 상태를 확인해 주세요.')
        body=payload.get('response',{}).get('body',{})
        raw_items=body.get('items') or {}
        items=raw_items.get('item',[]) if isinstance(raw_items,dict) else []
        if isinstance(items,dict):items=[items]
        if not isinstance(items,list):items=[]
        received+=len(items)
        for item in items:
            if not isinstance(item,dict):continue
            a=normal_date(item.get('eventstartdate'))
            b=normal_date(item.get('eventenddate'))
            if a and (not earliest or a<earliest): earliest=a
            if b and b>latest:latest=b
        for ev in parse_tour_festivals(payload,day):
            found[ev.key]=ev
        try: total=int(body.get('totalCount') or 0)
        except (ValueError,TypeError):total=0
        if not items or (total and page*page_size>=total) or (not total and len(items)<page_size):
            break
    if stats is not None:
        stats.update({'received':received,'matched':len(found),
                      'earliest':earliest,'latest':latest,
                      'total_count':total, 'sample_capped':bool(total and received < total),
                      'query_start':query_start.isoformat(),
                      'query_end':query_end.isoformat(),
                      'region_code':'26'})
    return list(found.values())


def fetch_kopis_detail(key: str, ident: str, *,session=requests) -> dict:
    """진짜 예매 URL·가격·공연시간을 확인할 때만 상세 API 요청."""
    if not re.fullmatch(r'[A-Za-z0-9_-]{3,40}',ident):
        raise CultureError('올바르지 않은 공연 번호입니다.')
    if not key.strip():
        raise CultureError('KOPIS API 키가 없습니다.')
    root=_get_xml(session,KOPIS_URL+'/'+ident,{'service':key.strip()}, headers=KOPIS_HEADERS)
    db=root.find('.//db')
    if db is None:
        raise CultureError('해당 공연의 상세정보가 없습니다.')
    links=[]
    for p in db.findall('.//relate'):
        nm=_value(p,'relatenm')
        url=_value(p,'relateurl')
        if url.startswith('https://') or url.startswith('http://'):
            links.append({'name':nm or '관련 사이트', 'url':url})
    return {'time':_value(db,'dtguidance'), 'price_text':_value(db,'pcseguidance'),
            'links':links, 'duration':_value(db,'prfruntime'),
            'age':_value(db,'prfage'), 'venue':_value(db,'fcltynm')}


def parse_ticket_prices(text: str) -> tuple[int,int] | None:
    """공식 KOPIS 가격안내에서 명시된 원 단위 금액만 추출.
    숫자가 없으면 예측하지 않는다. 좌석 이용가능 여부/할인 적용을 뜻하지 않는다.
    """
    if not isinstance(text,str) or not text.strip():
        return None
    amounts=[]
    for m in re.finditer(r'(?<!\d)(\d{1,3}(?:,\d{3})+|\d{4,8})\s*원',text):
        amounts.append(int(m.group(1).replace(',','')))
    for m in re.finditer(r'(?<!\d)(\d+(?:\.\d+)?)\s*만\s*원',text):
        amounts.append(round(float(m.group(1))*10000))
    if not amounts:
        if re.fullmatch(r'\s*(전석\s*)?(무료|0원)\s*',text):
            return (0,0)
        return None
    return (min(amounts),max(amounts))


def _tour_item(payload: dict) -> dict:
    try:
        raw=payload['response']['body']['items']['item']
        if isinstance(raw,list):return raw[0] if raw and isinstance(raw[0],dict) else {}
        return raw if isinstance(raw,dict) else {}
    except (KeyError,TypeError,IndexError):return {}


def _plain_html(value: object, limit: int=850) -> str:
    text=unescape(re.sub(r'<[^>]+>',' ',str(value or '')))
    text=re.sub(r'\s+', ' ', text).strip()
    return text[:limit]


def festival_hours(value: object) -> str:
    """Keep source labels and separate time slots before rendering as plain text."""
    text = unescape(str(value or ''))
    text = re.sub(r'<(?:br\b[^>]*|/p|/li)>', '\n', text, flags=re.I)
    text = re.sub(r'<[^>]+>', ' ', text)
    text = re.sub(r'(\d{1,2}:\d{2})[ \t]*[~～〜–—-]+[ \t]*(?=\d{1,2}:\d{2})', r'\1~', text)
    text = re.sub(r'(\d{1,2}:\d{2})[ \t]*[-•;|][ \t]*(?=[가-힣A-Za-z])', r'\1\n', text)
    return '\n'.join(' '.join(line.split()) for line in text.splitlines() if line.strip())


def tour_links(fields: dict) -> list[dict]:
    from html.parser import HTMLParser

    class Links(HTMLParser):
        def __init__(self):
            super().__init__()
            self.urls = []
            self.in_anchor = False

        def handle_starttag(self, tag, attrs):
            if tag == 'a':
                self.in_anchor = True
                href = dict(attrs).get('href')
                if href:
                    self.urls.append(href.strip())

        def handle_endtag(self, tag):
            if tag == 'a':
                self.in_anchor = False

        def handle_data(self, data):
            if self.in_anchor:
                return
            self.urls.extend(u.rstrip('.,') for u in re.findall(r"""https?://[^\s<>"']+""", data))

    links = []
    seen = set()
    for field, label in [('homepage', '행사 공식 홈페이지'), ('eventhomepage', '행사 공식 페이지'),
                         ('bookingplace', '예약·예매처')]:
        parser = Links()
        parser.feed(str(fields.get(field) or ''))
        parser.close()
        for url in parser.urls:
            try:
                parts = urlparse(url)
                _ = parts.port  # Reject malformed or out-of-range ports.
                if (parts.scheme not in ('http', 'https') or not parts.hostname or
                        parts.username is not None or re.search(r'[\s\\\x00-\x1f\x7f]', url)):
                    continue
            except ValueError:
                continue
            if (parts.hostname.lower() in ('data.go.kr', 'www.data.go.kr') and
                    parts.path.rstrip('/') == '/data/15101578/openapi.do'):
                continue
            if url not in seen:
                links.append({'name': label, 'url': url})
                seen.add(url)
    return links


def fetch_tour_detail(key: str, ident: str, *,session=requests) -> dict:
    """TourAPI 국문 행사(콘텐츠타입 15) 상세. 이용요금 등 누락 가능성을 인정한다."""
    if not key.strip():raise CultureError('한국관광공사 인증키가 없습니다.')
    if not re.fullmatch(r'\d{3,15}',str(ident)):
        raise CultureError('올바르지 않은 관광정보 ID입니다.')
    fields=[]
    errors=[]
    for op in ('detailCommon2','detailIntro2'):
        params={'serviceKey':unquote(key.strip()),'MobileOS':'ETC','MobileApp':'BugiPass',
                '_type':'json','contentId':ident, 'contentTypeId':'15'}
        try:
            response=session.get('https://apis.data.go.kr/B551011/KorService2/'+op,
                                 params=params,timeout=12)
            response.raise_for_status()
            payload=response.json()
            code=str(payload.get('response',{}).get('header',{}).get('resultCode',''))
            if code not in ('0000','00','0'):
                errors.append(op+' 응답 오류')
                continue
            fields.append(_tour_item(payload))
        except (requests.RequestException,ValueError):
            errors.append(op+' 통신 오류')
    if not fields or not any(fields):
        raise CultureError('상세 정보 조회 실패: '+', '.join(errors or ['제공되는 정보 없음']))
    merged={}
    for one in fields:merged.update(one)
    return {'overview':_plain_html(merged.get('overview')),
            'playtime':festival_hours(merged.get('playtime') or merged.get('spendtimefestival')),
            'usetime':_plain_html(merged.get('usetimefestival')),
            'booking':_plain_html(merged.get('bookingplace')),
            'age':_plain_html(merged.get('agelimit')),
            'contact':_plain_html(merged.get('tel')),
            'links':tour_links(merged), 'partial_errors':errors}
