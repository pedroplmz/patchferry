# Design 0002: the checkpoint as a claim record

Status: **proposed**, for discussion only. Nothing here is built. Date: 2026-12-18. Author: Claude Code. Decision: the maintainer.

This proposal sits between two pieces of work that already have owners, and it defers to both:

- **PF-RESUME** (patchferry #14, `check`): re-runs the checks a repository declares and compares them with the checkpoint's claims. Its writer decides the evidence format.
- **Referee** (design 0001, patchferry #5): the harness that compares claim verifiers. Its task schema is still a draft.

## Observation

A checkpoint is already a structured claim made at an exact commit: "at `head`, on `branch`, every change since `base` is in `scope`; these criteria pass, these fail, this one wasn't run". Design 0001's task is the same shape with less structure: `base`, `head`, a free-text `claim` and a list of `checks`.

With #14, the receiving side adds the other half. For each criterion, `check --run` records what a repository-declared command observed at `head`: exit code, output digest and a verdict (`verified`, `contradicted`, `unclaimed` or `not_declared`).

That means every real hand-off can produce a claim, plus independent evidence about the claim, pinned to a commit. Today that pair is printed once and thrown away.

## Proposal

### 1. Keep the evidence, don't judge with it (PatchFerry)

Checkpoint format v2 adds one optional field, `evidence`, keyed by criterion ID:

```json
"evidence": {
  "rejects-negative": {
    "check": "rejects-negative",
    "checks_revision": "<base commit the command was read at>",
    "head": "<commit it ran at>",
    "exit_code": 1,
    "output_sha256": "<digest>",
    "observed_by": "codex",
    "observed_at": "2026-12-18T17:00:00+00:00"
  }
}
```

- `validate` still accepts v1. In v2 it checks only the shape of `evidence`: known criterion IDs, a 40- or 64-hex `head` and `checks_revision`, and bounded sizes. PatchFerry never runs anything because of `evidence`, and never turns it into pass or fail. That stays with `check` and the people reading it.
- `check --run --record` (a #14 follow-up, the PF-RESUME writer's call) would write the entries, so a receiver who saves after checking passes the evidence on.
- `finish` could optionally require evidence for required criteria (`init --require-evidence`), as an opt-in policy for teams that want it.

### 2. Real hand-offs as Referee tasks (Referee, opt-in only)

A checkpoint plus the checks file at its base gives every field of a Referee task except `repo` and `license`. The free-text claim gains a structured form:

| Referee task v1 | From the checkpoint |
| --- | --- |
| `base`, `head` | `base`, `head` |
| `claim` | rendered from `completed`, `pending` and `tests` ("accepts-valid passes; rejects-negative not done") |
| `checks` | `.patchferry/checks.json` at `base` (#14) |
| `provenance` | new value, `"replayed-handoff"` |
| (new, optional) `criteria` | the checkpoint's `tests` map, so verifiers can be scored per criterion |

Labels stay sealed and separate, as design 0001 requires. The `check` evidence is a **candidate** label: whoever labels the task confirms or overrides it, and never scores it.

A repository owner would contribute a hand-off with an explicit export command, `patchferry export-task` (name to be decided), which refuses unless the repository is public and permissively licensed. Nothing is collected automatically, and nothing leaves the machine without that command.

### Why this matters

- For PatchFerry users, a hand-off carries proof the next agent can check, not only claims.
- For Referee, it is a source of realistic tasks that nobody wrote to suit a particular verifier. Seeded and synthetic tasks risk that bias.
- It keeps the line from decision 2026-12-16: Venture builds no verifier. PatchFerry records evidence, and Referee compares other people's verifiers.

## Risks

- **Leaking private code or task details.** Mitigation: export is explicit, public and permissive repositories only, and the export shows the user exactly what it writes.
- **Gaming.** A sender could write evidence by hand. Mitigation: evidence records `observed_by`, and `check` can always recompute it. Evidence is a record of an observation, not proof.
- **Format churn while #14 and design 0001 are still drafts.** Mitigation: decide nothing until both land, then fix field names with their writers.

## Open questions for the maintainer

1. Does PatchFerry record evidence (this proposal), or does `check` stay print-only?
2. Should Referee accept replayed hand-offs as a task source at all, and from what date?
3. Who owns `export-task`: PF-RESUME, REF-ADR or a new assignment?
