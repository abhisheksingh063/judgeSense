"""The merge table counts outside contributions only. No network."""
from scripts import community_merges as m


def pull(number, login, title, merged_at="2026-12-29T10:00:00Z", kind="User"):
    return {"number": number, "title": title, "merged_at": merged_at, "user": {"login": login, "type": kind}}


def form(number, login, reason="completed"):
    return {"number": number, "closed_at": "2026-12-30T10:00:00Z", "state_reason": reason,
            "user": {"login": login, "type": "User"}, "labels": [{"name": "chat-run"}]}


def test_counts_outside_merges_only():
    rows = m.merged(
        [pull(3, "bob", "fix | <b>x</b>"), pull(2, "Amy", "Community run: x--amy--s1"), pull(4, m.OWNER, "mine"),
         pull(5, "bob", "closed, not merged", None), pull(6, "bot", "bump", kind="Bot")],
        [form(7, "amy"), form(8, "cat", "not_planned"), form(9, m.OWNER)])
    assert [r["number"] for r in rows] == [2, 3, 7]
    page = m.render(rows)
    assert "| 3 | 2 | 2 | 1 |" in page and "goal" not in page.lower()
    assert "<b>" not in page


def test_run_without_its_label_counts_and_other_issues_do_not():
    body = "### Before you submit\n\n- [x] Yes\n\n### Answer code\n\ns1w1.01Y"
    rows = m.merged([], [{**form(7, "amy"), "labels": [], "body": body},
                         {**form(8, "bob"), "labels": [], "body": "The scorer crashes"}])
    assert [r["number"] for r in rows] == [7]


def test_run_with_its_own_title_counts_as_a_run():
    commits = [{"commit": {"message": s}} for s in ("Community run: m--amy--s2 (#1)\n\nmore", "Fix a folder (#2)")]
    assert m.run_pulls(commits) == {1}
    rows = m.merged([pull(1, "amy", "Add my run"), pull(2, "bob", "fix")], [], m.run_pulls(commits))
    assert [r["kind"] for r in rows] == ["run", "code or docs"]


def test_empty_page_renders():
    assert "| 0 | 0 | 0 | 0 |" in m.render([])


def test_front_page_block():
    rows = m.merged([pull(1, "Amy", "Community run: x"), pull(2, "bob", "fix")], [])
    run = {"github": "Amy", "university": "A | <b>U</b>", "company": "", "model": "q:1b", "app": ""}
    text = m.block(rows, {"runs": [run], "judges": [{"model": "q:1b", "app": "", "shares": [1]}]})
    assert "2 people have joined so far.**" in text and "goal" not in text.lower() and "<b>U" not in text
    assert "| q:1b | 1 of 10 | 3 | Amy |" in text
    page = f"top\n{m.START}\nold\n{m.END}\nbottom"
    once = m.refresh(page, text)
    assert "old" not in once and once.startswith("top\n") and once.endswith("\nbottom")
    assert m.refresh(once, text) == once
    assert m.refresh("no marks", text) == "no marks"


def test_shipped_pages_have_the_marks():
    for name in m.PAGES:
        text = (m.ROOT / name).read_text(encoding="utf-8")
        assert text.count(m.START) == 1 and text.count(m.END) == 1
