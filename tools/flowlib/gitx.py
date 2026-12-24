"""Thin git helpers. All functions take the project root (Path)."""
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .util import NO_WINDOW


def git(root, *args, env=None):
    # core.longpaths: Windows refuses paths over 260 characters otherwise (a deep tmp/flow/Sxx-attemptN-work/files/... tree, a sandbox under %TEMP%)
    return subprocess.run(["git", "-c", "core.quotepath=off", "-c", "core.longpaths=true", *args], cwd=str(root), capture_output=True,
                          text=True, encoding="utf-8", errors="replace", env=env, **NO_WINDOW)


def is_repo(root):
    return git(root, "rev-parse", "--git-dir").returncode == 0


def has_head(root):
    return git(root, "rev-parse", "--verify", "-q", "HEAD^{commit}").returncode == 0


def changed_files(root, base="HEAD"):
    """Tracked changes vs base (staged+unstaged) plus untracked, non-ignored files. Works without a HEAD."""
    names = set()
    if has_head(root):
        names.update(git(root, "diff", "--name-only", "--no-renames", base).stdout.splitlines())  # a rename = delete + add: both are judged
    else:
        names.update(git(root, "ls-files").stdout.splitlines())
    names.update(git(root, "ls-files", "--others", "--exclude-standard").stdout.splitlines())
    return sorted(n.strip() for n in names if n.strip())


def dirty_hashes(root, base="HEAD", max_bytes=20_000_000):
    """{rel: sha1 of the working-tree content ('-' = deleted, '?' = too big to hash)} for every file `changed_files` reports. The state of
    the tree BEFORE a worker session starts: what is in it afterwards and unchanged was not written by the worker."""
    out = {}
    for rel in changed_files(root, base):
        p = Path(root) / rel
        if not p.is_file():
            out[rel] = "-"
        elif p.stat().st_size > max_bytes:
            out[rel] = "?"
        else:
            out[rel] = hashlib.sha1(p.read_bytes()).hexdigest()
    return out


def carried_over(root, changed, baseline):
    """The part of `changed` that is byte-for-byte what `baseline` (dirty_hashes before the session) recorded: not the worker's doing."""
    now = {}
    for rel in changed:
        if rel in baseline and baseline[rel] != "?":
            p = Path(root) / rel
            now[rel] = hashlib.sha1(p.read_bytes()).hexdigest() if p.is_file() else "-"
    return sorted(rel for rel, h in now.items() if baseline[rel] == h)


def file_at(root, base, rel):
    r = git(root, "show", f"{base}:{rel}")
    return r.stdout if r.returncode == 0 else None


def is_tracked(root, rel):
    """True when `rel` is known to git (HEAD or index). Outside a repository everything counts as tracked."""
    if not is_repo(root):
        return True
    return git(root, "ls-files", "--error-unmatch", "--", rel).returncode == 0


def is_clean(root):
    return git(root, "status", "--porcelain").stdout.strip() == ""


def dirty_summary(root, limit=8):
    lines = git(root, "status", "--porcelain").stdout.splitlines()
    return lines[:limit]


def diff_text(root, base="HEAD", paths=None):
    args = ["diff", base]
    if paths:
        args += ["--", *paths]
    return git(root, *args).stdout


def full_diff(root, base="HEAD", max_new_lines=200):
    """Diff vs base INCLUDING untracked files (rendered as 'new file' diffs, clipped per file)."""
    out = [diff_text(root, base)] if has_head(root) else []
    for rel in git(root, "ls-files", "--others", "--exclude-standard").stdout.splitlines():
        try:
            with open(f"{root}/{rel}", "r", encoding="utf-8") as f:
                lines = f.read().splitlines()
        except (OSError, UnicodeDecodeError):
            out.append(f"diff --git a/{rel} b/{rel}\nnew file mode 100644\nBinary or unreadable file")
            continue
        body = "\n".join("+" + l for l in lines[:max_new_lines])
        more = f"\n+... ({len(lines) - max_new_lines} more lines)" if len(lines) > max_new_lines else ""
        out.append(f"diff --git a/{rel} b/{rel}\nnew file mode 100644\n--- /dev/null\n+++ b/{rel}\n{body}{more}")
    return "\n".join(o for o in out if o)


EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def snapshot_patch(root, base="HEAD"):
    """A REAL unified patch (bytes; `git apply`-able, binary-safe) of everything that differs from `base`: edits, deletions AND untracked
    files. Built in a throw-away index, so the repository's own index and working tree are not touched. (`full_diff` above is a lossy
    summary for humans and notes: it clips new files and renders them in its own format.)"""
    fd, idx = tempfile.mkstemp(prefix="flow-index-")
    os.close(fd)
    os.unlink(idx)  # git creates it
    env = dict(os.environ, GIT_INDEX_FILE=idx)
    try:
        ref = base if has_head(root) else EMPTY_TREE
        git(root, "read-tree", ref, env=env)
        git(root, "add", "-A", "--", ".", ":(exclude)tmp", env=env)  # never the flow's own working files (earlier attempts would nest)
        r = subprocess.run(["git", "-c", "core.quotepath=off", "-c", "core.longpaths=true", "diff", "--cached", "--binary", "--full-index", ref],
                           cwd=str(root), capture_output=True, env=env, **NO_WINDOW)
        return r.stdout if r.returncode == 0 else b""
    finally:
        try:
            os.unlink(idx)
        except OSError:
            pass


def save_work(root, dest, base="HEAD", max_files=80, max_file_bytes=2_000_000, skip_prefixes=("tmp/",)):
    """Keep the complete uncommitted work (before a rollback) under `dest`: `work.patch` (see snapshot_patch), `files/<rel>` (verbatim
    copies, so recovery is a plain copy) and `MANIFEST.txt`. Returns the list of rel paths copied. Never raises on I/O trouble."""
    dest = Path(dest)
    try:
        dest.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(dest / "files", ignore_errors=True)  # a snapshot is the CURRENT work: files left by an earlier save into this dir are not part of it
        (dest / "work.patch").write_bytes(snapshot_patch(root, base))
        names = [n for n in changed_files(root, base) if not n.startswith(tuple(skip_prefixes))]
        manifest, copied = [], []
        for rel in names:
            src = Path(root) / rel
            if not src.is_file():
                manifest.append(f"D {rel}")
                continue
            size = src.stat().st_size
            if len(copied) >= max_files or size > max_file_bytes:
                manifest.append(f"- {rel} ({size} bytes, not copied: over the limit; it is in work.patch)")
                continue
            out = dest / "files" / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, out)
            copied.append(rel)
            manifest.append(f"M {rel} ({size} bytes)")
        (dest / "MANIFEST.txt").write_text("\n".join(manifest) + "\n", encoding="utf-8")
        return copied
    except OSError:
        return []


def diff_stat(root, base="HEAD"):
    return git(root, "diff", "--stat", base).stdout


def rollback(root, clean_roots=None):
    """Discard ALL uncommitted work and untracked non-ignored files; return True when the tree is clean afterwards.

    Safe only because the autopilot refuses to start on a dirty tree: whatever exists now belongs to the failed attempt.
    """
    r = git(root, "restore", "--staged", "--worktree", "--", ".")
    if r.returncode != 0:  # git < 2.23 has no 'restore'
        git(root, "reset", "-q", "--hard", "HEAD")
    git(root, "clean", "-fdq")
    return is_clean(root)


def has_remote(root):
    r = git(root, "remote")
    return r.returncode == 0 and bool(r.stdout.strip())


def commit_all(root, message):
    git(root, "add", "-A")
    r = git(root, "commit", "-q", "-m", message)
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def commit_paths(root, paths, message):
    """Commit only the given paths (bookkeeping files) without touching anything else."""
    git(root, "add", "--", *paths)
    r = git(root, "commit", "-q", "-m", message, "--", *paths)
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def short_head(root):
    return git(root, "rev-parse", "--short", "HEAD").stdout.strip()


def identity_ok(root):
    return bool(git(root, "config", "user.name").stdout.strip() and git(root, "config", "user.email").stdout.strip())


def redact(text):
    """Never let a credential embedded in a remote URL reach a log (https://user:token@host -> https://***@host)."""
    return re.sub(r"(\w+://)[^/@\s]+@", r"\1***@", text or "")


def push(root, remote="origin", timeout=120):
    """`git push <remote> HEAD` - never forced, never interactive (a credential prompt would hang an unattended run). (ok, message)."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        r = subprocess.run(["git", "push", remote, "HEAD"], cwd=str(root), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, env=env, **NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, redact(f"git push failed: {e}")[:300]
    out = redact((r.stdout + r.stderr).strip())
    return r.returncode == 0, (out.splitlines()[-1] if out else "pushed")[:300] if r.returncode == 0 else out[-300:]
