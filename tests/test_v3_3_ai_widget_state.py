from pathlib import Path


def test_ai_widget_state_updated_before_widgets_exist():
    src = (Path(__file__).resolve().parents[1] / "app" / "main.py").read_text(encoding="utf-8")
    init = src.index("pending_ai=ss.pop('_pending_ai', None)")
    sidebar = src.index("with st.sidebar:")
    submit = src.index("if ai_click:")
    assert init < sidebar < submit
    assert "ss['_pending_ai']=ai" in src[submit:]
    assert "ss['origin_text']=ai.origin" not in src[submit:]
    assert "ss['budget']=ai.budget" not in src[submit:]
    assert "ss['visit_limit']=min((v for v in (3,5,8,12,16) if v>=ai.max_places)" not in src[submit:]
