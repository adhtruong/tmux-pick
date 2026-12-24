"""Multiplexer backend detection and operations (tmux, rex, or none).

Each backend is a class implementing MultiplexerBackend; detect_backend()
picks which one to use. This is the only place in the project that knows
about tmux/Rex specifics -- everything else, including action commands in
config.toml, calls back into these through the `mpx` CLI subcommand instead
of shelling out to `tmux`/`rex` directly, so a new backend means writing one
new class, not a new branch in every function.
"""

import json
import os
import subprocess
import sys
from typing import Any, Protocol


class MultiplexerBackend(Protocol):
    def capture(self) -> str: ...
    def pane_path(self) -> str: ...
    def notify(self, message: str) -> None: ...
    def run_or_send(self, command: str) -> None: ...
    def open_window(self, cwd: str, command: str) -> None: ...


def _run(args: list[str]) -> str:
    """Like subprocess.run, but raises with stderr on failure instead of
    silently returning empty output -- a failed capture() must not look
    identical to "ran fine, found nothing"."""
    try:
        result = subprocess.run(args, capture_output=True, text=True)
    except OSError as e:
        raise RuntimeError(f"could not run {args[0]}: {e}") from e
    if result.returncode != 0:
        raise RuntimeError(f"`{' '.join(args)}` failed: {result.stderr.strip()}")
    return result.stdout


SHELLS = {"bash", "dash", "fish", "ksh", "nu", "sh", "tcsh", "zsh"}
SCROLLBACK_LINES = 3000


def _is_shell(name: str) -> bool:
    return name.lstrip("-") in SHELLS


def _caller_cwd() -> str:
    """The user's working directory. bin/pattern_select runs us through
    `uv run --directory`, which makes os.getcwd() the plugin's own folder, so
    the wrapper records the original one in PICK_CWD."""
    return os.environ.get("PICK_CWD") or os.getcwd()


class TmuxBackend:
    def capture(self) -> str:
        return _run(["tmux", "capture-pane", "-p", "-J", "-S", f"-{SCROLLBACK_LINES}"])

    def pane_path(self) -> str:
        try:
            return _run(
                ["tmux", "display-message", "-p", "#{pane_current_path}"]
            ).strip()
        except RuntimeError:
            return _caller_cwd()

    def notify(self, message: str) -> None:
        subprocess.run(["tmux", "display-message", message])

    def _foreground_is_shell(self) -> bool:
        try:
            return _is_shell(
                _run(
                    ["tmux", "display-message", "-p", "#{pane_current_command}"]
                ).strip()
            )
        except RuntimeError:
            return False

    def run_or_send(self, command: str) -> None:
        if self._foreground_is_shell():
            _run(["tmux", "send-keys", command, "Enter"])
            return
        self.open_window(self.pane_path(), command)

    def open_window(self, cwd: str, command: str) -> None:
        _run(["tmux", "new-window", "-c", cwd, command])


class RexBackend:
    def __init__(self) -> None:
        # The originating pane if rex-pick set one, else the ambient block
        # this process is itself running in.
        self.session = os.environ.get("REX_ORIGIN_SESSION") or os.environ.get(
            "REX_SESSION", ""
        )
        self.block = os.environ.get("REX_ORIGIN_BLOCK") or os.environ.get(
            "REX_BLOCK", ""
        )

    def _process(self) -> dict[str, Any]:
        try:
            out = _run(
                [
                    "rex",
                    "block",
                    "call",
                    "-s",
                    self.session,
                    "-b",
                    self.block,
                    "process",
                ]
            )
        except RuntimeError:
            return {}
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            return {}

    def capture(self) -> str:
        # --unwrap joins soft-wrapped lines, like tmux's -J. rex has no line
        # limit of its own, so cap it here to match tmux.
        out = _run(
            [
                "rex",
                "capture",
                "-s",
                self.session,
                "-b",
                self.block,
                "--trim",
                "--unwrap",
            ]
        )
        return "".join(out.splitlines(keepends=True)[-SCROLLBACK_LINES:])

    def pane_path(self) -> str:
        if env_path := os.environ.get("PANE_PATH"):
            return env_path
        proc = self._process()
        return (
            proc.get("foreground", {}).get("cwd")
            or proc.get("child", {}).get("cwd")
            or _caller_cwd()
        )

    def notify(self, message: str) -> None:
        # A popup closes on completion, so there's nowhere to render this --
        # degrades the same as the no-multiplexer case rather than reaching
        # into a dotfiles-side rex.action for one status line.
        print(message, file=sys.stderr)

    def _foreground_is_shell(self) -> bool:
        return _is_shell(self._process().get("foreground", {}).get("name", ""))

    def run_or_send(self, command: str) -> None:
        if self._foreground_is_shell():
            # rex send never appends a newline (per its own --help); Enter
            # needs a separate send-key call.
            _run(["rex", "send", "-s", self.session, "-b", self.block, command])
            _run(["rex", "send-key", "-s", self.session, "-b", self.block, "enter"])
            return
        self.open_window(self.pane_path(), command)

    def open_window(self, cwd: str, command: str) -> None:
        # Split the originating block (not a new tab), anchored with -b so the
        # split lands next to the pane the pick came from rather than the
        # popup. Without the `--` separator, rex would parse `command` as its
        # own flags. COMMAND is an argv list, not a shell string, so it needs
        # the same sh -c wrapping tmux new-window gets implicitly.
        _run(
            [
                "rex",
                "split",
                "-s",
                self.session,
                "-b",
                self.block,
                "-c",
                cwd,
                "--",
                "sh",
                "-c",
                command,
            ]
        )


class NoneBackend:
    def capture(self) -> str:
        if not sys.stdin.isatty():
            return sys.stdin.read()
        print("Error: Must be run from tmux, Rex, or with stdin", file=sys.stderr)
        sys.exit(1)

    def pane_path(self) -> str:
        return os.environ.get("PANE_PATH") or _caller_cwd()

    def notify(self, message: str) -> None:
        print(message, file=sys.stderr)

    def run_or_send(self, command: str) -> None:
        self.open_window(self.pane_path(), command)

    def open_window(self, cwd: str, command: str) -> None:
        try:
            result = subprocess.run(command, shell=True, cwd=cwd)
        except OSError as e:
            raise RuntimeError(f"could not run command in {cwd}: {e}") from e
        if result.returncode != 0:
            raise RuntimeError(f"`{command}` exited with {result.returncode}")


def detect_backend() -> MultiplexerBackend:
    # Ambient $REX_BLOCK/$REX_SESSION are set for any process Rex itself
    # spawns; $REX_ORIGIN_* are set on top of that specifically by rex-pick,
    # to target the pane that triggered the popup rather than the popup
    # itself. Checking the ambient pair here (not just the origin pair)
    # means this still works if something other than rex-pick ever invokes
    # tmux-pick from inside a Rex block directly.
    #
    # TMUX comes before the ambient pair: tmux started inside a Rex block
    # inherits REX_BLOCK, but the pane the user is looking at is tmux's.
    if os.environ.get("REX_ORIGIN_SESSION") or os.environ.get("REX_ORIGIN_BLOCK"):
        return RexBackend()
    if os.environ.get("TMUX"):
        return TmuxBackend()
    if os.environ.get("REX_BLOCK"):
        return RexBackend()
    return NoneBackend()
