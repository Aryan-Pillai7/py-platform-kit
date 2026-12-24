#!/usr/bin/env bash
# Checks the container image of a newly created service: it runs, it is small, and the scan gate works.
# Needs Docker. Compares the size with a plain single-stage build on the full python image.
set -euo pipefail
trivy=ghcr.io/aquasecurity/trivy:0.69.3
work=$(mktemp -d)
trap 'docker rm -f sample >/dev/null 2>&1 || true; rm -rf "$work"' EXIT

uv run --frozen pykit new sample --in "$work"
cd "$work/sample"
docker build -q -t sample .
docker build -q -t sample-plain -f - . <<'PLAIN'
FROM python:3.13
WORKDIR /app
COPY . .
RUN pip install vendor/*.whl .
CMD ["sample"]
PLAIN
size() { docker image inspect -f '{{.Size}}' "$1"; }
small=$(size sample) plain=$(size sample-plain)
echo "Image size: $((small / 1000000)) MB, plain build: $((plain / 1000000)) MB, $((100 - small * 100 / plain))% smaller"

if docker run --rm sample; then echo "The image started without its production secrets"; exit 1; fi
docker run -d --name sample -e APP_ENV=dev -p 8080:8080 sample >/dev/null
for _ in $(seq 20); do curl -fs localhost:8080/healthz && break; sleep 1; done
curl -fs localhost:8080/healthz | grep -q '"status": "ok"'
docker stop -t 10 sample >/dev/null
[ "$(docker inspect -f '{{.State.ExitCode}}' sample)" = 0 ]
echo; echo "Runs as user $(docker inspect -f '{{.Config.User}}' sample), healthy, stops cleanly"

scan() {
  docker save -o image.tar "$1"
  docker run --rm -v "$PWD/image.tar:/image.tar:ro" -v "$work/cache:/root/.cache" "$trivy" image \
    --quiet --input /image.tar --scanners vuln --severity CRITICAL --ignore-unfixed --exit-code 9
}
scan sample
echo "Scan: no critical vulnerabilities with a fix"
docker pull -q python:3.8.0-alpine
code=0; scan python:3.8.0-alpine >/dev/null || code=$?
[ "$code" = 9 ]
echo "Scan gate: an image with known critical vulnerabilities is stopped"
