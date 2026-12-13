# Architecture

| Who | Owns |
| --- | --- |
| GitHub Actions | Coordination, execution, checks, and the truth about runs and jobs |
| FORJEN | Analysis, limits, admission, certification. It receives files and knows nothing about storage |
| `cicd` (this repository) | Actions that several repositories need and none should own |
| `engineering-infra` (private) | Buckets, credentials, retention, cost |
| The consuming repository | Its commands, tests, runners and secrets |

This repository does not depend on FORJEN and FORJEN does not depend on it, so neither has to be released first.

## Admission

A component enters when two repositories need it, or when one has a measured problem that is not its own. It replaces
what it generalises: the old copy is removed in the same change that adopts it.

## Left out on purpose

- **A dispatcher workflow per technology.** Consumers run one command that their own `mise.toml` defines, the same one
  a person runs. A profile that wrapped it would add a second definition to keep in step.
- **A GitHub Artifacts backend inside the actions.** Public repositories already have `upload-artifact`, free.
- **An authentication service.** R2 does not accept GitHub's OIDC tokens. Keys limited to one bucket are enough, and
  provenance does not rest on them.
- **Replication to a second provider.** Portability is proven by running the same tests elsewhere, not by paying twice.
- **The AWS CLI, boto3 or Node.** Some of the runners have none of them. Four signed requests are about a hundred lines
  of standard library, verified against a real provider.

## Versions

SemVer tags on immutable releases; consumers pin the commit. A change of contract that an old consumer cannot read is a
new major version with its own key prefix. A consumer rolls back by reverting the pull request that moved its pin.
