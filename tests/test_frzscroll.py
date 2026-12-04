import pytest
import web.frzscroll as mod

CASES = [
    ("fzr_layer_separate", (1,)),
    ("fzr_col_measure", (1,)),
    ("fzr_row_sync", (1,)),
    ("fzr_scroll_width", (1,)),
    ("fzr_edit_follow", (1,)),
    ("fzr_bound_clamp", (1,)),
    ("load_frzscroll", (1,)),
    ("build_frzscroll", (1,)),
    ("render_frzscroll", (1,)),
    ("validate_frzscroll", (1,)),
    ("metrics_frzscroll", (1,)),
    ("audit_frzscroll", (1,)),
    ("fallback_frzscroll", (1,)),
    ("determinism_frzscroll", (1,)),
    ("replay_frzscroll", (1,)),
]

@pytest.mark.parametrize("fn_name,args", CASES)
def test_contract(fn_name, args):
    fn = getattr(mod, fn_name)
    assert fn(*args) is not None
