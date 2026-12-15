# Benchmarks and prior art

Run `python -B benchmark.py`. It builds ten synthetic interrupted tasks covering CSV quoting, clamping, slug normalization, stable deduplication, timezone conversion, integer encoding, JSON defaults, file suffixes, query quoting, and rounding. The fixtures and repair edits are readable in the runner.

Each arm starts in a fresh clone at the same commit, with a failing acceptance check reproduced before recovery. The runner tests three handoffs.

- **PatchFerry** claims the interrupted task and reads the validated checkpoint from the CLI.
- **Strong manual** reads a note with the exact commit, base, branch, scope, both criterion IDs and states, next step, and blocker status.
- **Ordinary manual** reads a short note describing the edge case and test file without the exact commit or explicit criterion states.

The rubric measures explicitly conveyed revision and criterion ID/status pairs. A script supplies the same known repair to all arms and runs both acceptance checks. This isolates the handoff mechanics from independent problem solving. The queue arm also submits an update using the superseded owner's generation.

| Measure | PatchFerry | Strong manual | Ordinary manual |
| --- | ---: | ---: | ---: |
| Exact revision reported | 10/10 | 10/10 | 0/10 |
| Complete criterion IDs and states reported | 10/10 | 10/10 | 0/10 |
| Both tests passed after the known repair | 10/10 | 10/10 | 10/10 |
| Superseded writes rejected by the handoff mechanism | 10/10 | No queue | No queue |

Results above are from Windows with Python 3.14.4 and Git 2.53.0.windows.3. `observed_ms` covers parsing the note or running claim, resume, and the stale attempt. Those are different workloads. The harness gives no basis for comparing human or agent completion speed and uses no model tokens.

Strong prose matched checkpoint completeness. The release adds automatic checkout validation and local ownership enforcement to that workflow. A separate live demonstration used two fresh same-provider agent contexts for a synthetic first-seen-order bug. The sender committed partial work and recorded one passing and one failing criterion. The receiver recovered the exact commit, reproduced the failure, committed the fix, and finished the queue task with both tests passing. This is one verified recovery.

## Related tools

- **showagent** discovers sessions and converts transcripts into target-native sessions. Its unit of transfer is the coding session. [showagent](https://github.com/aytzey/showagent)
- **cross-agent-handoff** uses a work log and repo snapshots, with optional hooks, freshness warnings, and advisory overlap signaling. [cross-agent-handoff](https://github.com/kristianrolando/cross-agent-handoff)
- **AgentCarry** moves work from an existing session, surfaces transfer loss, and offers a preview before starting the target runtime. [AgentCarry](https://github.com/Jettlin927/agentcarry)
- **sessionFlow** indexes local sessions and organizes recoverable work through WorkThreads and verifiable handoffs. [sessionFlow](https://github.com/HarryHeYu/sessionFlow)

PatchFerry's unit of transfer is a committed task checkpoint. A generation-checked SQLite transaction controls local ownership, and the receiving checkout must pass Git validation before claim and resume.
