# GUI proof of done (FlaUI) - setup and scenario guide

`flow proof` is the last phase of a Windows desktop project: after the last plan step the autopilot starts the finished application
and clicks through the scenarios the planner wrote (`AGENT/scenarios/Pxx-*.json`). A scenario that fails becomes a **fix step**
for the plan step that built that behaviour; the worker repairs it, the gates verify it, and the proof reruns - until it passes.
`flow final` writes `AGENT/DONE` only when every scenario passed on the current commit.

> **Status:** the Python side (scenario lint, runner, fix loop, final gate) is tested on Linux with a fake driver. The FlaUI driver
> `flaui_driver.ps1` and the demo app could not be run where this was written: verify them with `flow proof --selfcheck` on the target machine.

## 1. One-time setup on the Windows machine

1. **FlaUI DLLs.** Get `FlaUI.Core.dll`, `FlaUI.UIA3.dll` and `Interop.UIAutomationClient.dll` (NuGet packages `FlaUI.UIA3` 4.x and its
   dependencies; `lib\net48` is right for Windows PowerShell 5.1) and put them into one folder, e.g. `C:\tools\flaui`.
   Example: `nuget install FlaUI.UIA3 -OutputDirectory C:\tools\flaui-pkg`, then copy the three DLLs.
2. Tell the flow where they are: `"proof": {"flaui_dir": "C:\\tools\\flaui"}` in `AGENT/flow.json` (or env `FLOW_FLAUI_DIR`).
   Without it the driver looks for **each DLL separately** in `tools/proof/lib` and then in the NuGet cache
   (`%USERPROFILE%\.nuget\packages\flaui.core`, `flaui.uia3`, `interop.uiautomationclient`; `lib\net4*` preferred). Mixed versions from a cache
   are a risk - one folder with the three DLLs of the same FlaUI release (`FLOW_FLAUI_DIR`) is the reliable setup.
3. **An interactive, unlocked desktop session.** UI automation cannot work in a service, a scheduled task without a desktop,
   a locked screen or a disconnected RDP session. Run the whole flow (`flow start`) from a logged-in desktop. Disable screen lock / sleep
   while it runs; with RDP, keep the session connected (or use a console session / `tscon`). Do not touch the mouse and keyboard during a proof run.
4. `proof.prepare`: the commands that build the application before the scenarios run, e.g.
   `"prepare": [["dotnet", "build", "-c", "Release"]]`. The scenario's `app.exe` must exist afterwards.
5. **Check everything:** `python AGENT/tools/flow.py doctor` (line `proof driver`) and
   `python AGENT/tools/flow.py proof --selfcheck` - it starts a tiny WinForms demo app, must PASS one scenario, must FAIL one deliberately wrong
   scenario and must produce a text dump of the UI tree for it. If the selfcheck is not green, nothing else about the proof can be trusted.

## 2. What a scenario is

```json
{
  "id": "P01", "title": "Start monitoring", "covers": ["D2"], "steps": ["S04", "S05"],
  "app": {"exe": "{root}/src/ServerMonitor/bin/Release/ServerMonitor.exe", "args": [], "cwd": "{root}",
          "env": {"SERVERMONITOR_HOME": "{work}"},
          "window": {"title": "Server Monitor", "match": "contains"}, "start_timeout_sec": 20},
  "setup": {"files": [{"path": "{work}/servers.json", "content": "[{\"host\": \"localhost\"}]"}]},
  "timeout_sec": 120,
  "actions": [
    {"do": "click", "target": "btnStart"},
    {"do": "expect", "target": "lblStatus", "property": "text", "equals": "Running", "timeout_sec": 5},
    {"do": "type", "target": "txtHost", "text": "localhost"},
    {"do": "select", "target": "cmbInterval", "item": "5 s"},
    {"do": "check", "target": "chkAutoStart"},
    {"do": "key", "keys": "CTRL+S"},
    {"do": "expect_window", "title": "Saved", "timeout_sec": 3},
    {"do": "click", "target": {"name": "OK", "in": "Saved"}},
    {"do": "screenshot", "name": "after-start"},
    {"do": "close_app"}
  ],
  "final": {"exit_code": 0, "files": [{"path": "{work}/servers.json", "contains": "localhost"}]}
}
```

* `{root}` project root, `{work}` an empty per-run folder (isolate the app's settings there with `app.env`), `{evidence}` the evidence folder,
  `{tools}` the template's tools folder.
* **Verbs** (closed set): `click`, `double_click`, `type`, `select`, `check`, `uncheck`, `key`, `expect`, `expect_window`, `screenshot`, `close_app`.
  `expect_window` also takes `"exists": false` (the window must be gone). The application is always closed (and killed) at the end.
  `type` **replaces** the content of the field. `key` takes `+`-joined keys: modifiers `CTRL ALT SHIFT WIN` plus one key (`A`-`Z`, `0`-`9`,
  `F1`-`F12`, `ENTER ESC TAB SPACE DEL BACKSPACE PGUP PGDN HOME END`, arrows `LEFT RIGHT UP DOWN`, or any FlaUI `VirtualKeyShort` name).
* **Only the application's own windows count.** `expect_window`, `in` and the start-up window search consider windows of the started process
  and the processes it started - an Explorer window or an editor with the same title cannot satisfy a scenario. A launcher that hands the work
  to an unrelated process (Store app activation, a service, a COM server) therefore cannot be proven this way: start the real exe directly.
* **Targets:** an AutomationId string, or `{"id"|"name", "type", "in", "index", "mouse"}`. `in` = window title or container id.
  `"mouse": true` clicks with the mouse instead of the UIA Invoke pattern - needed when the button opens a **modal dialog** (Invoke can block).
* `expect` properties: `exists enabled visible checked selected` (comparator value `true`/`false`) and `text value name count`
  (comparators `equals`, `not_equals`, `contains`, `matches`; a concrete value is mandatory). `text` = Value pattern if present, else the UIA Name
  (labels). Every `expect` polls until it holds or `timeout_sec` (default 5) - there are no fixed sleeps anywhere.
* `steps`: the plan steps that built the behaviour: a failure is sent back to them (plus the steps whose text mentions the failing AutomationId).
* `final`: what must hold after the app closed: `exit_code`, files (`exists`, `contains`, `matches`).

### Rules the plan lint enforces
Every scenario needs at least one expectation; `steps` must exist; every AutomationId used must be **mentioned by some plan step** (name the
controls in the Tests/Goal of the `Kind: ui` step: `btnStart`, `lblStatus`, ...); a `(ui)` Definition-of-done item needs a scenario that `covers` it.
Scenario files are part of the plan approval hash: changing one revokes the approval.

### Making the application testable (tell the planner)
* Give **every** control the user can touch or read an AutomationId: WinForms `control.Name`, WPF `AutomationProperties.AutomationId` / `x:Name`.
  Convention: `btn... txt... lbl... chk... cmb... lst... grd... mnu... dlg... tab...`.
* A status the user sees must be readable text (label/textbox), not only a colour or an icon.
* Pass settings/paths through environment variables or arguments so a scenario can start from a known, empty state in `{work}`.
* No modal message box at startup; an unavoidable one gets its own `expect_window` + click.

## 3. The loop

```
steps done -> flow proof (all scenarios) --PASS--> DONE -> flow final
                    |FAIL (the app misbehaves)
                    v
       fix step S<n> (Kind: fix, generated from the facts) -> worker -> gates -> commit -> rerun ALL scenarios
ERROR (no desktop, no driver, build missing) -> the run stops; fix the environment; it never creates fix steps
```
Stops with a diagnosis instead of an endless loop: `proof.max_fix_steps` (4) per scenario, and **PROOF SUSPECT** when the same failure
repeats after `proof.suspect_after` (2) fix steps (then the scenario - a wrong id or expected value - or the fix scope is wrong).
A scenario that fails is rerun once (`proof.retries`); a pass on the rerun counts, but is listed as flaky in `flow final`.
The scenario's `timeout_sec` (default `proof.scenario_timeout_sec`, 180) is enforced twice: the driver stops about 5-20 s early and reports kind
`timeout` with a UI-tree dump; the orchestrator kills it at the limit if even that fails. An application that dies in the middle is reported as
`app_exited` (with its exit code), not as a missing control. A scenario the driver cannot execute (unknown key, a regex .NET rejects, an unknown
control `type`) is an **ERROR** (`driver`), never a fix step.

## 4. Driver contract (to plug in another tool)
`<driver...> SCENARIO.json RESULT.json EVIDENCE_DIR` and `<driver...> probe`; see the docstring of `tools/flowlib/proof.py`.
Set `"proof": {"driver": ["your.exe", "args"]}`. Evidence must be text; the local model cannot look at screenshots.
