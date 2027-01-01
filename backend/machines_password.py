"""The password of another machine, for the one step that needs it.

Added 2026-12-27 (h); see CONTRACT.md "Other machines", "With that machine's password". Some steps on
another machine want root there and that machine asks its user for a password (a Homebrew cask that is
a .pkg; apt on a box without passwordless root). Rivet asks for it in its own window, uses it for that
one run and forgets it.

Where the password is, and where it never is:
- The app writes it to rivet-apply's stdin (`--password-stdin`); rivet-apply writes it to ssh's stdin.
  Never an argument, an environment variable, an event, a log line or a file on this PC. Every line that
  comes back is scrubbed of it before it is shown or logged.
- On the other machine it is a shell variable that is never exported, and it is handed over through a
  FIFO in a 0700 `mktemp -d` folder: a FIFO holds no data on disk. Next to it lies a two-line helper
  (SUDO_ASKPASS) without the password in it. A trap removes the folder and stops the shell that holds
  the password on every way out.
- Why a helper at all: Homebrew's own source (Library/Homebrew/system_command.rb, utils/sudo.sh, bin/brew;
  read on a real Mac, 2026-12-27) drops root's cached login before its first use, so logging in beforehand
  does not help; it clears the environment but lets SUDO_ASKPASS through, and calls `sudo -A` when it is set.

Rules of this file:
- The password is tried ONCE (CHECK_SCRIPT, one attempt, the cached login ignored) before anything runs with
  it. Wrong: "nothing was changed", and the password is forgotten. wrap() refuses one that was not checked on that host.
- Only a step that writes gets it (machines_apply.remote); the reads before and after never do.
- Nothing escalates on THIS PC: what it starts is ssh, through machines_apply.ssh_argv.
"""
from __future__ import annotations

import sys

from common import LineStream

CHECK_TIMEOUT_S = 25
MAX_BYTES = 1024
OK, WRONG, DENIED, LOST, FAILED = "ok", "wrong", "denied", "lost", "failed"
HIDDEN = "[hidden]"

# Constant text, no single quotes (each travels as ONE single-quoted argument). The first line of
# stdin is the password; after it stdin is /dev/null, so nothing the step starts can read it.
CHECK_SCRIPT = r"""
export LC_ALL=C
IFS= read -r RIVET_PW
exec </dev/null
printf "@@RIVET begin\n"
if ! command -v sudo >/dev/null 2>&1; then echo "sudo is not installed here."; printf "@@RIVET pw-failed\n"; exit 78; fi
O=$(printf "%s\n" "$RIVET_PW" | sudo -S -k -p "" true 2>&1 >/dev/null); R=$?
unset RIVET_PW
if [ "$R" -eq 0 ]; then printf "@@RIVET pw-ok\n"; exit 0; fi
case "$O" in
  *"not in the sudoers"*|*"not allowed to"*|*"may not run sudo"*) printf "@@RIVET pw-denied\n" ;;
  *ncorrect*|*"ry again"*|*"uthentication failed"*) printf "@@RIVET pw-wrong\n" ;;
  *) printf "%s\n" "$O"; printf "@@RIVET pw-failed\n" ;;
esac
exit 77
"""

# In front of a step's own script. The writer loop hands the password to whoever opens the FIFO (the
# helper, once per root command of the step) and waits in open() the rest of the time.
# rivet_clean stops the writer twice, before and after the folder goes (2027-01-01). A shell that has only
# just been started and has not reset its traps yet loses a TERM; it then found the FIFO still there and
# waited in open() for good, with the password in its memory. After `rm -rf` the second TERM meets it in
# open() with its traps reset, or it has not looked yet and then finds no FIFO. Measured: a step that ends
# at once left the writer behind in 72 of 200 runs under dash (bash 5 of 200); with the second kill 0 of 1,200.
PREPARE = r"""
export LC_ALL=C
IFS= read -r RIVET_PW
exec </dev/null
RIVET_D=$(mktemp -d "${TMPDIR:-/tmp}/rivet.XXXXXXXX") || { echo "no private folder could be made here"; exit 78; }
RIVET_W=
rivet_clean() { if [ -n "$RIVET_W" ]; then kill "$RIVET_W" 2>/dev/null; fi; rm -rf "$RIVET_D"; if [ -n "$RIVET_W" ]; then kill "$RIVET_W" 2>/dev/null; fi; }
trap rivet_clean EXIT
trap "exit 129" HUP
trap "exit 130" INT
trap "exit 143" TERM
mkfifo -m 600 "$RIVET_D/p" || { echo "no private pipe could be made here"; exit 78; }
printf "%s\n" "#!/bin/sh" "IFS= read -r p < \"\${0%/*}/p\" && printf \"%s\\n\" \"\$p\"" > "$RIVET_D/askpass"
chmod 700 "$RIVET_D/askpass"
( trap - EXIT HUP INT TERM; trap "" PIPE; while [ -p "$RIVET_D/p" ]; do printf "%s\n" "$RIVET_PW" > "$RIVET_D/p"; done ) >/dev/null 2>&1 &
RIVET_W=$!
unset RIVET_PW
export SUDO_ASKPASS="$RIVET_D/askpass"
"""
SCRIPTS = {"check": CHECK_SCRIPT, "prepare": PREPARE}

_held: str | None = None
_checked: set = set()               # the hosts this password was right on


# --------------------------------------------------------------------------- holding it
def valid(pw) -> bool:
    return isinstance(pw, str) and 0 < len(pw.encode()) <= MAX_BYTES \
        and not any(c in pw for c in "\0\r\n")


def hold(pw: str) -> bool:
    global _held
    forget()
    if valid(pw):
        _held = pw
    return _held is not None


def read_stdin(stream=None) -> bool:
    """`--password-stdin`: one line, once. False = there was none Rivet can use."""
    raw = (stream or sys.stdin.buffer).readline(MAX_BYTES + 2)
    try:
        return hold(raw.decode().rstrip("\n"))
    except UnicodeDecodeError:
        return False


def held() -> bool:
    return _held is not None


def forget() -> None:
    global _held
    _held = None
    _checked.clear()


def line() -> str:
    return (_held or "") + "\n"


def scrub(text: str) -> str:
    return text.replace(_held, HIDDEN) if _held and text else text


# --------------------------------------------------------------------------- using it
def wrap(script: str) -> str:
    """A step's script with the password at hand: its root commands ask the helper instead of failing."""
    return PREPARE + script.replace("sudo -n ", "sudo -A ")


def checked(host: str) -> bool:
    return held() and host in _checked


def check(argv: list[str], host: str) -> tuple[str, str]:
    """One attempt on the other machine -> (ok | wrong | denied | lost | failed, what was said).
    `argv` is machines_apply.ssh_argv(..., CHECK_SCRIPT, []). A wrong one is forgotten at once."""
    try:
        ls = LineStream(argv, timeout=CHECK_TIMEOUT_S, stdin_text=line())
    except OSError as exc:
        return FAILED, str(exc)
    lines = [scrub(raw.strip()) for raw in ls.lines() if raw.strip()]
    marks = [x[len("@@RIVET "):] for x in lines if x.startswith("@@RIVET ")]
    said = " ".join(x for x in lines if not x.startswith("@@RIVET "))[:200]
    if "pw-ok" in marks:
        _checked.add(host)
        return OK, ""
    forget()
    for mark, res in (("pw-wrong", WRONG), ("pw-denied", DENIED), ("pw-failed", FAILED)):
        if mark in marks:
            return res, said
    return LOST, said or ("no answer in time" if ls.timed_out else "")


def sentence(res: str, label: str, said: str = "") -> str:
    """How a check that was not ok reads, without a full stop. Nothing has run at that point."""
    if res == WRONG:
        return f"Wrong password for {label}; nothing was changed"
    if res == DENIED:
        return f"The user Rivet logs in as on {label} is not allowed to install software there; nothing was changed"
    if res == LOST:
        return f"{label} did not answer while the password was checked" + (f" ({said.rstrip('.')})" if said else "") \
            + "; nothing was changed"
    return f"{label} could not check the password" + (f" ({said.rstrip('.')})" if said else "") + "; nothing was changed"
