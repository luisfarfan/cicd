---
name: forjen-maintain
description: Keep a project healthy over time: dependencies, flaky checks, rules and limits, exceptions, updating the FORJEN harness, the FORJEN binary or the tools a harness requires. Use when a check is flaky, a limit no longer fits, forjen reports unable, or a tool is missing or old.
---

Run `forjen guide maintain` and follow it: it ships with the installed FORJEN.

Binary: `forjen self check|update|rollback`. Harness files: `forjen update`, `forjen harness update`.
Machine and tools: `forjen doctor`, `forjen tools check`.

When the work is done, run `forjen verify`. Only exit code 0 means done.
