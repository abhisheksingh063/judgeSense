"""Rebuilds community/MERGES.md: every merged contribution from someone other than the maintainer.

Also refreshes the contributor and leaderboard tables in README.md and CONTRIBUTING.md,
between the community:start and community:end marks.

    python scripts/community_merges.py      (needs the gh CLI)

Pull requests count when merged. Runs sent through the chat form count when their
issue was closed as completed. Titles and names are untrusted, so they are escaped.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from judgesense_community import onepaste  # noqa: E402
from judgesense_community.board import MIN_SHARES, escape  # noqa: E402
from scripts.community_ci import OWNER, REPO, listing  # noqa: E402
from scripts.community_intake import is_run  # noqa: E402

START, END = "<!-- community:start -->", "<!-- community:end -->"
PAGES = ("README.md", "CONTRIBUTING.md")


def run_pulls(commits: list[dict]) -> set[int]:
    """Pull requests merged as runs. The sweep names those merges, whatever title the person gave theirs."""
    found = (re.match(r"Community run: .*\(#(\d+)\)$", c["commit"]["message"].split("\n")[0]) for c in commits)
    return {int(m[1]) for m in found if m}


def merged(pulls: list[dict], forms: list[dict], runs: set[int] = frozenset()) -> list[dict]:
    """Outside contributions, oldest first."""
    out = []
    for p in pulls:
        user = p.get("user") or {}
        if p.get("merged_at") and user.get("type") == "User" and user["login"].lower() != OWNER.lower():
            kind = "run" if p["number"] in runs or p["title"].startswith("Community run:") else "code or docs"
            out.append({"when": p["merged_at"], "who": user["login"], "kind": kind, "what": p["title"],
                        "number": p["number"], "url": f"https://github.com/{REPO}/pull/{p['number']}"})
    for i in forms:
        user = i.get("user") or {}
        if (is_run(i) and i.get("state_reason") == "completed" and i.get("closed_at")
                and user.get("type") == "User" and user["login"].lower() != OWNER.lower()):
            out.append({"when": i["closed_at"], "who": user["login"], "kind": "run", "what": "Run from a chat app",
                        "number": i["number"], "url": f"https://github.com/{REPO}/issues/{i['number']}"})
    return sorted(out, key=lambda r: (r["when"], r["number"]))


def render(rows: list[dict]) -> str:
    people = len({r["who"].lower() for r in rows})
    runs = sum(r["kind"] == "run" for r in rows)
    lines = ["# Merged contributions", "",
             "Everything merged from people other than the maintainer. This page updates itself.", "",
             "| Merged | People | Runs | Code or docs |", "|---|---|---|---|",
             f"| {len(rows)} | {people} | {runs} | {len(rows) - runs} |", "",
             "| # | Date (UTC) | Person | Kind | What | Link |", "|---|---|---|---|---|---|"]
    lines += [f"| {n} | {r['when'][:10]} | [{escape(r['who'])}](https://github.com/{r['who']}) | {r['kind']} | "
              f"{escape(r['what'][:120])} | [#{r['number']}]({r['url']}) |" for n, r in enumerate(rows, 1)]
    return "\n".join(lines + ["", "Want to be next? [Add a run](../CONTRIBUTE_WITH_AI.md) or pick a "
                              f"[starter issue](https://github.com/{REPO}/labels/good%20first%20issue).", ""])


def block(rows: list[dict], board: dict) -> str:
    """Contributor and leaderboard tables for the front page. Links work from the repository root."""
    people: dict[str, dict] = {}
    for r in rows:
        people.setdefault(r["who"].lower(), {"who": r["who"], "rows": []})["rows"].append(r)
    places = {}
    for s in board.get("answer_sets", []) + board.get("runs", []):
        places[s["github"].lower()] = ", ".join(x for x in (s["university"], s["company"]) if x)
    joined = f"{len(people)} {'person has' if len(people) == 1 else 'people have'} joined so far."
    share, wording = onepaste.needed(board.get("answer_sets", []))[0]
    out = [f"If your AI says it can't open links, open [this text](community/ask/s{share}w{wording}.txt), press the copy "
           "button at its top right and paste that instead. Still stuck? [Tell us which AI]"
           "(https://github.com/rohithreddybc/judgeSense/issues/new?template=ai-problem.yml) and we'll work on it.", "", "### Contributors", "", f"**{joined}**", "",
           "| | Person | University or company | Added |", "|---|---|---|---|"]
    for key, p in sorted(people.items(), key=lambda kv: kv[1]["rows"][-1]["when"], reverse=True):
        added = ", ".join(f"[{r['kind']} #{r['number']}]({r['url']})" for r in p["rows"][:5])
        out.append(f"| <img src=\"https://github.com/{p['who']}.png?size=64\" width=\"32\" alt=\"\"> | "
                   f"[{escape(p['who'])}](https://github.com/{p['who']}) | {escape(places.get(key, ''))} | {added} |")
    out += ["| | **You?** | | Paste the line above into any AI |", "",
            "### Leaderboard", "",
            f"A model gets its score once {MIN_SHARES} different shares are in. Every run counts, and repeating a model helps.", "", "| Model | Shares in | Still needed for a score | Run by |", "|---|---|---|---|"]
    for j in sorted(board.get("judges", []), key=lambda j: (-len(j["shares"]), j["model"])):
        names = sorted({s["github"] for s in board["runs"] if (s["model"], s["app"]) == (j["model"], j["app"])},
                       key=str.lower)
        need = max(0, MIN_SHARES - len(j["shares"]))
        app = f" ({escape(j['app'])})" if j["app"] else ""
        out.append(f"| {escape(j['model'])}{app} | "
                   f"{len(j['shares'])} of 10 | {need or 'scored'} | {', '.join(escape(n) for n in names)} |")
    for j in board.get("chat_judges", []):
        need = "scored" if j["scores"] else f"{max(1, MIN_SHARES * 4 - j['useful'])} one-paste answers"
        out.append(f"| {escape(j['model'])} ({escape(j['app'])}, one paste) | {len(j['shares'])} of 10 | {need} | "
                   f"{', '.join(escape(n) for n in j['people'])} |")
    return "\n".join(out + ["", "[Full leaderboard](community/LEADERBOARD.md) · "
                            "[Everything merged](community/MERGES.md) · [All credits](community/CONTRIBUTORS.md)"])


def refresh(text: str, new: str) -> str:
    """Replace what is between the marks. A page without exactly one pair of marks is left alone."""
    if text.count(START) != 1 or text.count(END) != 1 or text.index(START) > text.index(END):
        return text
    return text[:text.index(START) + len(START)] + "\n" + new + "\n" + text[text.index(END):]


def main() -> int:
    rows = merged(listing(f"repos/{REPO}/pulls?state=closed&base=main"),
                  listing(f"repos/{REPO}/issues?state=closed"),
                  run_pulls(listing(f"repos/{REPO}/commits?path=community/results")))
    (ROOT / "community" / "MERGES.md").write_text(render(rows), encoding="utf-8", newline="\n")
    board = json.loads((ROOT / "community" / "leaderboard.json").read_text(encoding="utf-8"))
    for name in PAGES:
        page = ROOT / name
        text = page.read_bytes().decode("utf-8").replace("\r\n", "\n")
        page.write_bytes(refresh(text, block(rows, board)).encode("utf-8"))
    print(f"{len(rows)} merged")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
