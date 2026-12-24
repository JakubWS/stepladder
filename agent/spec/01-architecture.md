# 01 Architecture

Fill every <<placeholder>>. The worker reads this file only when a step names it.

## Stack (frozen)
- Language/runtime and version: <<...>>
- Build/test tool and version: <<...>>
- Allowed libraries (closed list; the supervisor adds dependencies, the worker never does): <<...>>

## Layers
- Pure logic (model/engine/data): no platform/UI/IO imports; deterministic; randomness and time only through injected interfaces.
- Storage/adapters: thin, tested on temporary files/fakes.
- UI: thin; one screen/dialog per step; no business logic.
- Forbidden imports per layer are enforced by `forbidden` rules in AGENT/flow.json (`flow sizes`).

## Directory layout
- <<src/..., tests/... - literal tree of the first levels>>

## Pattern files (the worker copies these; write them first)
- <<path of the first class + test + loader that later steps name under Read>>

## Data
- Balance/texts/constants live in data files (<<format, path>>), generated and validated by a script from the source of truth.

## Test strategy
- Pyramid: pure logic (many, fast) -> adapters on temp files -> UI-logic/view-models -> e2e/scenario harness -> device/emulator (optional).
- Every bug gets a regression test that fails first. Systems with randomness get a deterministic bot/scenario harness.

## Conventions
- Naming, error handling, logging, formatting: <<...>>
