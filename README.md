# cicd

Shared GitHub Actions for my repositories: the parts of CI that were solved more than once, solved once.

| Action | What it does | Who needs it |
| --- | --- | --- |
| [`actions/artifact-put`](actions/artifact-put/action.yml) | Publishes a directory as a verified artifact on S3-compatible storage | Private repositories whose pipelines cannot depend on GitHub's artifact quota |
| [`actions/artifact-get`](actions/artifact-get/action.yml) | Resolves, verifies and extracts it, in the same run or in a later one | Their consumers |
| [`actions/rust-setup`](actions/rust-setup/action.yml) | Installs the pinned toolchain, with retries, and a build cache that only the default branch saves | Rust projects on any runner |
| [`actions/cargo-deny`](actions/cargo-deny/action.yml) | Checks every manifest with one verified binary, and reports them all | Rust projects |
| [`actions/retry-unstarted`](actions/retry-unstarted/action.yml) | Runs again the jobs GitHub never started, never one that ran and failed | Repositories that use scarce runners (macOS arm64) |

Public repositories should keep `actions/upload-artifact`: GitHub does not charge them for storage, and it needs no
credentials. Only the two artifact actions need storage and secrets; the others need neither.

## Use

Pin a commit, with the release in a comment. Dependabot moves both.

```yaml
jobs:
  build:
    permissions:
      contents: read
      id-token: write # GitHub signs who produced the artifact
    outputs:
      dist: ${{ steps.dist.outputs.ref }}
    steps:
      # ... build into dist/ ...
      - id: dist
        uses: luisfarfan/cicd/actions/artifact-put@<sha> # v0.1.0
        with:
          name: web-dist
          path: dist
          endpoint: ${{ vars.CICD_S3_ENDPOINT }}
          bucket: ${{ vars.CICD_S3_BUCKET }}
          access-key-id: ${{ secrets.CICD_S3_WRITER_ACCESS_KEY_ID }}
          secret-access-key: ${{ secrets.CICD_S3_WRITER_SECRET_ACCESS_KEY }}
  deploy:
    needs: build
    steps:
      - uses: luisfarfan/cicd/actions/artifact-get@<sha> # v0.1.0
        with:
          ref: ${{ needs.build.outputs.dist }}
          path: dist
          endpoint: ${{ vars.CICD_S3_ENDPOINT }}
          bucket: ${{ vars.CICD_S3_BUCKET }}
          access-key-id: ${{ secrets.CICD_S3_READER_ACCESS_KEY_ID }}
          secret-access-key: ${{ secrets.CICD_S3_READER_SECRET_ACCESS_KEY }}
```

"Re-run failed jobs" works: the reference names the attempt that produced the bytes, so what succeeded is not rebuilt.

The retry is a workflow of its own:

```yaml
name: ci-retry
on:
  workflow_run:
    workflows: [ci]
    types: [completed]
permissions:
  actions: write
jobs:
  retry:
    if: github.event.workflow_run.conclusion != 'success'
    runs-on: ubuntu-24.04
    timeout-minutes: 15
    steps:
      - uses: luisfarfan/cicd/actions/retry-unstarted@<sha> # v0.1.0
```

- [docs/artifacts.md](docs/artifacts.md): the contract, what is verified, retention, errors.
- [docs/architecture.md](docs/architecture.md): what belongs here, what was left out and why.

## Develop

```sh
python3 -m unittest discover -s tests   # no dependencies
tests/minio.sh                          # the same, plus a real S3 provider (Docker)
```
