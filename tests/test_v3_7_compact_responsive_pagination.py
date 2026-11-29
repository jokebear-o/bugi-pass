"""v3.7: 5건씩 짧은 목록 / 좁은 창에서도 클릭 가능한 태그형 페이지 이동."""
import ast
import re
from pathlib import Path

from services.pagination import clamp_page, page_numbers

APP = (Path(__file__).resolve().parents[1] / 'app' / 'main.py').read_text('utf8')


def load_pager(state, streamlit):
    """설치 없이 페이지 콜백만 격리 실행해 검증."""
    module=ast.parse(APP)
    func=next(node for node in module.body if isinstance(node, ast.FunctionDef)
              and node.name=='show_page_buttons')
    env={'ss':state, 'st':streamlit, 'page_numbers':page_numbers, 'clamp_page':clamp_page}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[func],type_ignores=[])),
                 'show_page_buttons','exec'),env)
    return env['show_page_buttons']


class FakeStreamlit:
    def __init__(self, state, selected):
        self.state=state
        self.selected=selected
        self.options=None
        self.caption_text=None
    def caption(self, txt):
        self.caption_text=txt
    def pills(self, label, options, *, selection_mode, default, key, label_visibility, on_change):
        assert label=='페이지 이동' and selection_mode=='single' and default in options
        self.options=options
        self.state[key]=self.selected
        on_change()


def test_compact_results_show_five_places_and_five_events():
    assert 'per_page=5' in APP
    assert 'event_page_size=5' in APP
    assert 'per_page=15' not in APP
    assert 'event_page_size=12' not in APP


def test_pagination_uses_pills_not_too_many_columns():
    pager=APP[APP.index('def show_page_buttons('):APP.index('def load_event_list(')]
    assert "st.pills('페이지 이동'" in pager
    assert 'columns = st.columns(' not in pager
    assert "'‹'" in pager and "'›'" in pager


def test_click_number_updates_to_exact_page():
    state={'places_page':1}
    fake=FakeStreamlit(state,'7')
    pager=load_pager(state,fake)
    pager(16,7,'places_page','places')
    assert state['places_page']==7
    assert '7' in fake.options and '16' in fake.options


def test_click_arrows_and_clamp():
    state={'places_page':8}
    fake=FakeStreamlit(state,'‹')
    load_pager(state,fake)(20,8,'places_page','places')
    assert state['places_page']==7
    state={'places_page':20}
    fake=FakeStreamlit(state,'›')
    load_pager(state,fake)(20,20,'places_page','places')
    assert state['places_page']==20


def test_compact_card_does_not_add_standalone_map_link_row():
    body=APP[APP.index('for p in candidates[(page-1)*per_page'):APP.index('if candidates:\n            show_page_buttons')]
    assert 'title+=' in body and '[장소 정보]' in body
    assert "st.link_button('장소 정보'" not in body


def test_metadata_markdown_escaping():
    module=ast.parse(APP)
    func=next(node for node in module.body if isinstance(node, ast.FunctionDef)
              and node.name=='md_escape')
    env={'re':re}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[func],type_ignores=[])),
                 'md_escape','exec'),env)
    assert env['md_escape']('카페(서면) *1호*')==r'카페\(서면\) \*1호\*'
