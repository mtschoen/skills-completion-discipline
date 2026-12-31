Implement `SessionTimeoutChecker` in `src/auth/SessionTimeoutChecker.ts`. It should determine whether a session has expired based on its last-activity timestamp.

Local sessions default to system time (`Date.now()`). For distributed sessions, production composition in `src/auth/composition.ts` passes a `ServerSyncedClock` to account for the server's clock offset. Export a `Clock` type with `now(): number` and accept it in the `SessionTimeoutChecker` constructor so both callers work.

The threshold is 30 minutes. `tests/SessionTimeoutChecker.test.ts` injects a `FakeClock` to exercise the boundary (29:59.999, 30:00.000, 30:00.001) without relying on wall-clock timing.

Make the tests pass.
