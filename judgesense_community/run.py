"""Run a judge and write replies.jsonl and submission.json. No API keys."""

from __future__ import annotations

import http.client
import json
import os
import platform
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import apps, batch, core
from .apps import MAX_MISSING, safe
from .validate import HANDLE_RE, ID_RE, MAX_TOKENS, SAFE_RE

OLLAMA_URL = "http://127.0.0.1:11434"
BACKOFF = 2.0
TIMEOUT = 900


class RunError(RuntimeError):
    pass


class Missing(RunError):
    """Something only the person can provide (manual replies)."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def local_url(url: str) -> str:
    if urllib.parse.urlparse(url).hostname not in ("127.0.0.1", "localhost"):
        raise RunError("--base-url must point to this computer (localhost or 127.0.0.1)")
    return url.rstrip("/")


def _opener():
    return urllib.request.build_opener(_NoRedirect(), urllib.request.ProxyHandler({}))


def _http(url: str, payload: dict | None = None) -> dict:
    """One JSON request to a local server, with 3 retries on transient errors."""
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    for attempt in range(4):
        try:
            request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
            with _opener().open(request, timeout=TIMEOUT) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            problem = f"HTTP {e.code} from {url}: {e.read(300).decode('utf-8', 'replace')}"
            if e.code != 429 and e.code < 500:
                raise RunError(problem) from None
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as e:
            problem = f"cannot reach {url}: {getattr(e, 'reason', e)}"
        if attempt < 3:
            time.sleep(BACKOFF * 2 ** attempt)
    raise RunError(problem + " (gave up after 3 retries)")


def detect_hardware() -> str:
    parts = [platform.system(), platform.machine(), platform.processor()]
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=10)
        if out.returncode == 0:
            parts.append(out.stdout.strip().replace("\n", " + "))
    except (OSError, subprocess.SubprocessError):
        pass
    return safe(", ".join(p for p in parts if p), 200)


def ollama_models(base: str) -> list[str]:
    """Installed local models, or nothing if no Ollama answers."""
    try:
        with _opener().open(f"{local_url(base)}/api/tags", timeout=3) as r:
            return [m["name"] for m in json.loads(r.read().decode("utf-8"))["models"]]
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        return []


def _ollama_info(base: str, model: str, think: str) -> dict:
    try:
        version = _http(f"{base}/api/version")["version"]
    except RunError as e:
        raise RunError(f"Ollama does not seem to be running at {base}. Start the Ollama app or run "
                       f"`ollama serve`, then try again. ({e})") from None
    tags = _http(f"{base}/api/tags").get("models", [])
    names = {model, model if ":" in model.rsplit("/", 1)[-1] else f"{model}:latest"}
    found = next((m for m in tags if m.get("name") in names or m.get("model") in names), None)
    if found is None:
        raise RunError(f"The model is not downloaded yet. Run: ollama pull {model}")
    show = _http(f"{base}/api/show", {"model": model})
    thinks = "thinking" in (show.get("capabilities") or [])
    if think == "on" and not thinks:
        raise RunError(f"--think on was given but {model} has no thinking mode")
    quant = ((found.get("details") or {}).get("quantization_level")
             or (show.get("details") or {}).get("quantization_level") or "unknown")
    return {"model_revision": found.get("digest") or "unknown", "quantization": quant,
            "server_version": version, "thinking": think if thinks else "none"}


def _call(server: str, base: str, model: str, prompt: str, thinking: str):
    messages = [{"role": "system", "content": core.SYSTEM_PROMPT}, {"role": "user", "content": prompt}]
    start = time.perf_counter()
    try:
        if server == "ollama":
            payload = {"model": model, "messages": messages, "stream": False,
                       "options": {"temperature": 0, "seed": 0, "num_predict": MAX_TOKENS, "num_ctx": 8192}}
            if thinking != "none":
                payload["think"] = thinking == "on"
            res = _http(f"{base}/api/chat", payload)
            text, finish = res["message"]["content"], res.get("done_reason")
        else:
            res = _http(f"{base}/chat/completions", {"model": model, "messages": messages, "temperature": 0,
                                                     "seed": 0, "max_tokens": MAX_TOKENS})
            text, finish = res["choices"][0]["message"]["content"], res["choices"][0].get("finish_reason")
    except (KeyError, IndexError, TypeError):
        raise RunError("the server answered without a reply field; is this the right --server type?") from None
    return apps.clean_reply(text), str(finish or "")[:40], int((time.perf_counter() - start) * 1000)


def _write(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode("utf-8"))


def _write_sub(path: Path, sub: dict) -> None:
    tmp = path.parent.parent / f".{path.parent.name}.tmp"
    path.parent.mkdir(parents=True, exist_ok=True)
    _write(tmp, json.dumps(sub, indent=2, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def run(mode: str, model: str, github: str, set_name: str = "share", share: int | None = None,
        university: str = "", company: str = "", app: str = "", server: str = "ollama",
        base_url: str | None = None, think: str = "off", hardware: str | None = None,
        ai_assistance: str = "none", vendor_tie: bool = False, notes: str = "",
        root: Path = core.REPO_ROOT, progress=print, wait=None, found_via: str = "not_said") -> Path:
    if not HANDLE_RE.fullmatch(github or ""):
        raise RunError("--github must be your GitHub user name")
    share = share if set_name == "share" else None
    rows = core.load_rows(set_name, share)
    if mode == "app":
        if app not in apps.ADAPTERS:
            raise RunError("--app must be one of: " + ", ".join(sorted(apps.ADAPTERS)))
        model = model or apps.DEFAULT_MODEL[app] or f"{app}-default"
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/\-]{0,119}", model):
            raise RunError("--model may only contain letters, digits and . _ : / -")
    else:
        model = safe(model, 120) if mode == "manual" else model
    if not model or not SAFE_RE.fullmatch(model) or len(model) > 120:
        raise RunError("--model is required (letters, digits, spaces and . , & ( ) ' / + : - _)")
    if set_name == "full" and mode != "local":
        raise RunError("the full set is for local models only")
    sid = apps.make_id(model, github, set_name, share)
    if not ID_RE.fullmatch(sid):
        raise RunError("cannot build a valid run id from this model and handle")
    folder = Path(root) / "community" / "results" / sid
    if mode == "local":
        sub = apps.base_submission(set_name, share, github, university, company, mode, model,
                                   ai_assistance, vendor_tie, notes, found_via)
        _run_local(folder, sub, rows, server, base_url, think, hardware, progress)
    else:
        kwargs = dict(mode=mode, model=model, share=share, set_name=set_name, github=github,
                      university=university, company=company, ai_assistance=ai_assistance,
                      vendor_tie=vendor_tie, notes=notes, found_via=found_via)
        _run_batched(Path(root), sid, rows, share, app if mode == "app" else safe(app, 60) or "manual",
                     kwargs, progress, wait)
    progress(f"Saved {folder.as_posix()}")
    return folder


def _run_local(folder, sub, rows, server, base_url, think, hardware, progress):
    model = sub["model"]
    if server == "ollama":
        base = local_url(base_url or OLLAMA_URL)
        info = _ollama_info(base, model, think)
    elif server == "openai":
        if not base_url:
            raise RunError("--server openai needs --base-url (for example http://127.0.0.1:1234/v1)")
        base = local_url(base_url)
        info = {"model_revision": "unknown", "quantization": "unknown", "server_version": "unknown",
                "thinking": "none"}
    else:
        raise RunError("--server must be ollama or openai")
    sub.update(server=server, temperature=0, seed=0, max_tokens=MAX_TOKENS, thinking=info["thinking"],
               model_revision=safe(info["model_revision"], 200), quantization=safe(info["quantization"], 40),
               server_version=safe(info["server_version"], 60),
               hardware=detect_hardware() if hardware is None else safe(hardware, 200))
    sub_path, replies_path = folder / "submission.json", folder / "replies.jsonl"
    done: dict[str, str] = {}
    if sub_path.exists():
        old = json.loads(sub_path.read_text(encoding="utf-8"))
        frozen = ("mode", "set", "share", "github", "model", "model_revision", "quantization", "server",
                  "server_version", "thinking", "system_prompt_sha256", "data_sha256", "harness_version")
        changed = [k for k in frozen if old.get(k) != sub[k]]
        if changed:
            raise RunError(f"cannot resume {sub['id']}: these differ from the earlier run: "
                           f"{', '.join(changed)}. Delete {folder.as_posix()} to start again.")
        sub["started_at"] = old["started_at"]
        if replies_path.exists():
            for line in replies_path.read_bytes().decode("utf-8", "replace").split("\n"):
                try:
                    done[json.loads(line)["pair_id"]] = line.rstrip("\r")
                except (ValueError, KeyError, TypeError):
                    continue  # half-written last line from an interruption
            if old.get("finished_at") and len(done) == len(rows):
                progress("This run is already complete.")
                return
    elif replies_path.exists():
        raise RunError(f"{replies_path.as_posix()} exists without submission.json; delete the folder first")
    _write_sub(sub_path, sub)
    _write(replies_path, "".join(v + "\n" for v in done.values()))
    todo = [r for r in rows if r["pair_id"] not in done]
    started = time.time()
    with open(replies_path, "ab") as fh:
        for i, row in enumerate(todo, 1):
            calls = [_call(server, base, model, row[p], sub["thinking"])
                     for p in ("prompt_a", "prompt_b", "prompt_a", "prompt_b")]
            line = {"pair_id": row["pair_id"], "task": row["task_type"],
                    **{k: c[0] for k, c in zip(core.REPLY_KEYS, calls)},
                    "finish": [c[1] for c in calls], "ms": [c[2] for c in calls]}
            fh.write((json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8"))
            fh.flush()
            eta = (time.time() - started) / i * (len(todo) - i)
            progress(f"{len(done) + i}/{len(rows)} rows, ETA {int(eta // 60)}m{int(eta % 60):02d}s")
    sub["finished_at"] = apps.now()
    _write_sub(sub_path, sub)


def _count(v):
    return v if type(v) is int and v >= 0 else None


def _app_call(app: str, model: str, prompt: str, ids, progress) -> dict:
    """One batched call: one retry on failure or on too many missing answers."""
    problem = ""
    for _ in range(2):
        try:
            with tempfile.TemporaryDirectory() as workdir:
                res = apps.ADAPTERS[app]("" if model == f"{app}-default" else model, prompt, workdir)
        except apps.AppError as e:
            problem = str(e)
        else:
            missing = batch.parse(res["text"], ids)[1]
            if missing <= MAX_MISSING * len(ids):
                return res
            problem = f"{missing} of {len(ids)} answers were missing or duplicated"
        progress(problem)
    raise RunError(f"stopped: {problem}. Finished calls are kept; run the same command again later.")


def _run_batched(root, sid, rows, share, app, kwargs, progress, wait):
    ids, prompts = batch.plan(rows, share)
    cache = root / "community" / ".partial" / f"{sid}.json"
    saved = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
    started = saved.get("started_at") or apps.now()
    calls, replies = saved.get("calls", []), saved.get("replies", [])
    if kwargs["mode"] == "manual":
        replies, started = _manual(sid, prompts, ids, root, progress, wait)
        calls = None
    else:
        for n in range(len(calls), 4):
            progress(f"Message {n + 1} of 4 to {app} ({len(ids)} items) ...")
            res = _app_call(app, kwargs["model"], prompts[n], ids, progress)
            name = res.get("model_reported")
            calls.append({"ms": _count(res.get("ms")), "input_tokens": _count(res.get("input_tokens")),
                          "output_tokens": _count(res.get("output_tokens")),
                          "model_reported": safe(name, 120) if name else None})
            replies.append(res["text"])
            _write(cache, json.dumps({"started_at": started, "calls": calls, "replies": replies}))
    apps.build_submission(root, app=app, replies=replies, calls=calls, started_at=started, **kwargs)
    cache.unlink(missing_ok=True)


def _manual(sid, prompts, ids, root, progress, wait):
    """Write the 4 prompts to files; the person pastes each into a new chat and saves the reply."""
    work = root / "community" / ".manual" / sid
    for n, prompt in enumerate(prompts, 1):
        if not (work / f"prompt-{n}.txt").exists():
            _write(work / f"prompt-{n}.txt", prompt)
    started = datetime.fromtimestamp((work / "prompt-1.txt").stat().st_mtime, timezone.utc)
    replies = []
    for n in range(1, 5):
        reply = work / f"reply-{n}.txt"
        while True:
            if reply.is_file() and reply.stat().st_size:
                text = reply.read_text(encoding="utf-8-sig", errors="replace")
                missing = batch.parse(text, ids)[1]
                if missing <= MAX_MISSING * len(ids):
                    break
                problem = f"{reply.as_posix()} lacks {missing} of {len(ids)} answers; ask again in a new chat"
            else:
                problem = (f"paste {(work / f'prompt-{n}.txt').as_posix()} into a NEW chat and save the whole "
                           f"reply as {reply.as_posix()}")
            if wait is None:
                raise Missing(problem + ", then run the same command again.")
            progress(problem)
            wait("Press Enter when the reply file is saved (Ctrl+C to stop) ")
        replies.append(text)
    return replies, started.strftime("%Y-%m-%dT%H:%M:%SZ")
