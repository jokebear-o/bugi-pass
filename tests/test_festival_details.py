import pytest
from services.culture import festival_hours, tour_links, SOURCE_LINKS


@pytest.mark.parametrize(('raw', 'expected'), [
    ('평일 16:00~~22:00- 주말/크리스마스시즌 11:00~~22:00',
     '평일 16:00~22:00\n주말/크리스마스시즌 11:00~22:00'),
    ('9:00 - 18:00', '9:00~18:00'),
    ('평일 10:00~12:00<br />주말 별도 공지', '평일 10:00~12:00\n주말 별도 공지'),
    ('11-26 ~ 12-25', '11-26 ~ 12-25'),
    (None, ''),
])
def test_hours(raw, expected):
    assert festival_hours(raw) == expected


def test_links_keep_distinct_destinations():
    url = 'https://example.org/show?a=1&b=2'
    assert tour_links({'homepage': "<a href='https://example.org/show?a=1&amp;b=2'>행사</a>",
                       'eventhomepage': url, 'bookingplace': 'https://example.org/book'}) == [
        {'name': '행사 공식 홈페이지', 'url': url},
        {'name': '예약·예매처', 'url': 'https://example.org/book'}]


@pytest.mark.parametrize('raw', [SOURCE_LINKS['한국관광공사'], '현장 예매', 'https://',
                         "<a href='javascript:void(0)'>행사</a>", 'https://user@wrong.org',
                         'http://[invalid', 'https://example.org:bad/festival'])
def test_missing_or_invalid_link(raw):
    assert tour_links({'homepage': raw}) == []
