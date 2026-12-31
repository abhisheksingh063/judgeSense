"""Checks and merges community result pull requests.

Security model. This script and everything it imports come from the default
branch, and it runs on a schedule. Pull request content is only ever downloaded
through the GitHub API and parsed as data. No code from a pull request is checked
out, imported or run.

    python scripts/community_ci.py check --pr 12
    python scripts/community_ci.py sweep

`check` validates one pull request and leaves one comment on it.
`sweep` does that for every open pull request, and merges the result pull requests
that pass, outside the maintainer's quiet hours.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

REPO = os.environ.get("GITHUB_REPOSITORY", "rohithreddybc/judgeSense")
OWNER = REPO.split("/")[0]
MARK = "<!-- judgesense-community -->"
RESULT_PATH = re.compile(r"^community/results/([A-Za-z0-9._-]{1,160})/(submission\.json|replies\.jsonl)$")
MAX_BLOB = 8 * 1024 * 1024
MAX_MERGES_PER_PERSON_PER_DAY = 5
LEADERBOARD = f"https://github.com/{REPO}/blob/main/community/LEADERBOARD.md"

# Files outside contributors may not change. The pre-registered studies pin some
# of them by hash; the others hold released data, the paper or this automation.
PROTECTED = (
    "data/", "src/", "paper/", "outputs/", "tables/", ".github/",
    "judgesense-benchmark/data/", "docs/WAVE", "docs/V2", "docs/wave_",
    "analysis/parser_audit.py", "PREREGISTRATION.md", "ERRATA.md", "CITATION.cff",
    "LICENSE", "scripts/community_ci.py", "scripts/community_intake.py", "judgesense_community/validate.py",
    "community/LEADERBOARD.md", "community/leaderboard.json", "community/prompts/",
    "community/ask/", "community/answers/", "START.md", "judgesense_community/onepaste.py",
    "community/CONTRIBUTORS.md", "community/MERGES.md", "community/order.json", "community/verified.json", "community/credits.json",
)
# Protected too, but a good change is welcome: these decide which runs are accepted.
CHECKED_BY_HAND = {"judgesense_community/validate.py", "judgesense_community/onepaste.py"}


def gh(*args: str, stdin: str | None = None) -> str:
    r = subprocess.run(["gh", *args], input=stdin, capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        raise RuntimeError(f"gh {args[0]} {args[1] if len(args) > 1 else ''} failed: {r.stderr.strip()[:400]}")
    return r.stdout


def api(path: str) -> object:
    return json.loads(gh("api", path))


def listing(path: str, pages: int = 10) -> list[dict]:
    """All items of a paged API list, up to `pages` hundreds."""
    out: list[dict] = []
    for page in range(1, pages + 1):
        batch = api(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        out += batch
        if len(batch) < 100:
            break
    return out


def changed_files(sha: str) -> list[dict]:
    """Files changed by exactly this commit's branch, compared with main.

    Reading the pull request's own file list instead would describe whatever its
    head is at that moment, so a push during the check could swap the content.
    The API lists at most 300 files. A results pull request has two.
    """
    return api(f"repos/{REPO}/compare/main...{sha}").get("files") or []


def tree_errors(sha: str, files: list[dict]) -> list[str]:
    """Refuse links, executables and oversized files, from the tree of this exact commit."""
    tree = api(f"repos/{REPO}/git/trees/{sha}?recursive=1")
    if tree.get("truncated"):
        return ["The branch has too many files to check."]
    entries = {e["path"]: e for e in tree["tree"]}
    errors = []
    for f in files:
        e = entries.get(f["filename"])
        if not e or e["type"] != "blob" or e["mode"] != "100644" or e["sha"] != f["sha"]:
            errors.append(f"{Path(f['filename']).name} must be an ordinary file.")
        elif e.get("size", 0) > MAX_BLOB:
            errors.append(f"{Path(f['filename']).name} is larger than 8 MB.")
    return errors


def protected_hits(files: list[dict]) -> list[str]:
    hits = set()
    for f in files:
        for name in (f["filename"], f.get("previous_filename") or ""):
            if name and any(name == p or (name.startswith(p) and (p.endswith("/") or p.startswith("docs/")))
                            for p in PROTECTED):
                hits.add(name)
    return sorted(hits)


def is_results_pr(files: list[dict]) -> bool:
    return bool(files) and all(f["filename"].startswith("community/results/") for f in files)


def check_shape(files: list[dict]) -> tuple[str | None, list[str]]:
    """The one submission id in this pull request, and any problem with its files."""
    errors: list[str] = []
    ids: set[str] = set()
    names: set[str] = set()
    for f in files:
        m = RESULT_PATH.match(f["filename"])
        if not m:
            errors.append("Only submission.json and replies.jsonl belong in a results folder.")
            continue
        if f["status"] != "added":
            errors.append("Results that are already published cannot be changed or removed here.")
        ids.add(m.group(1))
        names.add(m.group(2))
    if len(ids) != 1:
        errors.append("Please put exactly one run in each pull request.")
    elif names != {"submission.json", "replies.jsonl"}:
        errors.append("The folder needs both submission.json and replies.jsonl.")
    sub_id = next(iter(ids)) if len(ids) == 1 else None
    if sub_id and (sub_id.startswith(".") or ".." in sub_id):
        errors.append("The folder name is not valid.")
    if sub_id and not errors and (ROOT / "community" / "results" / sub_id).exists():
        errors.append("That run is already on the leaderboard.")
    return sub_id, sorted(set(errors))


def download(files: list[dict], dest: Path) -> list[str]:
    for f in files:
        blob = api(f"repos/{REPO}/git/blobs/{f['sha']}")
        if int(blob.get("size", 0)) > MAX_BLOB:
            return [f"{Path(f['filename']).name} is larger than 8 MB."]
        (dest / Path(f["filename"]).name).write_bytes(base64.b64decode(blob["content"]))
    return []


def evaluate(pr: dict) -> dict:
    """Decide what a pull request is. Never raises on bad pull request content."""
    number = pr["number"]
    author = (pr.get("user") or {}).get("login", "")
    sha = pr["head"]["sha"]
    files = changed_files(sha)
    base = {"number": number, "sha": sha, "author": author, "id": None}
    if not is_results_pr(files):
        hits = [] if author == OWNER else protected_hits(files)
        body = pr.get("body") or ""
        return {**base, "kind": "protected" if hits else "code", "errors": hits, "unticked": "- [ ]" in body,
                "no_boxes": author != OWNER and "- [ ]" not in body and "right to submit" not in body}
    sub_id, errors = check_shape(files)
    base["id"] = sub_id
    errors = errors or tree_errors(sha, files)
    if not errors:
        from judgesense_community.validate import validate_dir
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / sub_id
            folder.mkdir()
            errors = download(files, folder)
            if not errors:
                try:
                    errors = validate_dir(folder, author=author,
                                          existing_root=ROOT / "community" / "results")
                except Exception as exc:  # a validator bug must fail closed
                    errors = [f"The checker could not read this submission ({type(exc).__name__})."]
    return {**base, "kind": "results", "errors": errors}


def quiet_hours(now: datetime | None = None) -> bool:
    """True Monday to Friday, 08:30 to 17:00 New York time. No merges then."""
    t = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    return t.weekday() < 5 and (8, 30) <= (t.hour, t.minute) < (17, 0)


def stamp(sha: str) -> str:
    return f"<!-- checked {sha} -->"


def already_answered(number: int, sha: str) -> bool:
    """True when the bot has already reported a problem with exactly this commit."""
    return any(c["body"].startswith(MARK) and stamp(sha) in c["body"] and c["user"]["type"] == "Bot"
               for c in api(f"repos/{REPO}/issues/{number}/comments?per_page=100"))


def comment(number: int, body: str) -> None:
    body = f"{MARK}\n{body}"
    for c in api(f"repos/{REPO}/issues/{number}/comments?per_page=100"):
        if c["body"].startswith(MARK) and c["user"]["type"] == "Bot":
            if c["body"].strip() != body.strip():
                gh("api", "-X", "PATCH", f"repos/{REPO}/issues/comments/{c['id']}",
                   "--input", "-", stdin=json.dumps({"body": body}))
            return
    gh("api", f"repos/{REPO}/issues/{number}/comments", "--input", "-",
       stdin=json.dumps({"body": body}))


def say(number: int, body: str) -> None:
    """Comment, but never let a failed comment stop the rest of the queue."""
    try:
        comment(number, body)
    except RuntimeError as exc:
        print(f"#{number}: comment failed: {exc}")


def clean(text: str) -> str:
    """Error text can quote submitted values, so make it inert before posting it."""
    text = re.sub(r"[`<>\[\]|*_\s]+", " ", str(text))
    for mark in ("@", "#", ":/", "www"):
        text = text.replace(mark, mark + "\u200b")
    return text[:300]


def message(res: dict) -> str:
    ticks = (" Before we can merge it, please tick the two boxes at the bottom of the description yourself "
             "if you agree with them." if res.get("unticked") else "")
    if res.get("no_boxes"):
        ticks = (" Before we can merge it, please reply \"Yes to both\" if you agree that you have the right to submit "
                 "this under the MIT License, and that your GitHub name is shown publicly as a contributor.")
    if res["kind"] == "protected" and set(res["errors"]) <= CHECKED_BY_HAND:
        return ("Thanks for the contribution. It changes a file that decides which runs are accepted, so the "
                "maintainer checks it by hand first. You don't need to change anything for that." + ticks)
    if res["kind"] == "protected":
        listed = "\n".join(f"- `{clean(x)}`" for x in res["errors"][:15])
        return ("Thanks for this. It changes files that running studies or released data depend on, "
                f"so it can't be merged as it is:\n\n{listed}\n\nPlease leave those files out, or open "
                "an issue describing the change you need.")
    if res["kind"] == "code":
        return "Thanks for the contribution. The tests will run, and a maintainer will review the code." + ticks
    if res["errors"]:
        listed = "\n".join(f"- {clean(x)}" for x in res["errors"][:15])
        return (f"Thanks for running this. The checks found something to fix:\n\n{listed}\n\nUpdate the "
                "same branch and the checks run again. If a message is unclear, reply here and we'll help.")
    wait = (" Merging pauses on weekdays from 08:30 to 17:00 New York time, so yours will go in after that."
            if quiet_hours() else " It will be merged automatically soon.")
    return f"All checks passed. Thank you!{wait}"


def merged_today(author: str) -> int:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    q = f"repo:{REPO}+is:pr+is:merged+author:{author}+merged:>={day}"
    return int(api(f"search/issues?q={q}")["total_count"])


def cmd_check(number: int) -> int:
    pr = api(f"repos/{REPO}/pulls/{number}")
    if pr["state"] != "open" or pr["base"]["ref"] != "main":
        return 0
    res = evaluate(pr)
    if not (res["kind"] == "code" and res["author"] == OWNER):
        comment(number, message(res))
    print(json.dumps({k: res[k] for k in ("number", "kind", "id", "errors")}))
    return 1 if res["errors"] else 0


def cmd_sweep() -> int:
    merged = 0
    looked: dict[str, int] = {}
    for pr in listing(f"repos/{REPO}/pulls?state=open&base=main&sort=created&direction=asc"):
        login = (pr.get("user") or {}).get("login", "")
        if pr["draft"] or (pr.get("user") or {}).get("type") != "User":
            continue
        looked[login] = looked.get(login, 0) + 1
        if looked[login] > MAX_MERGES_PER_PERSON_PER_DAY:
            continue  # one person's queue must not use up the job for everyone
        try:
            if already_answered(pr["number"], pr["head"]["sha"]):
                continue
            res = evaluate(pr)
            if res["kind"] != "results" or res["errors"]:
                if not (res["kind"] == "code" and res["author"] == OWNER):
                    say(res["number"], f"{stamp(res['sha'])}\n{message(res)}")
                continue
            if quiet_hours():
                say(res["number"], message(res))
                continue
            if res["author"] != OWNER and merged_today(res["author"]) >= MAX_MERGES_PER_PERSON_PER_DAY:
                print(f"#{res['number']}: daily limit reached, waits for tomorrow")
                continue
            if quiet_hours():
                break
            # --match-head-commit refuses the merge if the branch moved after the check
            gh("pr", "merge", str(res["number"]), "--repo", REPO, "--squash",
               "--match-head-commit", res["sha"], "--subject", f"Community run: {res['id']} (#{res['number']})",
               "--body", f"Run by {res['author']}.")
        except RuntimeError as exc:
            print(f"#{pr['number']}: {exc}")
            continue
        merged += 1
        say(res["number"], (
            f"Merged. Thank you, your run is on the [leaderboard]({LEADERBOARD}) and your name is in "
            f"[CONTRIBUTORS.md](https://github.com/{REPO}/blob/main/community/CONTRIBUTORS.md).\n\n"
            "Each judge needs several people's shares before its score can be shown. If you know "
            f"someone who would enjoy this, they can take the next share: "
            f"https://github.com/{REPO}/blob/main/CONTRIBUTE_WITH_AI.md"))
        print(f"#{res['number']}: merged {res['id']}")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"merged={merged}\n")
    print(f"merged {merged}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--pr", type=int, required=True)
    sub.add_parser("sweep")
    sub.add_parser("quiet", help="exit 0 during quiet hours, 1 otherwise")
    a = ap.parse_args()
    if a.cmd == "quiet":
        return 0 if quiet_hours() else 1
    return cmd_check(a.pr) if a.cmd == "check" else cmd_sweep()


if __name__ == "__main__":
    raise SystemExit(main())
