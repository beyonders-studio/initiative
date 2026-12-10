"""A PDF render past its time limit or its memory bound stops and is refused
with EXPORT_RENDER_FAILED, and the next render still makes a PDF."""

import json

import pytest

from app.core.messages import ExportMessages
from app.services.export import typst_pool
from app.services.export.engine import ExportError
from app.services.export.local_backend import FONTS_DIR, resolve_template


@pytest.fixture(autouse=True)
def _fresh_pool():
    # The pool reads its bounds as it starts.
    typst_pool.shutdown()
    yield
    typst_pool.shutdown()


def _table(rows: int) -> bytes:
    columns = [{"key": f"c{i}", "label": f"Column {i}"} for i in range(8)]
    data = {
        "title": "Tasks",
        "columns": columns,
        "rows": [{c["key"]: "lorem ipsum dolor sit amet" for c in columns}] * rows,
    }
    return typst_pool.compile(
        str(resolve_template("data-table")),
        guild_id=1,
        user_id=1,
        format="pdf",
        sys_inputs={"data": json.dumps(data)},
        font_paths=[str(FONTS_DIR)],
        ignore_system_fonts=True,
    )


@pytest.mark.parametrize(
    "bound", [("TIME_MS", 100), ("ADDRESS_SPACE_BYTES", 400 * 1024**2)]
)
def test_a_render_past_its_bound_is_refused_and_the_next_renders(monkeypatch, bound):
    monkeypatch.setattr(typst_pool, *bound)

    with pytest.raises(ExportError) as refused:
        _table(5000)

    assert (refused.value.code, refused.value.status_code) == (
        ExportMessages.EXPORT_RENDER_FAILED,
        503,
    )
    monkeypatch.undo()
    typst_pool.shutdown()
    assert _table(1).startswith(b"%PDF")
