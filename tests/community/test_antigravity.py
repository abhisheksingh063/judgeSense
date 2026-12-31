import json
import sys

import pytest

from judgesense_community import apps


@pytest.mark.parametrize("model", ["", "sample-model"])
def test_antigravity_command(monkeypatch, tmp_path, model):
    # Stand in for the native executable but keep the real UTF-8 subprocess pipes.
    real_exec = apps._exec
    fake = """
import json, sys
message, = sys.stdin.readlines()
assert json.loads(message)["event"] == "user"
print(json.dumps({"event": "init"}))
print(json.dumps({"event": "result", "result": {"status": "SUCCESS",
      "response": json.loads(message)["message"]["content"],
      "usage": {"input_tokens": 30, "output_tokens": 11}}}))
"""

    def fake_exec(args, data, cwd):
        assert args[0] == "agy"
        assert "--disable-slash-commands" in args and "--no-server" in args
        assert args[args.index("--input-format") + 1] == "stream-json"
        assert args[args.index("--output-format") + 1] == "stream-json"
        settings = json.loads(args[args.index("--settings") + 1])
        assert settings["toolPermission"] == "strict"
        assert "read_file(*)" in settings["permissions"]["deny"]
        model_args = args[args.index("--model"):] if "--model" in args else []
        assert model_args == (["--model", model] if model else [])
        return real_exec([sys.executable, "-c", fake, "agy", *model_args], data, cwd)

    monkeypatch.setattr(apps, "_exec", fake_exec)
    prompt = 'line one\n"café" & <text> ' * 1800
    got = apps.ADAPTERS["antigravity"](model, prompt, str(tmp_path))
    assert got["text"] == prompt
    assert got["input_tokens"] == 30 and got["output_tokens"] == 11
    assert got["model_reported"] is None


@pytest.mark.parametrize("output", [
    "", "bad-json", '{"event":"init"}',
    '{"event":"result","result":{"status":"ERROR","response":"partial"}}',
    '{"event":"result","result":{"status":"SUCCESS","response":""}}',
])
def test_missing_or_unsuccessful_result(monkeypatch, tmp_path, output):
    monkeypatch.setattr(apps, "_exec", lambda *args: (output, 10))
    with pytest.raises(apps.AppError):
        apps.antigravity("", "judge", str(tmp_path))
