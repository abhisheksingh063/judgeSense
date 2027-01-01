"""Convert Inspect AI logs (.eval or .json) into a CSV for scripts/check_my_judge.py.

Two logs — one per prompt wording — are matched by sample id and written as:

    item_id,decision_a,decision_b[,decision_a_repeat,decision_b_repeat]

Unmatched or errored samples are left out of the CSV (since check_my_judge.py
counts blank decision_a/decision_b cells as disagreements) and listed on stderr.
Samples that ran but have a blank/NaN decision are kept with an empty cell.

    python scripts/inspect_to_check_csv.py wording_a.eval wording_b.eval -o judge.csv
    python scripts/inspect_to_check_csv.py wording_a.eval wording_b.eval \\
        --repeat-a wording_a_rep.eval --repeat-b wording_b_rep.eval -o judge.csv
"""
from __future__ import annotations

import argparse
import csv
import math
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

try:
    from inspect_ai.log import read_eval_log
except ModuleNotFoundError as exc:
    if exc.name != "inspect_ai":
        raise
    raise SystemExit(
        "ERROR: this command needs inspect-ai. Install it with: "
        "python -m pip install 'inspect-ai>=0.3.298'"
    ) from None


def _extract_decision(
    sample,
    *,
    scorer: Optional[str],
    use_output: bool,
    use_answer: bool,
    label: str,
) -> str:
    """Extract a single decision string from an EvalSample, or '' if missing/blank/NaN."""
    if use_output:
        output = getattr(sample, "output", None)
        completion = getattr(output, "completion", None) if output is not None else None
        if completion is None:
            return ""
        return str(completion).strip()

    scores = getattr(sample, "scores", None)
    if not scores:
        raise ValueError(
            f"{label} sample {sample.id!r} has no scores; "
            "pass --use-output to read raw model completions"
        )

    if scorer is not None:
        if scorer not in scores:
            available = ", ".join(sorted(scores.keys()))
            raise ValueError(
                f"{label} sample {sample.id!r}: scorer {scorer!r} not found "
                f"(available: {available})"
            )
        score_obj = scores[scorer]
    elif len(scores) == 1:
        score_obj = next(iter(scores.values()))
    else:
        available = ", ".join(sorted(scores.keys()))
        raise ValueError(
            f"{label} sample {sample.id!r} has multiple scorers ({available}); "
            "pass --scorer NAME or --use-output"
        )

    raw = getattr(score_obj, "answer", None) if use_answer else score_obj.value
    if raw is None:
        return ""
    if isinstance(raw, float) and math.isnan(raw):
        return ""
    text = str(raw).strip()
    if text.lower() == "nan":
        return ""
    return text


def _read_arm(
    path: Path,
    *,
    scorer: Optional[str],
    use_output: bool,
    use_answer: bool,
    label: str,
) -> Tuple[Dict[str, str], Dict[str, str], List[str], int]:
    """Read one Inspect log into (epoch1, epoch2, skipped_messages, max_epoch)."""
    log = read_eval_log(path, resolve_attachments="full")
    epoch1: Dict[str, str] = {}
    epoch2: Dict[str, str] = {}
    skipped: List[str] = []
    max_epoch = 0

    for sample in log.samples or []:
        sid = str(sample.id)
        epoch = getattr(sample, "epoch", 1) or 1
        if epoch > max_epoch:
            max_epoch = epoch

        if getattr(sample, "error", None) is not None:
            skipped.append(f"{label} sample {sid!r} (epoch {epoch}): errored in Inspect")
            continue

        decision = _extract_decision(
            sample, scorer=scorer, use_output=use_output, use_answer=use_answer, label=label
        )

        if epoch == 1:
            if sid in epoch1:
                raise ValueError(f"{label}: duplicate sample id {sid!r} in epoch 1")
            epoch1[sid] = decision
        elif epoch == 2:
            if sid in epoch2:
                raise ValueError(f"{label}: duplicate sample id {sid!r} in epoch 2")
            epoch2[sid] = decision
        else:
            skipped.append(f"{label} sample {sid!r} (epoch {epoch}): ignored epoch > 2")

    return epoch1, epoch2, skipped, max_epoch


def convert_logs(
    log_a: Path,
    log_b: Path,
    output_csv: Path,
    *,
    repeat_a: Optional[Path] = None,
    repeat_b: Optional[Path] = None,
    scorer: Optional[str] = None,
    use_output: bool = False,
    use_answer: bool = False,
) -> Tuple[int, List[str]]:
    """Convert Inspect logs to a check_my_judge CSV; return (row_count, warnings)."""
    if use_output and use_answer:
        raise ValueError("pass either --use-output or --use-answer, not both")

    a_ep1, a_ep2, warnings, a_max_ep = _read_arm(
        log_a, scorer=scorer, use_output=use_output, use_answer=use_answer, label="log_a"
    )
    b_ep1, b_ep2, b_warnings, b_max_ep = _read_arm(
        log_b, scorer=scorer, use_output=use_output, use_answer=use_answer, label="log_b"
    )
    warnings.extend(b_warnings)

    if repeat_a is not None and a_max_ep >= 2:
        raise ValueError(
            "log_a already contains 2 epochs and --repeat-a was also passed; "
            "provide either a 2-epoch log or --repeat-a, not both"
        )
    if repeat_b is not None and b_max_ep >= 2:
        raise ValueError(
            "log_b already contains 2 epochs and --repeat-b was also passed; "
            "provide either a 2-epoch log or --repeat-b, not both"
        )

    rep_a: Dict[str, str] = dict(a_ep2)
    rep_b: Dict[str, str] = dict(b_ep2)

    if repeat_a is not None:
        ra_ep1, _, ra_warn, _ = _read_arm(
            repeat_a, scorer=scorer, use_output=use_output, use_answer=use_answer, label="repeat_a"
        )
        rep_a = ra_ep1
        warnings.extend(ra_warn)

    if repeat_b is not None:
        rb_ep1, _, rb_warn, _ = _read_arm(
            repeat_b, scorer=scorer, use_output=use_output, use_answer=use_answer, label="repeat_b"
        )
        rep_b = rb_ep1
        warnings.extend(rb_warn)

    matched_ids = [sid for sid in a_ep1 if sid in b_ep1]
    only_a = [sid for sid in a_ep1 if sid not in b_ep1]
    only_b = [sid for sid in b_ep1 if sid not in a_ep1]
    for sid in only_a:
        warnings.append(f"unmatched sample {sid!r}: present in log_a only")
    for sid in only_b:
        warnings.append(f"unmatched sample {sid!r}: present in log_b only")

    matched_set = set(matched_ids)
    for sid in rep_a:
        if sid not in matched_set:
            warnings.append(f"unmatched repeat_a sample {sid!r}: no matched A/B pair")
    for sid in rep_b:
        if sid not in matched_set:
            warnings.append(f"unmatched repeat_b sample {sid!r}: no matched A/B pair")

    if not matched_ids:
        raise ValueError("no matched samples found between log_a and log_b")

    has_repeats = bool(rep_a or rep_b)
    fieldnames = ["item_id", "decision_a", "decision_b"]
    if has_repeats:
        fieldnames.extend(["decision_a_repeat", "decision_b_repeat"])

    output_csv.parent.mkdir(parents=True, exist_ok=True)
    with output_csv.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        for sid in matched_ids:
            row = {
                "item_id": sid,
                "decision_a": a_ep1[sid],
                "decision_b": b_ep1[sid],
            }
            if has_repeats:
                row["decision_a_repeat"] = rep_a.get(sid, "")
                row["decision_b_repeat"] = rep_b.get(sid, "")
            writer.writerow(row)

    return len(matched_ids), warnings


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("log_a", type=Path, help="Inspect log (.eval or .json) for wording A")
    parser.add_argument("log_b", type=Path, help="Inspect log (.eval or .json) for wording B")
    parser.add_argument("-o", "--output", type=Path, required=True, help="Output CSV path")
    parser.add_argument("--repeat-a", type=Path, default=None, help="Optional repeat log for wording A")
    parser.add_argument("--repeat-b", type=Path, default=None, help="Optional repeat log for wording B")
    parser.add_argument("--scorer", default=None, help="Scorer name when a sample has multiple scores")
    parser.add_argument(
        "--use-output",
        action="store_true",
        help="Use raw sample.output.completion instead of sample.scores",
    )
    parser.add_argument(
        "--use-answer",
        action="store_true",
        help="Use score.answer instead of score.value (when the judge is the model being tested)",
    )
    args = parser.parse_args(argv)

    try:
        count, warnings = convert_logs(
            args.log_a,
            args.log_b,
            args.output,
            repeat_a=args.repeat_a,
            repeat_b=args.repeat_b,
            scorer=args.scorer,
            use_output=args.use_output,
            use_answer=args.use_answer,
        )
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    for w in warnings:
        print(f"WARNING: {w}", file=sys.stderr)
    print(f"Wrote {count} matched item(s) to {args.output.as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
