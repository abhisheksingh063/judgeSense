import json
from decimal import Decimal
from pathlib import Path

import pytest

from scripts import check_my_judge as cmj

REPO = Path(__file__).resolve().parent.parent
SAMPLE_CSV = REPO / "examples" / "check_my_judge_sample.csv"


def test_hand_worked_example_matches_exact_numbers():
    result = cmj.check_csv(SAMPLE_CSV, n_bootstrap=200, seed=42)

    assert result["n_items"] == 10
    assert result["n_rows"] == 10
    assert result["small_sample_warning"] is True
    assert result["wording_agreement"] == pytest.approx(0.6)
    assert result["cohens_kappa"] == pytest.approx(round(14 / 41, 4))
    assert result["kappa_rows"] == 9
    assert result["blank_cells"] == 1
    assert result["total_cells"] == 20
    assert result["blank_share"] == pytest.approx(0.05)
    assert result["rows_with_blank"] == 1
    assert result["label_counts"] == {
        "pass": {"count": 10, "share": round(10 / 19, 4)},
        "fail": {"count": 9, "share": round(9 / 19, 4)},
    }

    assert [c["item_id"] for c in result["changed_items"]] == [
        "essay-07",
        "essay-08",
        "essay-09",
        "essay-10",
    ]
    assert result["changed_items"][-1] == {
        "item_id": "essay-10",
        "decision_a": "pass",
        "decision_b": None,
    }

    rep = result["repeats"]
    assert rep is not None
    assert rep["n_repeat_items"] == 8
    assert rep["n_repeat_pairs"] == 16
    assert rep["partial_repeats"] is True
    assert rep["repeat_agreement"] == pytest.approx(15 / 16)
    assert rep["paired_wording_agreement"] == pytest.approx(6 / 8)
    assert rep["delta_jss"] == pytest.approx(6 / 8 - 15 / 16)
    assert rep["steady_changes"] == [
        {"item_id": "essay-07", "decision_a": "pass", "decision_b": "fail"}
    ]
    report = cmj.format_report(result)
    assert "different answer when reworded (1): essay-07\n" in report


def test_steady_changes_skip_items_without_both_repeats(tmp_path):
    csv_path = tmp_path / "partial.csv"
    csv_path.write_text(
        "item_id,decision_a,decision_b,decision_a_repeat,decision_b_repeat\n"
        "one-repeat,5,2,5,\n"
        "unsteady,5,2,5,3\n"
        "agrees,4,4,4,4\n",
        encoding="utf-8",
    )
    result = cmj.check_csv(csv_path, n_bootstrap=10)
    assert result["repeats"]["steady_changes"] == []
    assert "different answer when reworded" not in cmj.format_report(result)


def test_cli_report_leads_with_delta_and_reports_partial_repeats(capsys, tmp_path):
    out_json = tmp_path / "out.json"
    rc = cmj.main([str(SAMPLE_CSV), "--bootstrap", "100", "--json", str(out_json)])
    assert rc == 0

    stdout = capsys.readouterr().out
    lines = stdout.splitlines()
    assert lines[0].startswith("Rewording delta (ΔJSS): -0.1875")
    assert "Agreement was 18.8 points lower when the prompt was reworded than when it was simply asked again." in lines[1]
    assert "could be due to chance" in lines[1]
    assert "8/10 items" in stdout
    assert "Cohen's kappa: 0.3415 (9/10 non-blank rows)" in stdout
    assert "fewer than 30 items" in stdout
    assert "Blank answers: 1/20 (5.0%)" in stdout
    assert "steady judge is not always a correct one" in stdout
    assert "essay-10: pass -> (blank)" in stdout

    saved = json.loads(out_json.read_text(encoding="utf-8"))
    assert saved["wording_agreement"] == pytest.approx(0.6)
    assert saved["kappa_rows"] == 9
    assert saved["repeats"]["delta_jss"] == pytest.approx(-0.1875)


@pytest.mark.parametrize("terminal", [True, False])
def test_used_it_link_is_last_and_only_shown_to_people(capsys, monkeypatch, tmp_path, terminal):
    monkeypatch.setattr(cmj.sys.stdout, "isatty", lambda: terminal, raising=False)
    out_json = tmp_path / "out.json"
    assert cmj.main([str(SAMPLE_CSV), "--bootstrap", "10", "--json", str(out_json)]) == 0

    stdout = capsys.readouterr().out
    assert (stdout.splitlines()[-1] == cmj.USED_IT_URL) is terminal
    assert ("used-it.yml" in stdout) is terminal
    assert "used-it.yml" not in out_json.read_text(encoding="utf-8")


def test_without_repeats_and_thirty_items_suppresses_small_sample_warning(capsys, tmp_path):
    csv_path = tmp_path / "no_repeats.csv"
    rows = ["item_id,decision_a,decision_b"]
    for i in range(1, 31):
        label = "yes" if i % 2 else "no"
        rows.append(f"item-{i:02d},{label},{label}")
    csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")

    rc = cmj.main([str(csv_path), "--bootstrap", "100"])
    assert rc == 0
    stdout = capsys.readouterr().out

    assert "cannot separate rewording sensitivity from ordinary randomness" in stdout
    assert "fewer than 30 items" not in stdout
    assert "Wording agreement (JSS): 100.0%" in stdout
    assert "Cohen's kappa: 1.0000 (30/30 non-blank rows)" in stdout
    assert "Changed verdicts: none." in stdout


def test_constant_label_judge_has_full_agreement_and_zero_kappa(tmp_path):
    csv_path = tmp_path / "constant.csv"
    csv_path.write_text(
        "item_id,decision_a,decision_b\n"
        "i1,pass,pass\n"
        "i2,PASS, pass \n"
        "i3,Pass,PASS\n",
        encoding="utf-8",
    )
    result = cmj.check_csv(csv_path, n_bootstrap=50)
    assert result["wording_agreement"] == pytest.approx(1.0)
    assert result["cohens_kappa"] == pytest.approx(0.0)
    assert result["label_counts"] == {"pass": {"count": 6, "share": 1.0}}


def test_blank_repeat_is_skipped_not_counted_as_disagreement(tmp_path):
    csv_path = tmp_path / "partial_repeats.csv"
    csv_path.write_text(
        "item_id,decision_a,decision_b,decision_a_repeat,decision_b_repeat\n"
        "i1,pass,pass,pass,\n"
        "i2,fail,fail,,fail\n"
        "i3,pass,fail,,\n",
        encoding="utf-8",
    )
    result = cmj.check_csv(csv_path, n_bootstrap=50)
    rep = result["repeats"]
    assert rep is not None
    assert rep["n_repeat_items"] == 2
    assert rep["n_repeat_pairs"] == 2
    assert rep["partial_repeats"] is True
    assert rep["repeat_agreement"] == pytest.approx(1.0)
    assert rep["paired_wording_agreement"] == pytest.approx(1.0)
    assert rep["delta_jss"] == pytest.approx(0.0)
    assert result["blank_cells"] == 0


def test_normalization_unifies_case_spaces_and_numeric_spellings(tmp_path):
    assert cmj.normalize_label(" 7.0 ") == "7"
    assert cmj.normalize_label("7.00") == "7"
    assert cmj.normalize_label("10.0") == "10"
    assert cmj.normalize_label("7.50") == "7.5"
    assert cmj.normalize_label("-0.0") == "0"
    assert cmj.normalize_label("1_2") == "1_2"
    assert cmj.normalize_label("  PASS ") == "pass"
    assert cmj.normalize_label("   ") is None

    csv_path = tmp_path / "scores.csv"
    csv_path.write_text(
        "item_id,decision_a,decision_b\n"
        "i1,7,7.0\n"
        "i2, 8.50 ,8.5\n"
        "i3,10,10.00\n"
        "i4,6,7\n",
        encoding="utf-8",
    )
    result = cmj.check_csv(csv_path, n_bootstrap=50)
    assert result["wording_agreement"] == pytest.approx(0.75)
    assert [c["item_id"] for c in result["changed_items"]] == ["i4"]


def test_pass_line_treats_boundary_as_pass_and_counts_flips(capsys, tmp_path):
    csv_path = tmp_path / "numeric.csv"
    csv_path.write_text(
        "item_id,decision_a,decision_b\n"
        "i1,7,7.0\n"        # both on line -> pass / pass (no flip)
        "i2,7.0,6.9\n"      # pass A / fail B (flip)
        "i3,6.5,7\n"        # fail A / pass B (flip)
        "i4,8,9\n"          # pass / pass (no flip, though exact score changed)
        "i5,5,4\n"          # fail / fail (no flip)
        "i6,8,\n",          # blank -> skipped from numeric pass-line count
        encoding="utf-8",
    )
    rc = cmj.main([str(csv_path), "--pass-line", "7", "--bootstrap", "50"])
    assert rc == 0
    stdout = capsys.readouterr().out
    assert "Pass-line check (>= 7 passes):" in stdout
    assert "Crossed pass line: 2/5 (40.0%)" in stdout
    assert "1 passed A / failed B, 1 failed A / passed B" in stdout
    assert "Skipped 1 row(s) with blank or non-numeric scores." in stdout

    result = cmj.check_csv(csv_path, pass_line=Decimal("7"), n_bootstrap=50)
    pl = result["pass_line"]
    assert pl["n_scored"] == 5
    assert pl["n_non_numeric"] == 1
    assert pl["n_flipped"] == 2
    assert pl["passed_a_failed_b"] == 1
    assert pl["failed_a_passed_b"] == 1
    assert [item["item_id"] for item in pl["flipped_items"]] == ["i2", "i3"]


def test_changed_verdicts_display_caps_at_ten(tmp_path):
    csv_path = tmp_path / "many_changes.csv"
    lines = ["item_id,decision_a,decision_b"]
    for i in range(1, 14):
        lines.append(f"item-{i:02d},pass,fail")
    csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    result = cmj.check_csv(csv_path, n_bootstrap=50)
    report = cmj.format_report(result)
    assert "Changed verdicts (13 total; showing up to 10):" in report
    assert "item-10: pass -> fail" in report
    assert "item-11" not in report
    assert "... and 3 more" in report


def test_rejects_bad_csv_and_cli_inputs(tmp_path):
    bad_headers = tmp_path / "bad_headers.csv"
    bad_headers.write_text("item_id,decision_a\ni1,pass\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="decision_b"):
        cmj.check_csv(bad_headers)

    extra_cols = tmp_path / "extra_cols.csv"
    extra_cols.write_text(
        "item_id,decision_a,decision_b\ni1,pass,pass,extra\n", encoding="utf-8"
    )
    with pytest.raises(SystemExit, match="line 2 has more values than the header"):
        cmj.check_csv(extra_cols)

    blank_id = tmp_path / "blank_id.csv"
    blank_id.write_text("item_id,decision_a,decision_b\n,pass,pass\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="line 2 has a blank item_id"):
        cmj.check_csv(blank_id)

    valid = tmp_path / "valid.csv"
    valid.write_text("item_id,decision_a,decision_b\ni1,pass,pass\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="--pass-line must be a finite number"):
        cmj.main([str(valid), "--pass-line", "nan"])
    with pytest.raises(SystemExit, match="different file"):
        cmj.main([str(valid), "--json", str(valid)])


def test_plain_english_delta_and_ci_chance_note(tmp_path):
    csv_path = tmp_path / "base.csv"
    csv_path.write_text(
        "item_id,decision_a,decision_b,decision_a_repeat,decision_b_repeat\n"
        "i1,pass,pass,pass,pass\n"
        "i2,fail,fail,fail,fail\n",
        encoding="utf-8",
    )
    base = cmj.check_csv(csv_path, n_bootstrap=50)

    # Zero delta with CI including 0
    zero_report = cmj.format_report(base)
    assert (
        "Agreement was the same when the prompt was reworded as when it was simply asked again."
        in zero_report
    )
    assert "could be due to chance" in zero_report

    # Positive delta with CI strictly above 0 (no chance caveat)
    pos = dict(base, repeats={**base["repeats"], "delta_jss": 0.25, "delta_ci": [0.1, 0.4]})
    pos_report = cmj.format_report(pos)
    assert (
        "Agreement was 25.0 points higher when the prompt was reworded than when it was simply asked again."
        in pos_report
    )
    assert "could be due to chance" not in pos_report

    # Negative delta with CI strictly below 0 (no chance caveat)
    neg = dict(base, repeats={**base["repeats"], "delta_jss": -0.3, "delta_ci": [-0.5, -0.1]})
    neg_report = cmj.format_report(neg)
    assert (
        "Agreement was 30.0 points lower when the prompt was reworded than when it was simply asked again."
        in neg_report
    )
    assert "could be due to chance" not in neg_report


def test_all_blank_rows_reports_zero_kappa_rows(tmp_path):
    csv_path = tmp_path / "all_blank.csv"
    csv_path.write_text(
        "item_id,decision_a,decision_b\n"
        "i1,pass,\n"
        "i2,,fail\n",
        encoding="utf-8",
    )
    result = cmj.check_csv(csv_path, n_bootstrap=50)
    assert result["cohens_kappa"] is None
    assert result["kappa_rows"] == 0
    report = cmj.format_report(result)
    assert "Cohen's kappa: n/a (0/2 non-blank rows)" in report


def test_non_utf8_csv_exits_with_clear_message(tmp_path):
    csv_path = tmp_path / "latin1.csv"
    csv_path.write_bytes(b"item_id,decision_a,decision_b\ncaf\xe9,pass,fail\n")

    with pytest.raises(SystemExit) as excinfo:
        cmj.check_csv(csv_path)

    msg = str(excinfo.value)
    assert str(csv_path) in msg
    assert "UTF-8" in msg
    assert "\n" not in msg
