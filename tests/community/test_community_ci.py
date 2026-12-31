"""Merge rules for community pull requests. No network."""
import importlib.util
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("community_ci", ROOT / "scripts" / "community_ci.py")
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)


def f(name, status="added", previous=None):
    return {"filename": name, "status": status, "previous_filename": previous, "sha": "x"}


def pair(folder):
    return [f(f"community/results/{folder}/submission.json"), f(f"community/results/{folder}/replies.jsonl")]


def test_good_shape():
    assert ci.check_shape(pair("m--someone--s1")) == ("m--someone--s1", [])


@pytest.mark.parametrize("files", [
    pair("a--b--s1") + pair("c--d--s1"),
    pair("a--b--s1")[:1],
    pair("a--b--s1") + [f("community/results/a--b--s1/run.py")],
    [f("community/results/a--b--s1/submission.json", "modified"), pair("a--b--s1")[1]],
    [f("community/results/a--b--s1/submission.json", "removed"), pair("a--b--s1")[1]],
    pair("..") , pair(".hidden"), pair("a..b"),
    [f("community/results/a--b--s1/sub/submission.json"), pair("a--b--s1")[1]],
])
def test_bad_shape(files):
    assert ci.check_shape(files)[1]


def test_mixed_pull_request_is_not_a_results_pull_request():
    assert not ci.is_results_pr(pair("a--b--s1") + [f(".github/workflows/x.yml")])
    assert not ci.is_results_pr([])
    # a rename INTO results still counts as non-added, so the shape check refuses it
    assert ci.check_shape([f("community/results/a--b--s1/submission.json", "renamed", "README.md"),
                           pair("a--b--s1")[1]])[1]


def test_protected_paths():
    hits = ci.protected_hits([f("src/x.py"), f("data/v2/a.jsonl"), f(".github/workflows/x.yml"),
                              f("docs/WAVE_B_PREREGISTRATION.md"), f("notes.md", "renamed", "ERRATA.md"),
                              f("community/verified.json"), f("docs/GLOSSARY.md"), f("README.md")])
    assert hits == sorted(["src/x.py", "data/v2/a.jsonl", ".github/workflows/x.yml",
                           "docs/WAVE_B_PREREGISTRATION.md", "ERRATA.md", "community/verified.json"])


def test_quiet_hours():
    try:
        ZoneInfo("America/New_York")
    except ZoneInfoNotFoundError:
        pytest.skip("no time zone data on this computer")
    at = lambda d, h, m: ci.quiet_hours(datetime(2026, 12, d, h, m, tzinfo=timezone.utc))
    assert [at(29, 13, 29), at(29, 13, 30), at(29, 21, 59), at(29, 22, 0)] == [False, True, True, False]
    assert not at(27, 15, 0)  # Sunday


def test_comment_text_is_inert():
    out = ci.clean("@someone <img src=x> [a](b) `c` | d")
    assert "@someone" not in out and not set("<>[]`|") & set(out)


def test_validator_crash_fails_closed(monkeypatch):
    import judgesense_community.validate as v
    monkeypatch.setattr(ci, "changed_files", lambda sha: pair("m--someone--s1"))
    monkeypatch.setattr(ci, "tree_errors", lambda sha, files: [])
    monkeypatch.setattr(ci, "download", lambda files, dest: [])
    monkeypatch.setattr(v, "validate_dir", lambda *a, **k: 1 / 0)
    res = ci.evaluate({"number": 1, "head": {"sha": "s"}, "user": {"login": "someone"}})
    assert res["kind"] == "results" and res["errors"]


def test_workflow_never_checks_out_pull_request_code():
    text = (ROOT / ".github/workflows/community-merge.yml").read_text(encoding="utf-8")
    assert "ref: main" in text
    assert "head.sha" not in text and "head.ref" not in text
    assert "pull_request_target:" not in text and "  pull_request:" not in text


def test_only_ordinary_files_from_the_checked_commit(monkeypatch):
    files = pair("a--b--s1")
    def tree(mode="100644", sha="x", size=10):
        return {"truncated": False, "tree": [
            {"path": x["filename"], "type": "blob", "mode": mode, "sha": sha, "size": size} for x in files]}
    for value, ok in ((tree(), True), (tree("120000"), False), (tree("100755"), False), (tree(sha="y"), False),
                      (tree(size=ci.MAX_BLOB + 1), False), ({"truncated": True, "tree": []}, False)):
        monkeypatch.setattr(ci, "api", lambda path, v=value: v)
        assert (ci.tree_errors("abc", files) == []) is ok


def test_sweep_merges_the_checked_commit_with_a_fixed_message(monkeypatch):
    calls = []
    prs = [{"number": n, "draft": False, "head": {"sha": f"sha{n}"}, "user": {"login": "someone", "type": "User"}} for n in range(1, 9)]
    monkeypatch.setattr(ci, "quiet_hours", lambda: False)
    monkeypatch.setattr(ci, "listing", lambda path: prs)
    monkeypatch.setattr(ci, "merged_today", lambda a: 0)
    monkeypatch.setattr(ci, "already_answered", lambda n, sha: False)
    monkeypatch.setattr(ci, "say", lambda n, b: None)
    monkeypatch.setattr(ci, "gh", lambda *a, **k: calls.append(a) or "")
    monkeypatch.setattr(ci, "evaluate", lambda pr: {"kind": "results", "errors": [], "author": "someone",
                                                    "number": pr["number"], "sha": f"sha{pr['number']}", "id": "i"})
    ci.cmd_sweep()
    assert len(calls) == ci.MAX_MERGES_PER_PERSON_PER_DAY
    first = calls[0]
    assert first[first.index("--match-head-commit") + 1] == "sha1" and "--body" in first


def test_sweep_reports_a_problem_once_per_commit_and_holds_in_quiet_hours(monkeypatch):
    comments, merges = [], []
    pr = {"number": 1, "draft": False, "head": {"sha": "abc"}, "user": {"login": "someone", "type": "User"}}
    res = {"kind": "results", "errors": ["broken"], "author": "someone", "number": 1, "sha": "abc", "id": "i"}
    monkeypatch.setattr(ci, "listing", lambda path: [pr])
    monkeypatch.setattr(ci, "api", lambda path: comments)
    monkeypatch.setattr(ci, "say", lambda n, b: comments.append({"body": f"{ci.MARK}\n{b}", "user": {"type": "Bot"}}))
    monkeypatch.setattr(ci, "gh", lambda *a, **k: merges.append(a) or "")
    monkeypatch.setattr(ci, "evaluate", lambda p: res)
    monkeypatch.setattr(ci, "quiet_hours", lambda: False)
    ci.cmd_sweep(), ci.cmd_sweep()
    assert len(comments) == 1 and "broken" in comments[0]["body"] and not merges
    res["errors"], comments[:] = [], []
    monkeypatch.setattr(ci, "quiet_hours", lambda: True)
    ci.cmd_sweep()
    assert "New York" in comments[0]["body"] and not merges


def test_code_note_asks_for_unticked_boxes_only(monkeypatch):
    monkeypatch.setattr(ci, "changed_files", lambda sha: [{"filename": "README.md"}])
    pr = {"number": 1, "head": {"sha": "abc"}, "user": {"login": "someone"}}
    assert "two boxes" in ci.message(ci.evaluate({**pr, "body": "- [ ] I agree"}))
    for body in (None, "- [x] I agree"):
        assert "two boxes" not in ci.message(ci.evaluate({**pr, "body": body}))
        assert "Yes to both" in ci.message(ci.evaluate({**pr, "body": body}))
    note = ci.message(ci.evaluate({**pr, "body": "- [x] I have the right to submit this."}))
    assert "two boxes" not in note and "Yes to both" not in note


def test_checker_change_is_held_but_not_turned_away(monkeypatch):
    pr = {"number": 1, "head": {"sha": "abc"}, "user": {"login": "someone"}, "body": "- [ ] I agree"}
    names = ["judgesense_community/validate.py"]
    monkeypatch.setattr(ci, "changed_files", lambda sha: [{"filename": n} for n in names])
    res = ci.evaluate(pr)
    assert res["kind"] == "protected" and "by hand" in ci.message(res) and "two boxes" in ci.message(res)
    names.append("data/v2/a.jsonl")
    assert "can't be merged as it is" in ci.message(ci.evaluate(pr))
