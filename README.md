# cicd

Shared GitHub Actions for my repositories: the parts of CI that were solved more than once, solved once.

| Action | What it does | Who needs it |
| --- | --- | --- |
| [`actions/artifact-put`](actions/artifact-put/action.yml) | Publishes a directory as a verified artifact on S3-compatible storage | Private repositories whose pipelines cannot depend on GitHub's artifact quota |
| [`actions/artifact-get`](actions/artifact-get/action.yml) | Resolves, verifies and extracts it, in the same run or in a later one | Their consumers |

Public repositories should keep `actions/upload-artifact`: GitHub does not charge them for storage, and it needs no
credentials. Nothing here requires Cloudflare, a private service or a secret unless you use those two actions.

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

- [docs/artifacts.md](docs/artifacts.md): the contract, what is verified, retention, errors.
- [docs/architecture.md](docs/architecture.md): what belongs here, what was left out and why.

## Develop

```sh
python3 -m unittest discover -s tests   # no dependencies
tests/minio.sh                          # the same, plus a real S3 provider (Docker)
```
