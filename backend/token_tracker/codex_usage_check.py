#!/usr/bin/env python3
"""Force a fresh Codex rate-limit reading by running a trivial `codex exec`
turn, then re-running codex_ingest.py so the new rollout line lands in the DB.

Unlike Claude (usage_snapshot.py's `claude -p "/usage"`), Codex has no
side-effect-free status check: every `codex exec` invocation is a real
billed turn (~15k tokens observed for a one-word reply). Codex's rate-limit
snapshot is otherwise only as fresh as the last real turn the user happened
to run (see codex_ingest.py / CODEX.md), so unlike usage_snapshot.py this is
deliberately NOT run on a timer (watch.sh never calls it) -- only from an
explicit user-triggered refresh, where spending the tokens is the user's own
informed call rather than a background cost that compounds unattended.
"""
import argparse
import json
import re
import subprocess
from pathlib import Path

from . import codex_ingest

DEFAULT_SESSIONS_DIR = codex_ingest.DEFAULT_SESSIONS_DIR
DEFAULT_DB_PATH = codex_ingest.DEFAULT_DB_PATH

# Kept short and side-effect-free (read-only sandbox, no repo needed) to
# minimize both the token cost and the chance of the model doing real work.
PROMPT = 'Reply with just the word "ok" and nothing else.'

# The check names its own model, so it does not break when the model in
# ~/.codex/config.toml leaves the account's catalog (gpt-5.6-sol did, 29 Nov 2026).
# gpt-reserve is the catalog's fast and cheap one.
MODEL = "gpt-reserve"


# Terminal colour codes: Codex colours its `ERROR:` label even when stderr is not a terminal.
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


class CodexCheckError(Exception):
    """`codex exec` failed; the message is Codex's own reason, for the dashboard."""


def failure_reason(stderr, returncode):
    """What went wrong, from what `codex exec` wrote to stderr.

    Codex prints the API's answer as `ERROR: {"error": {"message": ...}}` (or a
    plain `ERROR: text`) after a banner of settings. The last such line wins;
    without one, the last line of stderr; without that, the exit status.
    """
    plain = _ANSI.sub("", stderr or "")
    lines = [line.strip() for line in plain.splitlines() if line.strip()]
    for line in reversed(lines):
        if not line.startswith("ERROR:"):
            continue
        text = line.removeprefix("ERROR:").strip()
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return text
        error = payload.get("error") if isinstance(payload, dict) else None
        message = error.get("message") if isinstance(error, dict) else None
        return message or text
    if lines:
        return lines[-1]
    return f"codex exited with status {returncode}"


def trigger_fresh_turn(timeout=60):
    try:
        result = subprocess.run(
            [
                "codex", "exec",
                "--skip-git-repo-check",
                "--sandbox", "read-only",
                "--model", MODEL,
                PROMPT,
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError as error:
        raise CodexCheckError("the codex command was not found") from error
    except subprocess.TimeoutExpired as error:
        raise CodexCheckError(f"codex did not answer within {timeout} s") from error
    if result.returncode != 0:
        raise CodexCheckError(failure_reason(result.stderr, result.returncode))


def run(sessions_dir=DEFAULT_SESSIONS_DIR, db_path=DEFAULT_DB_PATH):
    trigger_fresh_turn()
    return codex_ingest.run(sessions_dir, db_path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sessions-dir", type=Path, default=DEFAULT_SESSIONS_DIR)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    args = parser.parse_args(argv)

    result = run(args.sessions_dir, args.db)
    print("Triggered a fresh Codex turn and re-ingested rollout logs")
    print(f"NEW_CODEX_USAGE={result['new_usage_count']}")
    print(f"NEW_CODEX_RATE_LIMITS={result['new_rate_limit_count']}")


if __name__ == "__main__":
    main()
