# 00 Assumptions and definition of done

Fill every <<placeholder>>. After one round of blocking questions to the user, ASSUME the rest and write the assumption here.

## Product
- What is built: <<one paragraph>>
- For whom / usage: <<users, scenario>>
- Platform / target device: <<OS, runtime, device>>
- UI language / locale: <<e.g. pl-PL>>

## Source of truth
- <<original code / specification / API / standard - path or URL; or "none: the supervisor writes the spec and reference data">>
- Rule: the worker never invents constants, formulas or texts. They come from here or from AGENT/spec/*.

## Constraints
- <<legal/store/licence/security/performance/offline/size limits>>

## Out of scope
- <<what is explicitly NOT built>>

## Definition of done (product level)
Every item has an ID (D1, D2, ...). Every item except `(human)` ones must be covered by at least one step (`Covers: D1` in
that step); `(ui)` items by a GUI scenario (`"covers": ["D4"]` in AGENT/scenarios/*.json); `flow lint` fails otherwise and `flow final` prints the matrix. Write items so a machine can decide them.
- D1: <<machine-checkable: e.g. `flow check` PASS with all tests; build artifact exists; CLI prints X for input Y>>
- D2: <<machine-checkable: e2e / acceptance scenario passes (name the Accept script or e2e command)>>
- D3 (human): <<human-checked: visual/UX acceptance by the user at milestone X>>
- D4 (ui): <<desktop GUI only: a user-visible behaviour proven by a click scenario in AGENT/scenarios/, e.g. "clicking Start makes the status label show Running"; delete if the project has no desktop GUI>>

## Assumptions made (the user may veto)
- <<assumption 1>>
