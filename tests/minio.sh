#!/bin/sh
# A throwaway MinIO, the second provider of the contract. Without arguments: run every test against it.
# "start": leave it running and hand its address and credentials to the next steps of a workflow job.
# MinIO's own images and binaries were withdrawn when the project was archived (April 2026); Chainguard
# still builds it. The credentials are random and die with the container.
set -eu
image="cgr.dev/chainguard/minio@sha256:8f5871e8b468f4495c6c25abd7823e8b41dd8e74eb3c6befc0447a22bcb24ad5"
here="$(cd "$(dirname "$0")/.." && pwd)"
data="$(mktemp -d)"
mkdir "$data/conformance"
MINIO_ROOT_USER="$(openssl rand -hex 10)"
MINIO_ROOT_PASSWORD="$(openssl rand -hex 20)"
export MINIO_ROOT_USER MINIO_ROOT_PASSWORD
id="$(docker run -d --rm --user "$(id -u):$(id -g)" -p 127.0.0.1::9000 -v "$data:/data" \
  -e MINIO_ROOT_USER -e MINIO_ROOT_PASSWORD "$image" server /data)"
if [ "${1:-}" != start ]; then trap 'docker rm -f "$id" >/dev/null; rm -rf "$data"' EXIT; fi
port="$(docker port "$id" 9000/tcp | head -n 1 | sed 's/.*://')"
ready=""
for _ in $(seq 60); do
  if curl -fsS "http://127.0.0.1:$port/minio/health/ready" >/dev/null 2>&1; then ready=1; break; fi
  sleep 0.5
done
if [ -z "$ready" ]; then echo "minio did not start" >&2; docker logs "$id" >&2; exit 1; fi
if [ "${1:-}" = start ]; then
  echo "::add-mask::$MINIO_ROOT_PASSWORD"
  { echo "S3_ENDPOINT=http://127.0.0.1:$port"; echo "S3_ID=$MINIO_ROOT_USER"; echo "S3_SECRET=$MINIO_ROOT_PASSWORD"; } >> "$GITHUB_ENV"
  exit 0
fi
CICD_S3_ENDPOINT="http://127.0.0.1:$port" CICD_S3_BUCKET=conformance CICD_S3_REGION=us-east-1 \
CICD_S3_ACCESS_KEY_ID="$MINIO_ROOT_USER" CICD_S3_SECRET_ACCESS_KEY="$MINIO_ROOT_PASSWORD" \
  python3 -m unittest discover -s "$here/tests" "$@"
