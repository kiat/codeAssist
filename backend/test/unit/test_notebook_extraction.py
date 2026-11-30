import io
import json
import zipfile

import pytest

from ai_feedback.source_extraction import (
    MAX_NOTEBOOK_FILE_SIZE,
    SourceExtractionError,
    extract_source_from_zip,
    extract_submission_source,
    notebook_to_text,
)


def _notebook(cells, language="python"):
    return json.dumps({
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {"language_info": {"name": language}},
        "cells": cells,
    })


CELLS = [
    {"cell_type": "markdown", "metadata": {}, "source": ["# Stats\n", "Compute the mean."]},
    {
        "cell_type": "code",
        "metadata": {},
        "execution_count": 1,
        "source": ["def mean(xs):\n", "    return sum(xs) / len(xs)\n"],
        "outputs": [
            {"output_type": "display_data", "data": {"image/png": "iVBORw0KGgo" * 1000, "text/plain": ["<Figure>"]}},
            {"output_type": "stream", "name": "stdout", "text": ["SECRET OUTPUT\n"]},
        ],
    },
    {"cell_type": "code", "metadata": {}, "source": "   ", "outputs": []},
    {"cell_type": "raw", "metadata": {}, "source": "ignored"},
]


def test_notebook_to_text_keeps_cells_and_drops_outputs():
    text = notebook_to_text(_notebook(CELLS).encode())
    assert text == (
        "Cell 1 (markdown):\n# Stats\nCompute the mean.\n\n"
        "Cell 2 (code):\n```python\ndef mean(xs):\n    return sum(xs) / len(xs)\n\n```"
    )
    assert "SECRET OUTPUT" not in text
    assert "iVBOR" not in text


def test_notebook_language_comes_from_metadata():
    text = notebook_to_text(_notebook([{"cell_type": "code", "source": "x <- 1"}], language="R"))
    assert "```R\nx <- 1\n```" in text


@pytest.mark.parametrize("raw", [b"not json", b"\xff\xfe", b"[]", json.dumps({"cells": "x"}).encode()])
def test_notebook_to_text_rejects_non_notebooks(raw):
    with pytest.raises(SourceExtractionError, match="not a valid Jupyter notebook"):
        notebook_to_text(raw)


def test_notebook_without_cells_is_rejected():
    with pytest.raises(SourceExtractionError, match="no code or markdown cells"):
        notebook_to_text(_notebook([{"cell_type": "code", "source": ""}]))


def test_notebook_with_too_much_source_is_rejected():
    with pytest.raises(SourceExtractionError, match="too large"):
        notebook_to_text(_notebook([{"cell_type": "code", "source": "x" * 1_100_000}]))


def test_extract_submission_source_reads_a_notebook_file(tmp_path):
    path = tmp_path / "stats.ipynb"
    path.write_text(_notebook(CELLS))
    assert "def mean(xs):" in extract_submission_source(str(path))


def test_large_notebook_file_is_rejected(tmp_path):
    path = tmp_path / "big.ipynb"
    path.write_bytes(b" " * (MAX_NOTEBOOK_FILE_SIZE + 1))
    with pytest.raises(SourceExtractionError, match="too large"):
        extract_submission_source(str(path))


def test_zip_with_a_notebook_and_a_large_output(tmp_path):
    # The notebook is over the 200 KB per-file source limit because of its
    # outputs, but its cells are small, so it still gets AI feedback.
    big_cells = [dict(CELLS[1], outputs=[{"output_type": "stream", "name": "stdout", "text": "y" * 300_000}])]
    path = tmp_path / "submission.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("stats.ipynb", _notebook(big_cells))
        zf.writestr("helper.py", "X = 1")
    text = extract_source_from_zip(str(path))
    assert "File: stats.ipynb\nCell 1 (code):" in text
    assert "File: helper.py" in text
    assert "yyyy" not in text


def test_schema_text_for_a_zip_with_a_notebook():
    from api.schemas import submission_code_as_text

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("stats.ipynb", _notebook(CELLS))
    assert "def mean(xs):" in submission_code_as_text(buf.getvalue())
