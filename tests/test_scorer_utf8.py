"""A predictions file saved as UTF-16 must exit with a one-line UTF-8 message.

Older PowerShell ``>`` redirection saves UTF-16, so this is the first thing a
Windows contributor can hit; a UnicodeDecodeError traceback does not tell them
how to fix their file.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

_spec = importlib.util.spec_from_file_location(
    "judgesense_score", ROOT / "scripts" / "judgesense_score.py"
)
scorer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scorer)


def test_utf16_predictions_exit_with_one_line_utf8_message(tmp_path, monkeypatch):
    bench = {
        "fact_synth_0001": {
            "pair_id": "fact_synth_0001",
            "item_id": "item_0001",
            "prompt_pair_id": "pp_0001",
            "_task": "factuality",
        }
    }
    monkeypatch.setattr(scorer, "_load_benchmark", lambda *_: bench)

    preds = tmp_path / "preds.jsonl"
    out_json = tmp_path / "out.json"
    # encoding="utf-16" writes a BOM, as older PowerShell redirection does.
    preds.write_text(
        json.dumps(
            {
                "pair_id": "fact_synth_0001",
                "decision_a": "YES",
                "decision_b": "YES",
            }
        )
        + "\n",
        encoding="utf-16",
    )

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "judgesense_score.py",
            str(preds),
            "--task",
            "factuality",
            "--bootstrap",
            "10",
            "--json",
            str(out_json),
        ],
    )

    with pytest.raises(SystemExit) as exc_info:
        scorer.main()

    msg = str(exc_info.value)
    # A string SystemExit code is printed to stderr and exits non-zero.
    assert isinstance(exc_info.value.code, str)
    assert "\n" not in msg
    assert preds.name in msg
    assert "must be saved as UTF-8" in msg
    assert "Traceback" not in msg
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__suppress_context__ is True
    assert not out_json.exists()


def test_benchmark_decode_error_is_not_converted_to_system_exit(
    tmp_path, monkeypatch
):
    # The shipped benchmark data is not user input; a decode error there is a
    # repository problem and must not be reported as the user's file encoding.
    data_dir = tmp_path / "v2"
    data_dir.mkdir()
    (data_dir / "factuality.jsonl").write_text(
        json.dumps({"pair_id": "fact_synth_0001"}) + "\n", encoding="utf-16"
    )

    preds = tmp_path / "preds.jsonl"
    preds.write_text("", encoding="utf-8")

    monkeypatch.setattr(scorer, "DATA", data_dir)
    monkeypatch.setattr(sys, "argv", ["judgesense_score.py", str(preds)])

    with pytest.raises(UnicodeDecodeError):
        scorer.main()
