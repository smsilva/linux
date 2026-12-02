# Verification

- A check asserts on an output only the thing under test produces. A version line or an exit code another program could also give proves nothing (a stale binary of the same name on the `PATH`, a wheel cached under the same version).
- Every test run writes to a log named after the agent (never shared: agents run checks in parallel), and the session shows its `tail -f` line as soon as the run starts, so the owner can follow it. The log says which step is running, with no running totals. Nereus makes it deterministic in `make checks` (getnereus/nereus#1936).
