# Requirements - <application name>

Fill this in once; the architect builds the whole plan from it without a second conversation. Write in any language; be concrete.
A line the architect has to guess becomes an assumption it records and you can veto, so the more exact this file is, the fewer assumptions.
Delete the hints in italics. Items marked (must) are required; the rest may be "none".

## 1. Purpose (must)
*What problem does it solve, for whom, in 3-5 sentences. What does "finished" look like for you?*

## 2. Platform and stack (must)
- Target OS / device / runtime:
- Language and framework (or "architect chooses; constraints: ..."):
- Installed on the build machine (worker): *tools, SDK versions, services (database, share), CLIs (e.g. `gemini`, `7z`)*
- Offline or network allowed:

## 3. Functional requirements (must)
*One numbered item per behaviour. Each with a concrete example: input -> exact result. Think "what would I click / type / run, and what must I see".*
- R1.
- R2.

## 4. Interface (must for a GUI or CLI)
*Screens/windows/commands, every control with its label, what it does, validation messages, shortcuts, languages. Sketch or list.*
- Window / screen 1:
  - Controls:
  - Behaviour:
- Texts and languages (which ones, who supplies the translations):
- Look and feel (only what matters; taste stays a human acceptance item):

## 5. Data and source of truth
*Files, formats, tables, constants, reference documents, sample data. Where is the authoritative version? Attach or link it.*

## 6. Non-functional
- Performance / size limits:
- Security (secrets, permissions, what must never be logged):
- Reliability (what must never be lost; behaviour on errors, on a full disk, on no network):
- Accessibility / localisation:

## 7. Constraints
- Allowed libraries (closed list) / forbidden libraries:
- Must stay compatible with (existing code, file formats, versions):
- Coding conventions to follow:

## 8. Out of scope
*What the application must NOT do (prevents gold-plating).*

## 9. Release (must)
- Product name used in the release folder: `RELEASE/<name>-<version>/` (the version comes from the `VERSION` file):
- Version scheme and first version:
- What goes into the release (installer, single exe, folder, docs):

## 10. Acceptance
*How will you decide it is good: scenarios you will try by hand, files you will compare, numbers that must match.*

## 11. Open questions for the architect
*Anything you are unsure about; the architect asks them in ONE round, or decides and records the assumption.*
