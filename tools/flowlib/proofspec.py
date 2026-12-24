"""GUI proof-of-done, part 1: the scenario files.

A scenario (AGENT/scenarios/P01-<slug>.json) is a click test written by the PLANNER, like a spec test: machine-readable, read-only
for the worker (AGENT/ is hard-protected), and covered by the plan approval hash (changing a scenario revokes the approval).
It names the application, the ordered UI actions, the expected results and the plan steps that built the behaviour:

  {"id": "P01", "title": "Start monitoring", "covers": ["D2"], "steps": ["S04", "S05"],
   "app": {"exe": "{root}/dist/App.exe", "args": [], "cwd": "{root}", "env": {"APP_HOME": "{work}"},
           "window": {"title": "My App", "match": "contains"}, "start_timeout_sec": 20},
   "setup": {"files": [{"path": "{work}/config.json", "content": "{}"}]},
   "actions": [{"do": "click", "target": "btnStart"},
               {"do": "expect", "target": "lblStatus", "property": "text", "equals": "Running", "timeout_sec": 5},
               {"do": "close_app"}],
   "final": {"exit_code": 0, "files": [{"path": "{work}/app.log", "contains": "started"}]}}

Targets are AutomationIds (a string) or {"id"|"name", "type", "in" (window title or container id), "index"}. The verbs are a closed
set (VERBS); the driver (FlaUI by default, see proof.py) must implement exactly these. `validate` is the mechanical lint: it makes
sure the scenario proves something (an expectation), names real plan steps, and that every AutomationId it uses is mentioned by
some plan step - otherwise no step is responsible for creating that control and a failure could never be routed back.
"""
import json
import re

from .util import read_text_or, sha

ID_RX = re.compile(r"^P\d+$")
VERBS = {
    "click": ("target",), "double_click": ("target",), "type": ("target", "text"), "select": ("target", "item"),
    "check": ("target",), "uncheck": ("target",), "key": ("keys",), "expect": ("target", "property"),
    "expect_window": ("title",), "screenshot": (), "close_app": (),
}
BOOL_PROPS = ("exists", "enabled", "visible", "checked", "selected")
VALUE_PROPS = ("text", "value", "name", "count")
COMPARATORS = ("equals", "not_equals", "contains", "matches")
PLACEHOLDERS = ("root", "work", "evidence", "tools")
PLACEHOLDER_RX = re.compile(r"\{(\w+)\}")
TARGET_KEYS = {"id", "name", "type", "in", "index", "mouse"}


class Scenario:
    def __init__(self, path, data=None, error=""):
        self.path, self.error = path, error
        self.data = data if isinstance(data, dict) else {}

    @property
    def id(self):
        return str(self.data.get("id", ""))

    @property
    def title(self):
        return str(self.data.get("title", ""))

    @property
    def steps(self):
        v = self.data.get("steps")
        return [str(x) for x in v] if isinstance(v, list) else []

    @property
    def covers(self):
        v = self.data.get("covers")
        return [str(x).upper() for x in v] if isinstance(v, list) else []

    @property
    def actions(self):
        v = self.data.get("actions")
        return [a for a in v if isinstance(a, dict)] if isinstance(v, list) else []

    @property
    def app(self):
        v = self.data.get("app")
        return v if isinstance(v, dict) else {}

    def rel(self, cfg):
        return self.path.relative_to(cfg.root).as_posix()


def norm_target(t):
    """A target as a dict: 'btnStart' -> {'id': 'btnStart'}; None when it is neither a string nor an object."""
    if isinstance(t, str) and t.strip():
        return {"id": t.strip()}
    if isinstance(t, dict) and (t.get("id") or t.get("name")):
        return dict(t)
    return None


def target_label(t):
    t = norm_target(t) or {}
    return str(t.get("id") or t.get("name") or "?")


def scenario_dir(cfg):
    return cfg.agent / "scenarios"


def files(cfg):
    d = scenario_dir(cfg)
    return sorted(d.glob("*.json")) if d.is_dir() else []


def load(cfg):
    out = []
    for p in files(cfg):
        try:
            out.append(Scenario(p, json.loads(read_text_or(p))))
            if not isinstance(out[-1].data, dict) or not out[-1].data:
                out[-1].error = "the file must contain one JSON object"
        except ValueError as e:
            out.append(Scenario(p, None, f"not valid JSON: {e}"))
    return out


def present(cfg):
    return bool(files(cfg))


def digest(cfg):
    """Fingerprint of all scenario files ('' when there are none): part of the plan approval and of the proof record."""
    fs = files(cfg)
    return sha("\n".join(f"{p.name}:{sha(read_text_or(p).replace(chr(13) + chr(10), chr(10)))}" for p in fs)) if fs else ""  # CRLF checkout = same digest


def resolve(data, mapping):
    """Copy of `data` with {root}/{work}/{evidence}/{tools} replaced in every string (other braces are left alone)."""
    if isinstance(data, str):
        for k, v in mapping.items():
            data = data.replace("{" + k + "}", str(v))
        return data
    if isinstance(data, list):
        return [resolve(x, mapping) for x in data]
    if isinstance(data, dict):
        return {k: resolve(v, mapping) for k, v in data.items()}
    return data


def mentions(text, token):
    return bool(token) and re.search(rf"(?<![\w]){re.escape(token)}(?![\w])", text) is not None


def responsible_steps(steps, sc, target=""):
    """Plan steps to send a failure back to: steps that mention the failing control first, then the scenario's own list."""
    first = [s for s in steps.order if target and steps.sections[s].kind() != "fix" and mentions(steps.sections[s].raw, target)]
    out = []
    for sid in first + [s for s in sc.steps if s in steps.sections]:
        if sid not in out and steps.sections[sid].kind() != "fix":
            out.append(sid)
    return out


# ---------------------------------------------------------------- validation (part of `flow lint`)
def _strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, list):
        for x in node:
            yield from _strings(x)
    elif isinstance(node, dict):
        for x in node.values():
            yield from _strings(x)


def _check_action(n, a, add):
    verb = a.get("do")
    if verb not in VERBS:
        add(f"action {n}: unknown verb {verb!r} (use one of {', '.join(VERBS)})")
        return
    for key in VERBS[verb]:
        if a.get(key) in (None, ""):
            add(f"action {n} ({verb}): missing '{key}'")
    if "target" in VERBS[verb] and a.get("target") not in (None, ""):
        t = norm_target(a["target"])
        if t is None:
            add(f"action {n} ({verb}): target must be an AutomationId string or an object with 'id' or 'name'")
        elif set(t) - TARGET_KEYS:
            add(f"action {n} ({verb}): unknown target key(s): {', '.join(sorted(set(t) - TARGET_KEYS))}")
    if "timeout_sec" in a and not (isinstance(a["timeout_sec"], (int, float)) and 0 < a["timeout_sec"] <= 60):
        add(f"action {n} ({verb}): timeout_sec must be a number in (0, 60]")
    if verb == "expect":
        prop = a.get("property")
        if prop not in BOOL_PROPS + VALUE_PROPS:
            add(f"action {n} (expect): property {prop!r} invalid (use one of {', '.join(BOOL_PROPS + VALUE_PROPS)})")
        given = [c for c in COMPARATORS if c in a]
        if len(given) > 1:
            add(f"action {n} (expect): give one comparator, not {', '.join(given)}")
        elif not given and prop in VALUE_PROPS:
            add(f"action {n} (expect): property '{prop}' needs a comparator ({', '.join(COMPARATORS)}) with a concrete value")
        elif given and prop in BOOL_PROPS and not isinstance(a[given[0]], bool):
            add(f"action {n} (expect): property '{prop}' is true/false, give a boolean")
        if given and prop in VALUE_PROPS and (a[given[0]] in ("", None)):
            add(f"action {n} (expect): the expected value is empty (state the exact text/number)")
        if "matches" in a:
            try:
                re.compile(str(a["matches"]))
            except re.error as e:
                add(f"action {n} (expect): 'matches' is not a valid regular expression: {e}")


def validate(cfg, steps, scens=None):
    """(errors, warnings) for all scenario files; [] when the project has none. Messages start with 'scenario Pxx:'."""
    errs, warns = [], []
    scens = load(cfg) if scens is None else scens
    if not scens:
        ui = [s for s in steps.order if steps.sections[s].kind() == "ui"]
        if ui:
            warns.append(f"plan: {len(ui)} Kind: ui step(s) ({', '.join(ui[:4])}) but no GUI scenarios in AGENT/scenarios/: "
                         "the click paths of a desktop application will not be proven (ignore for a web UI)")
        return errs, warns
    from . import reqs
    dod = {i for i, _, _ in reqs.dod_items(cfg)}
    seen = {}
    for sc in scens:
        name = sc.id or sc.path.name
        E = lambda m, name=name: errs.append(f"scenario {name}: {m}")  # noqa: E731
        W = lambda m, name=name: warns.append(f"scenario {name}: {m}")  # noqa: E731
        if sc.error:
            errs.append(f"scenario {sc.path.name}: {sc.error}")
            continue
        if not ID_RX.match(sc.id):
            E("'id' must look like P01, P02, ...")
        elif sc.id in seen:
            E(f"duplicate id (also {seen[sc.id]})")
        elif not sc.path.name.startswith(sc.id):
            W(f"file name {sc.path.name} should start with the id ({sc.id}-<slug>.json)")
        seen.setdefault(sc.id, sc.path.name)
        if not sc.title.strip():
            E("missing 'title'")
        raw = "\n".join(_strings(sc.data))
        if "<<" in raw or re.search(r"\bTBD\b|\bTODO\b|\?\?\?", raw):
            E("contains an unfilled placeholder (<<...>>, TBD, TODO, ???)")
        for ph in sorted(set(PLACEHOLDER_RX.findall("\n".join(_strings({k: v for k, v in sc.data.items() if k != "setup"}))))):
            if ph not in PLACEHOLDERS and re.fullmatch(r"[a-z_]+", ph):
                E(f"unknown placeholder {{{ph}}} (known: {', '.join('{' + p + '}' for p in PLACEHOLDERS)})")
        app = sc.app
        if not str(app.get("exe", "")).strip():
            E("app.exe is missing (the program to start; {root}-relative paths are fine)")
        if "args" in app and not (isinstance(app["args"], list) and all(isinstance(x, str) for x in app["args"])):
            E("app.args must be a list of strings")
        if "timeout_sec" in sc.data and not (isinstance(sc.data["timeout_sec"], (int, float)) and sc.data["timeout_sec"] > 0):
            E("timeout_sec must be a positive number")
        win = app.get("window")
        if win is not None and not (isinstance(win, dict) and str(win.get("title", "")).strip()):
            E("app.window must be {\"title\": \"...\", \"match\": \"contains|equals|regex\"}")
        if not sc.actions:
            E("'actions' is empty")
        for n, a in enumerate(sc.actions, 1):
            _check_action(n, a, E)
        if sc.actions and not any(a.get("do") in ("expect", "expect_window") for a in sc.actions) and not sc.data.get("final"):
            E("it has no expectation (expect / expect_window / final): clicking without checking proves nothing")
        fin = sc.data.get("final", {})
        if fin and not isinstance(fin, dict):
            E("'final' must be an object")
        else:
            for f in (fin or {}).get("files", []) or []:
                if not (isinstance(f, dict) and str(f.get("path", "")).strip()):
                    E("final.files entries need a 'path'")
        if not sc.steps:
            E("'steps' is empty: name the plan step(s) that build this behaviour (a failure is sent back to them)")
        for s in sc.steps:
            if s not in steps.sections:
                E(f"step {s} is not in the plan")
            elif steps.sections[s].kind() == "doc":
                W(f"step {s} is a doc step; it cannot be responsible for behaviour")
        for d in sc.covers:
            if dod and d not in dod:
                E(f"covers {d}, which is not a Definition-of-done item")
        ids = set()
        for a in sc.actions:
            t = norm_target(a.get("target"))
            if t and t.get("id"):
                ids.add(str(t["id"]))
        text = "\n".join(steps.sections[s].raw for s in steps.order if steps.sections[s].kind() != "fix")
        for tid in sorted(ids):
            if not mentions(text, tid):
                E(f"AutomationId '{tid}' is not mentioned by any plan step: no step is responsible for creating that control "
                  "(name it in the Tests/Goal of the UI step, or fix the typo)")
    return errs, warns
