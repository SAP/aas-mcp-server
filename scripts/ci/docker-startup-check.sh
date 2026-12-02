#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0
#
# docker-startup-check.sh — Three-part startup check for the aas-mcp-server
# Docker image. Verifies that a given AAS component:
#   1. Responds correctly to an MCP `initialize` handshake (handshake phase).
#   2. Stays running for UPTIME_SECONDS without exiting non-zero (uptime phase).
#   3. Starts with the streamable-http transport and turns healthy through
#      `aas-mcp-server healthcheck`, while /ready reports the missing backend
#      (HTTP health phase).
#
# Used by the CI `integration-test` matrix job and runnable locally.

set -euo pipefail

# ---------------------------------------------------------------- usage --

usage() {
  cat <<EOF
Usage: $0 <component> <config-host-path> <spec-host-path>

Runs a three-part Docker startup check for one AAS MCP component.

Arguments:
  <component>          One of: aas-repo, submodel-repo, aas-registry, submodel-registry,
                       concept-description-repo, aas-discovery
  <config-host-path>   Host path to the config.yaml the container should load
  <spec-host-path>     Host path to the OpenAPI spec that config.yaml references

Environment variables:
  UPTIME_SECONDS      Seconds to wait during the uptime phase (default: 10)
  HANDSHAKE_TIMEOUT   Max seconds to wait for the tools/list reply (default: 60)
  HEALTH_TIMEOUT      Max seconds to wait for the HTTP container to turn healthy (default: 60)
  IMAGE_TAG           Docker image tag to use (default: aas-mcp-server:test)

Example:
  $0 aas-repo \\
    tests/fixtures/integration/config.yaml.template \\
    tests/fixtures/integration/specs/aas-repo-official-spec.yaml
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

if [[ $# -ne 3 ]]; then
  echo "ERROR: expected 3 positional arguments, got $#" >&2
  usage >&2
  exit 2
fi

COMPONENT="$1"
CONFIG_PATH="$2"
SPEC_PATH="$3"

UPTIME_SECONDS="${UPTIME_SECONDS:-10}"
HANDSHAKE_TIMEOUT="${HANDSHAKE_TIMEOUT:-60}"
HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-60}"
IMAGE_TAG="${IMAGE_TAG:-aas-mcp-server:test}"

# ---------------------------------------------------------------- setup --

# Resolve to absolute paths so `docker run -v` works regardless of the caller's cwd.
CONFIG_PATH="$(cd "$(dirname "$CONFIG_PATH")" && pwd)/$(basename "$CONFIG_PATH")"
SPEC_PATH="$(cd "$(dirname "$SPEC_PATH")" && pwd)/$(basename "$SPEC_PATH")"

if [[ ! -f "$CONFIG_PATH" ]]; then
  echo "ERROR: config file not found: $CONFIG_PATH" >&2
  exit 2
fi
if [[ ! -f "$SPEC_PATH" ]]; then
  echo "ERROR: spec file not found: $SPEC_PATH" >&2
  exit 2
fi

# The config file validates EVERY component's official_spec eagerly on load,
# so mounting only the selected component's spec fails validation for the other
# three components declared in the same config.yaml. We therefore mount the
# whole directory containing <SPEC_PATH> at /app/spec/ so all four fixture
# specs are visible to the container. <SPEC_PATH> itself is asserted to exist
# for early-fail behaviour; the container reads it via /app/spec/<basename>.
SPEC_DIR="$(dirname "$SPEC_PATH")"
# Arrays so paths containing spaces don't word-split when expanded into `docker run`.
MOUNT_ARGS=(
  -v "${CONFIG_PATH}:/app/config/config.yaml:ro"
  -v "${SPEC_DIR}:/app/spec:ro"
)

ENV_ARGS=(
  -e "AAS_COMPONENT=${COMPONENT}"
  -e "AAS_BASE_URL=http://localhost:8081"
)

# Private temp dir for state (container cidfiles, handshake stderr).
# `mktemp -d` avoids the TOCTOU window of `mktemp -u` (which returns a name
# without creating the file). Docker's `--cidfile` requires that the target
# path does NOT exist yet, hence we put the cidfiles *inside* the dir.
STATE_DIR="$(mktemp -d)"
UPTIME_CIDFILE="${STATE_DIR}/container.cid"
HEALTH_CIDFILE="${STATE_DIR}/health.cid"
HANDSHAKE_LOG="${STATE_DIR}/handshake.stderr"

# Cleanup takes an explicit exit code because `trap '... ; cleanup' EXIT` would
# otherwise clobber $? with the exit code of the last command in the trap.
cleanup() {
  local rc="${1:-$?}"
  local cidfile cid
  for cidfile in "$UPTIME_CIDFILE" "$HEALTH_CIDFILE"; do
    if [[ -f "$cidfile" ]]; then
      cid="$(cat "$cidfile" 2>/dev/null || true)"
      if [[ -n "$cid" ]]; then
        docker stop --time 2 "$cid" >/dev/null 2>&1 || true
        docker rm -f "$cid"        >/dev/null 2>&1 || true
      fi
    fi
  done
  rm -rf "$STATE_DIR"
  exit "$rc"
}
trap 'rc=$?; cleanup "$rc"' EXIT INT TERM

echo "=== docker-startup-check: component=${COMPONENT} image=${IMAGE_TAG} uptime=${UPTIME_SECONDS}s ==="

# ---------------------------------------------------- phase 1: handshake --

echo "--- Phase 1/3: MCP initialize + tools/list ---"

EXPECTED_NAME="AAS MCP Server (${COMPONENT})"
# Three JSON-RPC messages, newline-delimited, per the MCP handshake protocol:
#   1. initialize request (id=1) — server replies with serverInfo
#   2. notifications/initialized — REQUIRED; without it FastMCP drops
#      any subsequent request as "received request before initialization was complete"
#   3. tools/list request (id=2) — server replies with the tool list
# tools/list also gates on curation+spec having produced ≥1 tool, so a
# mis-parsed allowlist (which would still pass a name-only check) fails here.
INIT_REQUEST='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"docker-startup-check","version":"1.0"}}}'
INITIALIZED_NOTIF='{"jsonrpc":"2.0","method":"notifications/initialized"}'
TOOLS_REQUEST='{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}'

set +e
# Keep the server's stdin open until the `tools/list` reply (id=2) has arrived,
# then close it so the server exits. Closing stdin earlier (e.g. after a fixed
# sleep) races the server's startup: with a larger spec the server may see EOF
# and shut down before it has answered. A watchdog kills the container after
# HANDSHAKE_TIMEOUT seconds so a hung server fails the check instead of CI.
# Named pipes with fixed fds keep this working on bash 3.2 (macOS).
HANDSHAKE_IN="${STATE_DIR}/handshake.stdin"
HANDSHAKE_OUT="${STATE_DIR}/handshake.stdout"
HANDSHAKE_CIDFILE="${STATE_DIR}/handshake.cid"
HANDSHAKE_TIMED_OUT="${STATE_DIR}/handshake.timed-out"
mkfifo "$HANDSHAKE_IN" "$HANDSHAKE_OUT"

docker run --rm -i \
  --cidfile "$HANDSHAKE_CIDFILE" \
  "${MOUNT_ARGS[@]}" "${ENV_ARGS[@]}" \
  "$IMAGE_TAG" \
  < "$HANDSHAKE_IN" > "$HANDSHAKE_OUT" 2> "$HANDSHAKE_LOG" &
HANDSHAKE_PID=$!
exec 3> "$HANDSHAKE_IN" 4< "$HANDSHAKE_OUT"
# If the container dies early, writing to its stdin must fail, not kill the script.
trap '' PIPE

(
  # Don't inherit the pipe ends: an open copy of fd 3 would keep the server's
  # stdin from ever reaching EOF.
  exec 3>&- 4<&-
  trap 'kill "$sleep_pid" 2>/dev/null; exit 0' TERM
  sleep "$HANDSHAKE_TIMEOUT" & sleep_pid=$!
  wait "$sleep_pid"
  : > "$HANDSHAKE_TIMED_OUT"
  # Kill the container itself: signalling the `docker run` client only
  # forwards SIGTERM, which a starting server may survive.
  if [[ -s "$HANDSHAKE_CIDFILE" ]]; then
    docker kill "$(cat "$HANDSHAKE_CIDFILE")" >/dev/null 2>&1
  fi
  kill -KILL "$HANDSHAKE_PID" 2>/dev/null
) &
WATCHDOG_PID=$!

printf '%s\n%s\n%s\n' "$INIT_REQUEST" "$INITIALIZED_NOTIF" "$TOOLS_REQUEST" >&3

HANDSHAKE_STDOUT=""
while IFS= read -r line <&4; do
  HANDSHAKE_STDOUT+="${line}"$'\n'
  if [[ "$(jq -r 'select(.id==2) | "reply"' <<<"$line" 2>/dev/null)" == "reply" ]]; then
    break
  fi
done

exec 3>&-                # EOF on stdin: the server shuts down
cat <&4 >/dev/null       # drain remaining output so the server never blocks on a full pipe
exec 4<&-
wait "$HANDSHAKE_PID"
HANDSHAKE_RC=$?
kill "$WATCHDOG_PID" 2>/dev/null
wait "$WATCHDOG_PID" 2>/dev/null
set -e

if [[ -f "$HANDSHAKE_TIMED_OUT" ]]; then
  echo "ERROR: no tools/list reply within ${HANDSHAKE_TIMEOUT}s (HANDSHAKE_TIMEOUT), container stopped" >&2
  echo "--- container stderr ---" >&2
  cat "$HANDSHAKE_LOG" >&2 || true
  exit 1
fi

# stdio MCP is line-delimited JSON; match responses by id.
INIT_LINE="$(echo "$HANDSHAKE_STDOUT"   | jq -c 'select(.id==1)' 2>/dev/null | head -n1)"
TOOLS_LINE="$(echo "$HANDSHAKE_STDOUT"  | jq -c 'select(.id==2)' 2>/dev/null | head -n1)"

if [[ "$HANDSHAKE_RC" -ne 0 ]] || [[ -z "$INIT_LINE" ]] || [[ -z "$TOOLS_LINE" ]]; then
  echo "ERROR: handshake container exited with rc=$HANDSHAKE_RC or missing id=1/id=2 response" >&2
  echo "--- container stderr ---" >&2
  cat "$HANDSHAKE_LOG" >&2 || true
  echo "--- container stdout ---" >&2
  echo "$HANDSHAKE_STDOUT" >&2
  exit 1
fi

if ! echo "$INIT_LINE" | jq -e --arg name "$EXPECTED_NAME" '.result.serverInfo.name == $name' >/dev/null; then
  echo "ERROR: initialize response did not match expected serverInfo.name=\"$EXPECTED_NAME\"" >&2
  echo "--- response line ---" >&2
  echo "$INIT_LINE" >&2
  echo "--- container stderr ---" >&2
  cat "$HANDSHAKE_LOG" >&2 || true
  exit 1
fi

if ! echo "$TOOLS_LINE" | jq -e '.result.tools | length > 0' >/dev/null; then
  TOOL_COUNT="$(echo "$TOOLS_LINE" | jq -r '.result.tools | length' 2>/dev/null || echo "?")"
  echo "ERROR: tools/list returned $TOOL_COUNT tools (expected ≥1); spec + curation loaded nothing" >&2
  echo "--- response line ---" >&2
  echo "$TOOLS_LINE" >&2
  echo "--- container stderr ---" >&2
  cat "$HANDSHAKE_LOG" >&2 || true
  exit 1
fi

TOOL_COUNT="$(echo "$TOOLS_LINE" | jq -r '.result.tools | length')"
echo "OK: serverInfo.name == \"$EXPECTED_NAME\", tools/list returned $TOOL_COUNT tools"

# ------------------------------------------------------ phase 2: uptime --

echo "--- Phase 2/3: uptime check (${UPTIME_SECONDS}s) ---"

# `-i` keeps stdin attached; the server blocks on stdin.readline() and will not
# exit on its own. `-d` detaches so we can inspect it after N seconds.
docker run -d -i \
  --cidfile "$UPTIME_CIDFILE" \
  "${MOUNT_ARGS[@]}" "${ENV_ARGS[@]}" \
  "$IMAGE_TAG" \
  >/dev/null

CID="$(cat "$UPTIME_CIDFILE")"
echo "detached container: $CID"

sleep "$UPTIME_SECONDS"

STATE_RUNNING="$(docker inspect --format '{{.State.Running}}' "$CID" 2>/dev/null || echo "unknown")"
STATE_EXITCODE="$(docker inspect --format '{{.State.ExitCode}}' "$CID" 2>/dev/null || echo "unknown")"

if [[ "$STATE_RUNNING" != "true" ]] || [[ "$STATE_EXITCODE" != "0" ]]; then
  echo "ERROR: uptime check failed after ${UPTIME_SECONDS}s" >&2
  echo "  State.Running  = $STATE_RUNNING (expected: true)" >&2
  echo "  State.ExitCode = $STATE_EXITCODE (expected: 0)" >&2
  echo "--- container logs ---" >&2
  docker logs "$CID" >&2 2>&1 || true
  exit 1
fi

echo "OK: container is still running with exit code 0 after ${UPTIME_SECONDS}s"

# ------------------------------------------------- phase 3: HTTP health --

echo "--- Phase 3/3: streamable-http, /health and /ready (max ${HEALTH_TIMEOUT}s) ---"

# The healthcheck a Docker Compose user configures (README, "Health Checks"),
# run by Docker itself. Waiting for "healthy" is what `docker compose up
# --wait` relies on. During the start period failed checks keep the status
# at "starting" instead of "unhealthy".
docker run -d \
  --cidfile "$HEALTH_CIDFILE" \
  "${MOUNT_ARGS[@]}" "${ENV_ARGS[@]}" \
  -e MCP_TRANSPORT=streamable-http \
  -e MCP_HOST=0.0.0.0 \
  -e MCP_PORT=8000 \
  --health-cmd "aas-mcp-server healthcheck" \
  --health-interval 2s \
  --health-timeout 5s \
  --health-start-period "${HEALTH_TIMEOUT}s" \
  "$IMAGE_TAG" \
  >/dev/null

HEALTH_CID="$(cat "$HEALTH_CIDFILE")"
echo "detached container: $HEALTH_CID"

health_failure() {
  echo "ERROR: $1" >&2
  echo "--- health check log ---" >&2
  docker inspect --format '{{if .State.Health}}{{range .State.Health.Log}}rc={{.ExitCode}} {{.Output}}{{end}}{{end}}' \
    "$HEALTH_CID" >&2 2>&1 || true
  echo "--- container logs ---" >&2
  docker logs "$HEALTH_CID" >&2 2>&1 || true
  exit 1
}

HEALTH_DEADLINE=$((SECONDS + HEALTH_TIMEOUT))
while :; do
  HEALTH_STATUS="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$HEALTH_CID" 2>/dev/null || echo "unknown")"
  [[ "$HEALTH_STATUS" == "healthy" ]] && break
  if [[ "$(docker inspect --format '{{.State.Running}}' "$HEALTH_CID" 2>/dev/null || echo "unknown")" != "true" ]]; then
    health_failure "HTTP container exited before it turned healthy (status: ${HEALTH_STATUS:-none})"
  fi
  if (( SECONDS >= HEALTH_DEADLINE )); then
    health_failure "HTTP container not healthy within ${HEALTH_TIMEOUT}s (HEALTH_TIMEOUT), status: ${HEALTH_STATUS:-none}"
  fi
  sleep 1
done
echo "OK: container turned healthy via 'aas-mcp-server healthcheck' (/health answered 200)"

# CI runs no AAS backend: AAS_BASE_URL points at localhost:8081 inside the
# container, where nothing listens. /ready must therefore answer 503. This
# shows the readiness check really asks the backend instead of always
# answering ok, while /health above stayed independent of it.
set +e
READY_OUTPUT="$(docker exec "$HEALTH_CID" aas-mcp-server healthcheck --ready 2>&1)"
READY_RC=$?
set -e
if [[ "$READY_RC" -ne 1 ]] || [[ "$READY_OUTPUT" != *"HTTP 503"* ]]; then
  health_failure "expected 'healthcheck --ready' to exit 1 with HTTP 503 (no backend), got rc=$READY_RC: $READY_OUTPUT"
fi
echo "OK: /ready answered 503 without a backend ('healthcheck --ready' exited 1)"

# Probes must not show up in the access log (the container runs at INFO).
# By now Docker has probed several times and phase 3 called /ready once.
if docker logs "$HEALTH_CID" 2>&1 | grep -E '"(GET|HEAD) /(health|ready)[ ?]' >&2; then
  health_failure "health probes appear in the access log (see lines above)"
fi
echo "OK: no health probe in the access log"

# `trap cleanup EXIT` handles docker stop/rm on the way out.
echo "=== docker-startup-check: PASS (component=${COMPONENT}) ==="
