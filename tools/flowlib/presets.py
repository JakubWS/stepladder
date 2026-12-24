"""Presets: one switch for the supervisor setup. `flow preset` lists them, shows what would change and (with --apply) rewrites AGENT/flow.json.

    flow preset                       the available presets and which one this project matches
    flow preset one-card              PREVIEW of what would change (nothing is written)
    flow preset one-card --apply      write AGENT/flow.json (then commit it: the autopilot wants a clean tree)

A preset (tools/presets/<name>.json) is an overlay on AGENT/flow.json: dicts are merged, everything else is replaced, `null` DELETES a key
(back to the built-in default). The presets cover the same keys, so switching in either direction leaves nothing of the other one behind;
project-specific keys (stack, worker, writable, checkpoints, autopilot.runner_cmd, ...) are never touched - except by a preset that says so: `strata`
puts the coder on the same engine as the supervisor, so it also sets worker.backend/base_url/model/max_tokens, and its `leave` overlay gives them back
when you switch to another preset (the preview shows it). A preset is RECOGNISED by its `detect` conditions (see _matches); `strata` does not name an
address, so an engine reached through a tunnel or another port is still `strata`. install.py applies one with --preset.
The setting that matters most when switching is the supervisor endpoint/model: the preview shows it, check it before --apply.
"""
import copy
import json
from pathlib import Path

from .util import read_text_or

PRESET_DIR = Path(__file__).resolve().parents[1] / "presets"
DEFAULT = "remote"


class PresetError(Exception):
    pass


def available(preset_dir=None):
    out = {}
    for p in sorted(Path(preset_dir or PRESET_DIR).glob("*.json")):
        data = json.loads(p.read_text(encoding="utf-8"))
        out[data.get("name") or p.stem] = data
    return out


def get(name, preset_dir=None):
    presets = available(preset_dir)
    if name not in presets:
        raise PresetError(f"unknown preset '{name}'. Available: {', '.join(presets) or 'none'}")
    return presets[name]


def apply_set(data, overlay):
    """A copy of `data` with `overlay` applied: dict -> merge, None -> delete the key, anything else -> replace."""
    out = copy.deepcopy(data)
    for k, v in overlay.items():
        if v is None:
            out.pop(k, None)
        elif isinstance(v, dict):
            cur = out.get(k)
            merged = apply_set(cur if isinstance(cur, dict) else {}, v)
            if merged:
                out[k] = merged
            else:
                out.pop(k, None)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _leaves(data, prefix=""):
    flat = {}
    for k, v in data.items():
        path = f"{prefix}{k}"
        if isinstance(v, dict) and v:
            flat.update(_leaves(v, path + "."))
        else:
            flat[path] = v
    return flat


def changes(before, after):
    """[(dotted.path, old, new)] where a missing key is shown as None."""
    a, b = _leaves(before), _leaves(after)
    return [(k, a.get(k), b.get(k)) for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k) or (k in a) != (k in b)]


def _matches(value, want, cfg=None):
    """One `detect` condition: a literal, a list of literals, {"not": x}, or {"same_as": "other.key"} = equal to (and as non-empty as) the value of
    ANOTHER key of the effective config. The last one says "one engine, one model" without naming the address, so a project whose engine is
    reached through a tunnel, another port or a LAN address is still recognised."""
    if isinstance(want, dict) and "not" in want:
        return value != want["not"]
    if isinstance(want, dict) and "same_as" in want:
        return value not in (None, "") and cfg is not None and value == cfg.get(want["same_as"])
    if isinstance(want, list):
        return value in want
    return value == want


def detect(cfg, preset_dir=None):
    """Name of the preset the project's EFFECTIVE config (defaults included) matches, else 'custom'. When several match, the one with the most
    conditions wins (the `strata` setup also satisfies the loose conditions of `remote`)."""
    best, best_n = "custom", 0
    for name, p in available(preset_dir).items():
        d = p.get("detect") or {}
        if d and len(d) > best_n and all(_matches(cfg.get(path), want, cfg) for path, want in d.items()):
            best, best_n = name, len(d)
    return best


def leave(before, current, preset_dir=None):
    """`before` with the `leave` overlay of the preset it matches (`current`) applied, when that preset has one: a preset that owns a PROJECT key (strata owns
    the worker's endpoint) says how to give it back, so switching away leaves nothing of it behind. Without one: `before` unchanged."""
    p = available(preset_dir).get(current) or {}
    return apply_set(before, p["leave"]) if p.get("leave") else before


def apply_to_file(flow_json, name, preset_dir=None):
    """Rewrite a flow.json with a preset; returns the list of changes. Used by install.py and `flow preset --apply`."""
    preset = get(name, preset_dir)
    before = json.loads(read_text_or(flow_json) or "{}")
    after = apply_set(before, preset["set"])
    Path(flow_json).write_text(json.dumps(after, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return changes(before, after)


def _show(v):
    return "(default)" if v is None else json.dumps(v, ensure_ascii=False)


def preset_main(cfg, args):
    from .autopilot import lock_owner
    presets = available()
    current = detect(cfg)
    name = args.name
    if not name:
        print(f"PRESET: current={current}")
        for n, p in presets.items():
            print(f"  {n:<9}{'*' if n == current else ' '} {p.get('title', '')}")
            print(f"             {p.get('summary', '')}")
        print("Preview a switch: flow preset <name>   (nothing is written until --apply)")
        return 0
    try:
        preset = get(name)
    except PresetError as e:
        print(f"PRESET: ERROR {e}")
        return 2
    path = cfg.agent / "flow.json"
    if not path.exists():
        print("PRESET: ERROR AGENT/flow.json is missing")
        return 2
    try:
        before = json.loads(read_text_or(path))
    except ValueError as e:
        print(f"PRESET: ERROR AGENT/flow.json is not valid JSON ({e})")
        return 2
    start = before if current == name else leave(before, current)  # away from a preset that owns the worker: give the worker back first
    after = apply_set(start, preset["set"])
    diff = changes(before, after)
    print(f"PRESET: {name} ({preset.get('title', '')}); this project currently matches: {current}")
    for k, old, new in diff:
        print(f"  {k}: {_show(old)} -> {_show(new)}")
    if not diff:
        print("PRESET: nothing to change, AGENT/flow.json already has every value of this preset")
        return 0
    if not args.apply:
        print(f"PRESET: {len(diff)} change(s) NOT written; run `flow preset {name} --apply` to write AGENT/flow.json")
        return 0
    pid = lock_owner(cfg)
    if pid:
        print(f"PRESET: ERROR the autopilot is running (pid {pid}); stop it first (flow stop), then switch")
        return 2
    path.write_text(json.dumps(after, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"PRESET: applied {name} ({len(diff)} change(s)) to AGENT/flow.json. Commit it (the autopilot needs a clean tree), then run `flow doctor`.")
    for n in preset.get("needs", []):
        print(f"  needs: {n}")
    return 0
