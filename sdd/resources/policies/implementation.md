# Implementation Policy 1.0.0

- One implement invocation executes exactly one READY task from one feature and then stops.
- Acquire the execution lock and a non-Git baseline snapshot before source changes. Never start a second task while a lock is active.
- Write only within the task's `allowed_paths`; approved artifacts and prohibited paths are immutable.
- Build and test through the evidence runner. Agent assertions are not evidence.
- A task becomes DONE only when dependencies are done, its lock is valid, the write-scope check passes, required build/test evidence passes, and required acceptance evidence exists.
- Approved architecture cannot be changed silently. Abort or block on drift, invalid locks, or out-of-scope changes.

