#!/usr/bin/env bash
# The container's entrypoint: what `pnpm dev` (scripts/dev.mjs) does, for one production image.
#
#   1. One random AGENT_TOKEN for both processes, unless the environment already sets one.
#   2. `wera prepare`, once: migrate, seed, settle runs a dead process left running (4 Dec, M5).
#   3. The schedule in its own process (`wera scheduler`), so only one process runs the jobs. With
#      WERA_CRAWLER=1, the shared postings crawler too (`wera crawler --force`, 8 Dec, M32), and with
#      WERA_MATCHER=1 the matcher workers (`wera worker`, 9 Dec, M34).
#   4. The agent (`wera serve`) on loopback only, 127.0.0.1:8787, with AGENT_WORKERS worker processes
#      (default 2), so a page load doesn't queue behind a search. Both 3 and 4 run with
#      WERA_PREPARED=1 and WERA_SCHEDULER=external: no worker redoes step 2 or starts a scheduler.
#   5. Wait for the agent's GET /healthz, then the web app (`node server.js`) on 0.0.0.0:3000,
#      the only port the container publishes.
#   6. ngrok in front of the web app, only when NGROK_AUTHTOKEN and NGROK_DOMAIN are both set.
#
# Each process gets only the environment it needs: provider keys stay with the agent (SEC-04), the
# web app gets the agent's address and token plus the browser-safe settings, ngrok gets its token.
# If any process exits, the others are stopped and the container exits non-zero, so the
# orchestrator restarts it rather than leaving half of WERA running.

set -euo pipefail

APP_DIR="${WERA_ROOT:-/app}"
AGENT_PORT="${AGENT_PORT:-8787}"
WEB_PORT="${PORT:-3000}"
AGENT_BIN="${APP_DIR}/services/agent/.venv/bin"
AGENT_START_TIMEOUT="${AGENT_START_TIMEOUT:-60}"   # seconds; workers load the app before /healthz answers
STOP_TIMEOUT="${STOP_TIMEOUT:-25}"                 # seconds each process gets to stop on SIGTERM

log() { printf '[wera] %s\n' "$*" >&2; }

if [[ -z "${AGENT_TOKEN:-}" ]]; then
  AGENT_TOKEN="$("${AGENT_BIN}/python" -c 'import secrets; print(secrets.token_hex(32))')"
fi
export AGENT_TOKEN
export AGENT_HOST=127.0.0.1
export AGENT_PORT
export AGENT_URL="http://127.0.0.1:${AGENT_PORT}"
export WERA_ROOT="${APP_DIR}"
# 4 Dec (M5): see steps 2–4 above.
export AGENT_WORKERS="${AGENT_WORKERS:-2}"
export WERA_PREPARED=1
export WERA_SCHEDULER=external

pids=()
names=()

stop_all() {
  local pid alive
  for pid in "${pids[@]}"; do kill -TERM "$pid" 2>/dev/null || true; done
  for ((i = 0; i < STOP_TIMEOUT; i++)); do
    alive=0
    for pid in "${pids[@]}"; do
      if kill -0 "$pid" 2>/dev/null; then alive=1; fi
    done
    ((alive)) || return 0
    sleep 1
  done
  log "Still running after ${STOP_TIMEOUT}s; killing."
  for pid in "${pids[@]}"; do kill -KILL "$pid" 2>/dev/null || true; done
}

on_signal() {
  trap - TERM INT
  log "Stopping WERA."
  stop_all
  wait 2>/dev/null || true
  exit 0
}
trap on_signal TERM INT

# --- Prepare (4 Dec, M5): the one-time start-up steps, before anything serves. ---------------------
log "Preparing the database."
if ! (cd "${APP_DIR}" && env -u NGROK_AUTHTOKEN "${AGENT_BIN}/wera" prepare); then
  log "\`wera prepare\` failed; WERA didn't start."
  exit 1
fi

# --- Scheduler (4 Dec, M5): the schedule's own process, same environment as the agent. -------------
log "Starting the scheduler."
(cd "${APP_DIR}" && exec env -u NGROK_AUTHTOKEN "${AGENT_BIN}/wera" scheduler) &
pids+=("$!")
names+=("sched")

# --- Crawler (8 Dec, M32): the shared postings corpus, only when WERA_CRAWLER=1. ------------------
# The variable is this deployment's switch, so it passes --force: `crawler.enabled` in config/wera.yaml
# is the switch for `pnpm dev` and hand runs, and a crawler refusing to start here would stop the
# whole container (any process exiting stops the rest).
if [[ "${WERA_CRAWLER:-0}" == "1" ]]; then
  log "Starting the crawler."
  (cd "${APP_DIR}" && exec env -u NGROK_AUTHTOKEN "${AGENT_BIN}/wera" crawler --force) &
  pids+=("$!")
  names+=("crawler")
fi

# --- Matcher workers (9 Dec, M34): accounts in `matcher.mode: corpus`, only when WERA_MATCHER=1. ----------
if [[ "${WERA_MATCHER:-0}" == "1" ]]; then
  log "Starting the matcher workers."
  (cd "${APP_DIR}" && exec env -u NGROK_AUTHTOKEN "${AGENT_BIN}/wera" worker) &
  pids+=("$!")
  names+=("worker")
fi

# --- Agent: loopback only. NGROK_AUTHTOKEN is not its business. -----------------------------------
log "Starting the agent on 127.0.0.1:${AGENT_PORT} with ${AGENT_WORKERS} worker(s)."
(cd "${APP_DIR}" && exec env -u NGROK_AUTHTOKEN "${AGENT_BIN}/wera" serve) &
agent_pid=$!
pids+=("${agent_pid}")
names+=("agent")

waited=0
until "${AGENT_BIN}/python" -c "import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=2)" \
  "${AGENT_URL}/healthz" >/dev/null 2>&1; do
  if ! kill -0 "${agent_pid}" 2>/dev/null; then
    status=0
    wait "${agent_pid}" || status=$?
    log "The agent exited during start-up (status ${status})."
    stop_all
    exit $((status == 0 ? 1 : status))
  fi
  if ((waited >= AGENT_START_TIMEOUT)); then
    log "The agent didn't answer /healthz within ${AGENT_START_TIMEOUT}s."
    stop_all
    exit 1
  fi
  sleep 1
  waited=$((waited + 1))
done
log "The agent is up after ${waited}s."

# --- Web app: the agent's address and token, and the browser-safe settings. No provider keys. -----
web_env=(
  "PATH=${PATH}"
  "HOME=${HOME:-/home/wera}"
  "NODE_ENV=production"
  "NEXT_TELEMETRY_DISABLED=1"
  "HOSTNAME=0.0.0.0"
  "PORT=${WEB_PORT}"
  "AGENT_URL=${AGENT_URL}"
  "AGENT_TOKEN=${AGENT_TOKEN}"
  "WERA_ROOT=${WERA_ROOT}"
)
for name in WERA_HOSTED WERA_PUBLIC_URL LOGFIRE_TOKEN LOGFIRE_BASE_URL LOGFIRE_ENABLED NODE_OPTIONS TZ; do
  if [[ -n "${!name+x}" ]]; then web_env+=("${name}=${!name}"); fi
done
for name in $(compgen -e); do
  if [[ "$name" == NEXT_PUBLIC_* ]]; then web_env+=("${name}=${!name}"); fi
done

log "Starting the web app on 0.0.0.0:${WEB_PORT}."
(cd "${APP_DIR}/apps/web" && exec env -i "${web_env[@]}" node server.js) &
pids+=("$!")
names+=("web")

# --- ngrok (optional): only its own token. ----------------------------------------------------------
if [[ -n "${NGROK_AUTHTOKEN:-}" && -n "${NGROK_DOMAIN:-}" ]]; then
  log "Starting ngrok for https://${NGROK_DOMAIN#https://}."
  env -i "PATH=${PATH}" "HOME=${HOME:-/home/wera}" "NGROK_AUTHTOKEN=${NGROK_AUTHTOKEN}" \
    ngrok http "${WEB_PORT}" --url="${NGROK_DOMAIN}" --log=stdout --log-format=logfmt &
  pids+=("$!")
  names+=("ngrok")
elif [[ -n "${NGROK_AUTHTOKEN:-}" || -n "${NGROK_DOMAIN:-}" ]]; then
  log "ngrok is off: it needs both NGROK_AUTHTOKEN and NGROK_DOMAIN."
fi

# --- Any process exiting stops the rest. -------------------------------------------------------------
status=0
if ((BASH_VERSINFO[0] > 5 || (BASH_VERSINFO[0] == 5 && BASH_VERSINFO[1] >= 1))); then
  wait -n "${pids[@]}" || status=$?
else
  # bash < 5.1 (macOS's 3.2, for a local dry run) has no `wait -n PID…`: poll instead.
  while :; do
    for pid in "${pids[@]}"; do
      if ! kill -0 "$pid" 2>/dev/null; then
        wait "$pid" || status=$?
        break 2
      fi
    done
    sleep 1
  done
fi
trap - TERM INT
for i in "${!pids[@]}"; do
  if ! kill -0 "${pids[$i]}" 2>/dev/null; then log "${names[$i]} exited (status ${status}); stopping WERA."; fi
done
stop_all
wait 2>/dev/null || true
exit $((status == 0 ? 1 : status))
