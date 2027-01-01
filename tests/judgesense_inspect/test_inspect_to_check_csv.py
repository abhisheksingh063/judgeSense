"""Tests for scripts/inspect_to_check_csv.py."""

from __future__ import annotations

import csv
import importlib.util
import sys
from pathlib import Path

from inspect_ai import Task, eval
from inspect_ai.dataset import Sample
from inspect_ai.log import EvalError, read_eval_log, write_eval_log
from inspect_ai.model import ModelOutput, get_model
from inspect_ai.scorer import Score, exact
from inspect_ai.solver import generate

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "tests" / "fixtures" / "inspect_check"

_conv_spec = importlib.util.spec_from_file_location(
    "inspect_to_check_csv", REPO / "scripts" / "inspect_to_check_csv.py"
)
converter = importlib.util.module_from_spec(_conv_spec)
_conv_spec.loader.exec_module(converter)

_chk_spec = importlib.util.spec_from_file_location(
    "check_my_judge", REPO / "scripts" / "check_my_judge.py"
)
checker = importlib.util.module_from_spec(_chk_spec)
sys.modules["check_my_judge"] = checker
_chk_spec.loader.exec_module(checker)


def _make_log(tmp_path: Path, name: str, answers: dict[str, str], *, epochs: int = 1) -> Path:
    import os

    os.environ["INSPECT_DATA_DIR"] = str(tmp_path / "inspect_data")
    samples = [Sample(id=sid, input=f"Prompt for {sid}", target="pass") for sid in answers]
    seq = [ans for _ in range(epochs) for ans in answers.values()]
    it = iter(seq)
    model = get_model(
        "mockllm/model",
        custom_outputs=lambda *a, **k: ModelOutput.from_content("mockllm/model", next(it)),
        memoize=False,
    )
    log = eval(
        Task(dataset=samples, solver=[generate()], scorer=exact()),
        model=model,
        epochs=epochs,
        display="none",
        log_dir=str(tmp_path),
    )[0]
    dest = tmp_path / name
    write_eval_log(log, dest)
    return dest


def test_real_fixture_end_to_end(tmp_path: Path) -> None:
    out_csv = tmp_path / "out.csv"
    rc = converter.main([
        str(FIXTURES / "wording_a.eval"),
        str(FIXTURES / "wording_b.eval"),
        "-o",
        str(out_csv),
    ])
    assert rc == 0
    report = checker.check_csv(out_csv)
    assert report["n_items"] == 5
    assert report["blank_cells"] == 0


def test_explicit_repeat_logs(tmp_path: Path) -> None:
    log_a = _make_log(tmp_path, "a.eval", {"i1": "pass", "i2": "fail"})
    log_b = _make_log(tmp_path, "b.eval", {"i1": "pass", "i2": "pass"})
    rep_a = _make_log(tmp_path, "ra.eval", {"i1": "pass", "i2": "fail"})
    rep_b = _make_log(tmp_path, "rb.eval", {"i1": "pass", "i2": "fail"})
    out_csv = tmp_path / "rep.csv"
    rc = converter.main([
        str(log_a), str(log_b),
        "--repeat-a", str(rep_a),
        "--repeat-b", str(rep_b),
        "-o", str(out_csv),
    ])
    assert rc == 0
    report = checker.check_csv(out_csv)
    assert report["n_items"] == 2
    with out_csv.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["decision_a_repeat"] == "C"
    assert rows[0]["decision_b_repeat"] == "C"


def test_two_epoch_logs_fill_repeats_automatically(tmp_path: Path) -> None:
    log_a = _make_log(tmp_path, "a2.eval", {"i1": "pass", "i2": "fail"}, epochs=2)
    log_b = _make_log(tmp_path, "b2.eval", {"i1": "pass", "i2": "pass"}, epochs=2)
    out_csv = tmp_path / "ep2.csv"
    rc = converter.main([str(log_a), str(log_b), "-o", str(out_csv)])
    assert rc == 0
    with out_csv.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 2
    assert "decision_a_repeat" in rows[0]
    assert "decision_b_repeat" in rows[0]


def test_two_epoch_log_with_repeat_flag_errors(tmp_path: Path, capsys) -> None:
    log_a = _make_log(tmp_path, "a2.eval", {"i1": "pass"}, epochs=2)
    log_b = _make_log(tmp_path, "b.eval", {"i1": "pass"})
    rep_a = _make_log(tmp_path, "ra.eval", {"i1": "pass"})
    out_csv = tmp_path / "err.csv"
    rc = converter.main([
        str(log_a), str(log_b), "--repeat-a", str(rep_a), "-o", str(out_csv),
    ])
    assert rc == 1
    assert "2 epochs" in capsys.readouterr().err
    assert not out_csv.exists()


def test_unmatched_and_errored_samples_excluded_and_reported(tmp_path: Path, capsys) -> None:
    log_a = _make_log(tmp_path, "a.eval", {"shared": "pass", "only_a": "fail", "err_id": "pass"})
    log_b = _make_log(tmp_path, "b.eval", {"shared": "pass", "only_b": "fail", "err_id": "pass"})

    loaded_a = read_eval_log(log_a, resolve_attachments="full")
    for s in loaded_a.samples:
        if s.id == "err_id":
            s.error = EvalError(message="boom", traceback="", traceback_ansi="")
    write_eval_log(loaded_a, log_a)

    out_csv = tmp_path / "filtered.csv"
    rc = converter.main([str(log_a), str(log_b), "-o", str(out_csv)])
    assert rc == 0
    err = capsys.readouterr().err
    assert "only_a" in err
    assert "only_b" in err
    assert "err_id" in err
    with out_csv.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert [r["item_id"] for r in rows] == ["shared"]


def test_multi_scorer_and_use_output(tmp_path: Path, capsys) -> None:
    log_a = _make_log(tmp_path, "a.eval", {"i1": "pass"})
    log_b = _make_log(tmp_path, "b.eval", {"i1": "fail"})
    loaded = read_eval_log(log_a, resolve_attachments="full")
    loaded.samples[0].scores["second"] = Score(value="I")
    write_eval_log(loaded, log_a)

    out_csv = tmp_path / "multi.csv"
    assert converter.main([str(log_a), str(log_b), "-o", str(out_csv)]) == 1
    assert "--scorer" in capsys.readouterr().err

    assert converter.main([str(log_a), str(log_b), "--scorer", "exact", "-o", str(out_csv)]) == 0
    assert converter.main([str(log_a), str(log_b), "--use-output", "-o", str(out_csv)]) == 0
    with out_csv.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["decision_a"] == "pass"
    assert rows[0]["decision_b"] == "fail"


def test_use_answer_distinguishes_wrong_answers(tmp_path: Path) -> None:
    log_a = _make_log(tmp_path, "a.eval", {"i1": "wrong_one"})
    log_b = _make_log(tmp_path, "b.eval", {"i1": "wrong_two"})
    out_csv = tmp_path / "ans.csv"
    assert converter.main([str(log_a), str(log_b), "--use-answer", "-o", str(out_csv)]) == 0
    with out_csv.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["decision_a"] == "wrong_one"
    assert rows[0]["decision_b"] == "wrong_two"


def test_no_scores_errors_pointing_to_use_output(tmp_path: Path, capsys) -> None:
    log_a = _make_log(tmp_path, "a.eval", {"i1": "pass"})
    log_b = _make_log(tmp_path, "b.eval", {"i1": "pass"})
    loaded = read_eval_log(log_a, resolve_attachments="full")
    loaded.samples[0].scores = {}
    write_eval_log(loaded, log_a)

    out_csv = tmp_path / "noscore.csv"
    assert converter.main([str(log_a), str(log_b), "-o", str(out_csv)]) == 1
    assert "--use-output" in capsys.readouterr().err


def test_nan_score_kept_as_empty_cell(tmp_path: Path) -> None:
    log_a = _make_log(tmp_path, "a.eval", {"i1": "pass"})
    log_b = _make_log(tmp_path, "b.eval", {"i1": "pass"})
    loaded = read_eval_log(log_a, resolve_attachments="full")
    loaded.samples[0].scores["exact"] = Score(value=float("nan"))
    write_eval_log(loaded, log_a)

    out_csv = tmp_path / "nan.csv"
    assert converter.main([str(log_a), str(log_b), "-o", str(out_csv)]) == 0
    with out_csv.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 1
    assert rows[0]["decision_a"] == ""
    assert rows[0]["decision_b"] == "C"
