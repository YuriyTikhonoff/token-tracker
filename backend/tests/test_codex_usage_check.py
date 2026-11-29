import subprocess

import pytest

from token_tracker import codex_usage_check as check

BANNER = """Reading additional input from stdin...
OpenAI Codex v0.154.0
--------
model: some-model
sandbox: read-only
--------
user
Reply with just the word "ok" and nothing else.
warning: Model metadata for `some-model` not found.
"""

API_ERROR = (
    'ERROR: {"type":"error","status":400,"error":{"type":"invalid_request_error",'
    '"message":"The \'some-model\' model is not supported when using Codex with a ChatGPT account.",'
    '"code":"model_not_found"}}'
)


def test_the_api_message_is_the_reason():
    stderr = BANNER + API_ERROR + "\n" + API_ERROR + "\n"
    assert check.failure_reason(stderr, 1) == (
        "The 'some-model' model is not supported when using Codex with a ChatGPT account."
    )


def test_a_coloured_error_line_is_read_too():
    # As Codex prints it: the label in bold red, then reset.
    coloured = API_ERROR.replace("ERROR:", "\x1b[1m\x1b[31mERROR:\x1b[0m \x1b[0m", 1)
    assert check.failure_reason(BANNER + coloured + "\n", 1) == (
        "The 'some-model' model is not supported when using Codex with a ChatGPT account."
    )


def test_a_plain_error_line_is_kept_as_it_is():
    assert check.failure_reason(BANNER + "ERROR: stream disconnected\n", 1) == "stream disconnected"


def test_without_an_error_line_the_last_line_is_the_reason():
    assert check.failure_reason("starting\nnot logged in\n\n", 1) == "not logged in"


def test_with_nothing_on_stderr_the_exit_status_is_the_reason():
    assert check.failure_reason("", 2) == "codex exited with status 2"


def _fake_run(returncode=0, stderr="", raises=None):
    def run(*_args, **_kwargs):
        if raises:
            raise raises
        return subprocess.CompletedProcess(["codex"], returncode, stdout="", stderr=stderr)

    return run


def test_a_failed_turn_raises_with_codex_s_reason(monkeypatch):
    monkeypatch.setattr(check.subprocess, "run", _fake_run(1, BANNER + API_ERROR))
    with pytest.raises(check.CodexCheckError, match="not supported when using Codex"):
        check.trigger_fresh_turn()


def test_a_successful_turn_raises_nothing(monkeypatch):
    monkeypatch.setattr(check.subprocess, "run", _fake_run(0, BANNER))
    check.trigger_fresh_turn()


def test_the_turn_names_its_own_model_not_the_one_in_codex_s_config(monkeypatch):
    calls = []

    def run(args, **_kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="", stderr=BANNER)

    monkeypatch.setattr(check.subprocess, "run", run)
    check.trigger_fresh_turn()
    [args] = calls
    assert args[args.index("--model") + 1] == check.MODEL


def test_a_missing_codex_command_is_named(monkeypatch):
    monkeypatch.setattr(check.subprocess, "run", _fake_run(raises=FileNotFoundError("codex")))
    with pytest.raises(check.CodexCheckError, match="codex command was not found"):
        check.trigger_fresh_turn()


def test_a_turn_that_hangs_is_reported(monkeypatch):
    monkeypatch.setattr(
        check.subprocess, "run", _fake_run(raises=subprocess.TimeoutExpired(["codex"], 60))
    )
    with pytest.raises(check.CodexCheckError, match="did not answer within 60 s"):
        check.trigger_fresh_turn(timeout=60)
