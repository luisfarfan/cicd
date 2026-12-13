# Artifact contract v1

An artifact is one directory, published by one job, under one name per run attempt.

```text
<type>/<run id>/<attempt>/<name>/<sha256>.tar.gz   the payload
<type>/<run id>/<attempt>/<name>/manifest.json     {"manifest": "<json text>", "provenance": "<token>"}
```

The manifest states the repository and its numeric ID, commit, ref, event, workflow and its revision, run, attempt, job
and its check run ID, matrix, platform, target, runner environment, size, file count, SHA-256, creation and expiry, and
the certification configuration the producer declares.

## Order of publication

1. The payload is written with `If-None-Match: *` and its SHA-256 signed in the request: the provider refuses a body cut
   short or altered, and never overwrites.
2. Its size is read back.
3. GitHub signs the manifest (below).
4. The manifest is written, also once. Until then the artifact does not exist: an interrupted job leaves no evidence.

A second producer of the same name in the same attempt is refused.

## Provenance

Storage credentials say which repository wrote an object, not which run. So the producer asks GitHub for an OIDC token
whose audience is `cicd-artifact:v1:sha256:<manifest digest>` and stores it next to the manifest. GitHub signs the run,
attempt, job, commit, workflow and runner, and the audience ties them to those exact bytes. Holding the storage key is
not enough to forge or move an artifact. The token grants nothing: no cloud role trusts that audience.

Its expiry is not enforced, because it is a statement about the past and not a login. When GitHub retires the key that
signed it, the artifact can no longer be verified and is refused.

## What a consumer checks

| | Same run (`ref`) | Another run (`run-id`, `workflow`, `sha`) |
| --- | --- | --- |
| Signature, audience, repository ID | yes | yes |
| Manifest equals what GitHub signed, and the key it was read from | yes | yes |
| Size, SHA-256, file count, unpacked size, safe paths, no links | yes | yes |
| Not expired | yes | yes |
| Digest announced by the producer job | yes | |
| Run, commit and attempt | this run, this commit, this attempt or an earlier one | GitHub's API: the run stands today as a success of that workflow, commit and event, from this repository |
| Producer job | `needs` | GitHub's API: that job, in that attempt, succeeded |

GitHub decides whether a run certifies; storage only holds bytes. A run that later fails, is cancelled or is running
again stops certifying. Re-running another job does not invalidate an earlier artifact.

## Retention

| Type | Days | Locked against deletion |
| --- | --- | --- |
| `transfer` | 7 | |
| `diagnostic` | 14 | |
| `report` | 30 | |
| `sourcemap` | 90 | |
| `evidence` | 90 | yes |
| `release-candidate` | 90 | yes |
| `coverage` | 365 | yes |

The bucket rules live in the private `engineering-infra` repository and follow this table. Official releases never live
here: they go to GitHub Releases, Homebrew, crates.io, PyPI or the product's own bucket.

## When not to use it

- **Never add `id-token: write` for this action to a job that a cloud role trusts and that runs the build.** It lets
  every step of the job, dependencies included, ask for a token the role accepts. A job that already has it, because it
  deploys, gains no exposure from this action; splitting the build from the deploy is still better.
- **A hand-off inside one run needs no storage of your own.** `actions/cache` with an exact key, plus a SHA-256 digest
  passed as a job output and checked before use, needs no key and no token, and the artifact quota does not refuse it.
  proxima-pos does that. These actions are for what another run has to find and trust.

## Errors

Every failure is an annotation titled `cicd: <class>` and an exit status.

| Class | Exit | Meaning | Re-run helps? |
| --- | --- | --- | --- |
| configuration | 2 | Missing input, permission or secret; a pull request from a fork has none | No |
| missing | 3 | Never published, or expired | No: run the producer |
| rejected | 4 | Identity, integrity or provenance does not hold | No: investigate |
| storage | 5 | The provider, GitHub's API or the local disk failed after 4 bounded attempts | Yes: "Re-run failed jobs" |

Do not put `continue-on-error` on required evidence. It is right for diagnostics.

## Limits

- Regular files only. A tree with links (a macOS `.app`) travels as one file, such as a `.dmg`.
- One `PUT` per payload: 5 GB at most.
- Windows producers cannot record the executable bit.
- Providers verified: MinIO in this repository's CI, and Cloudflare R2 with the same tests on 2026-12-13. AWS S3
  offers the same operations but has not been run.
