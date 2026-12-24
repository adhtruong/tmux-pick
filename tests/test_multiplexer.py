"""Tests for multiplexer backend detection and operations."""

import os
import pathlib
import subprocess
import sys

import pytest

from tmux_pick import core, multiplexer
from tmux_pick.multiplexer import NoneBackend, RexBackend, TmuxBackend, detect_backend

ENV_VARS = (
    "TMUX",
    "REX_BLOCK",
    "REX_SESSION",
    "REX_ORIGIN_BLOCK",
    "REX_ORIGIN_SESSION",
    "PANE_PATH",
    "PICK_CWD",
    "PATTERN_SELECT",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, NoneBackend),
        ({"TMUX": "x"}, TmuxBackend),
        ({"REX_BLOCK": "b"}, RexBackend),
        # tmux started inside a Rex block inherits REX_BLOCK
        ({"TMUX": "x", "REX_BLOCK": "b"}, TmuxBackend),
        ({"TMUX": "x", "REX_ORIGIN_SESSION": "s"}, RexBackend),
    ],
)
def test_detect_backend(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], expected: type
) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert isinstance(detect_backend(), expected)


@pytest.mark.parametrize(
    ("name", "expected"),
    [("zsh", True), ("-bash", True), ("fish", True), ("vim", False), ("", False)],
)
def test_is_shell(name: str, expected: bool) -> None:
    assert multiplexer._is_shell(name) is expected


def test_pane_path_uses_caller_cwd(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PICK_CWD", "/caller")
    assert NoneBackend().pane_path() == "/caller"


def test_run_raises_on_failure_and_missing_binary() -> None:
    with pytest.raises(RuntimeError):
        multiplexer._run(["false"])
    with pytest.raises(RuntimeError):
        multiplexer._run(["no-such-binary-tmux-pick"])


def test_mpx_failure_exits_nonzero(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    monkeypatch.setattr(
        sys, "argv", ["tmux_pick", "mpx", "open-window", str(tmp_path), "exit 3"]
    )
    with pytest.raises(SystemExit) as exc:
        core.main()
    assert exc.value.code == 1


def test_execute_defaults_pattern_select(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    config = tmp_path / "c.toml"
    _ = config.write_text(
        "[[patterns]]\nname='t'\nregex='x'\naction='a'\nenabled=true\n"
        "[actions.a]\ncommand='test -x \"$PATTERN_SELECT\"'\n"
    )
    monkeypatch.setenv("PATTERN_CONFIG", str(config))
    # Registers the variable so monkeypatch removes it again afterwards.
    monkeypatch.setenv("PATTERN_SELECT", "")
    monkeypatch.delenv("PATTERN_SELECT")
    core.execute_action_from_selection("hi\tt")
    assert os.environ["PATTERN_SELECT"].endswith("bin/pattern_select")


def test_rex_capture_unwraps_and_caps(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake_run(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "line\n" * 5000, "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    out = RexBackend().capture()
    assert "--unwrap" in calls[0]
    assert out.count("\n") == multiplexer.SCROLLBACK_LINES
