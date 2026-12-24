"""Optional sandbox for the worker's `run_command` tool (the `check` tool and the gates always run on the host).

worker.sandbox = "none" (default) | "bwrap" (Linux: read-only root, writable project, no network) | "docker" (any OS with
Docker: no network, project mounted at /work, image from worker.sandbox_image - it must contain the stack's tools).
`worker.sandbox_args` adds extra flags. The block-list in wtools stays active in every mode: the sandbox is a second wall,
not a replacement.
"""
import shutil


def mode(cfg):
    return cfg.get("worker.sandbox", "none") or "none"


def available(cfg):
    m = mode(cfg)
    return m == "none" or shutil.which({"bwrap": "bwrap", "docker": "docker"}.get(m, m)) is not None


def argv(cfg, cmd):
    """Full argv that runs the shell command `cmd` inside the sandbox."""
    m, root = mode(cfg), str(cfg.root)
    extra = list(cfg.get("worker.sandbox_args", []) or [])
    if m == "bwrap":
        # order matters: the private /tmp must come BEFORE the project bind, or a project under /tmp is hidden by it
        return ["bwrap", "--unshare-net", "--die-with-parent", "--ro-bind", "/", "/", "--tmpfs", "/tmp", "--bind", root, root,
                "--dev", "/dev", "--proc", "/proc", "--chdir", root, *extra, "--", "sh", "-c", cmd]
    if m == "docker":
        image = cfg.get("worker.sandbox_image") or ""
        if not image:
            raise ValueError("worker.sandbox_image is empty (an image with the stack's tools is required)")
        return ["docker", "run", "--rm", "--network", "none", "-v", f"{root}:/work", "-w", "/work", *extra, image, "sh", "-c", cmd]
    raise ValueError(f"unknown worker.sandbox '{m}'")
