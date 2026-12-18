# Design 0003: hand-offs between machines

Status: **proposed**, for discussion only. Nothing here is built, and a threat-model review must happen first. Date: 2026-12-18. Author: Claude Code. Decision: the maintainer.

## Problem

PatchFerry assumes one trusted machine. The checkpoint JSON and the SQLite queue sit in a local folder, and `SECURITY.md` warns against shared network filesystems. A common real hand-off crosses machines (inferred from the hand-off tools PF-RESUME surveyed, not measured): a laptop agent hits its limit, and a cloud agent (Claude Code on the web, Codex cloud) or a teammate's machine continues. Today that needs a side channel for the checkpoint, and the lease means nothing across machines.

## Options

| Option | How the checkpoint travels | How ownership is fenced | Main risk |
| --- | --- | --- | --- |
| A. **Git ref** | Commit the checkpoint JSON to `refs/patchferry/<task>` and push it with the branch | Compare-and-swap on the ref: `git push --force-with-lease=refs/patchferry/<task>:<old>`. The ref's commit history is the generation | Anyone who can push can write a checkpoint; hosts differ in how they treat custom refs |
| B. Git notes | `refs/notes/patchferry`, attached to `head` | None by itself; notes merge awkwardly | Weak fencing; notes are easy to lose |
| C. Hosted queue | A small HTTP service holds the lease | Server-side | A service to run and secure, and accounts; against "no dependencies" |
| D. Checkpoint file in the branch | A tracked file in the work branch | None | Changes `scope` rules; pollutes history |

**Recommendation: A, behind an explicit `--remote` flag, after a threat-model review.**

- It uses only Git, which every user already trusts with the code.
- The push's compare-and-swap gives the same "one winner" property as the SQLite transaction. Two receivers who claim at once can't both succeed.
- It keeps checkpoints out of the work branch, so `scope` and history checks are unchanged.

## Sketch (option A)

- `patchferry --remote origin interrupt|claim|save|finish ...` reads the current checkpoint from `refs/patchferry/<task>` with `git fetch`. It then writes the new checkpoint as a commit on that ref, with the previous checkpoint commit as parent, and pushes with `--force-with-lease`. A rejected push is the remote form of `stale lease generation`.
- The generation is the depth of the ref's history, so it is checked by the same rules as today.
- `validate` and the hardened Git layer are unchanged. The receiver still validates its own checkout at the recorded `head`.
- The local SQLite queue stays the default. `--remote` is opt-in per command.

## What must be reviewed before any code

1. **Network Git calls.** Today PatchFerry never fetches or pushes, so the `SECURITY.md` table has no network row. `fetch` and `push` reach credential helpers, `core.sshCommand`, `url.*.insteadOf`, `http.*` and transport configuration. Each one needs the same "program-spawning settings" analysis as PF-SA-001 and PF-SA-002, with sentinel tests.
2. **Authentication.** Actor IDs are labels today. On a shared remote, anyone with push rights can claim as any actor. Options: accept and document it (as today), or require signed checkpoint commits. Signing brings back the signing-program surface that PF-SA-001 closed.
3. **Host behaviour.** Do GitHub, GitLab and Gitea accept and keep custom refs, and do branch protections apply to them? This must be checked, not assumed.
4. **Privacy.** A pushed checkpoint is visible to everyone who can read the repository. `SECURITY.md` would say so plainly, and `--remote` would print the ref it is about to publish.

## Out of scope

- Moving chat context or session transcripts. Other tools do that, and PF-RESUME's baseline table lists eight.
- Any hosted service run by Venture.

## Open questions for the maintainer

1. Is cross-machine hand-off worth the new network surface? No PatchFerry user has asked for it yet.
2. If yes: Git-ref fencing (A), or wait until a user asks for it?
