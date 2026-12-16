#!/usr/bin/env bash
# 15 Dec (M48): deploy one WERA image tag to the AWS host, and roll back when it doesn't come up.
#
#   scripts/deploy.sh <env-file> <tag>        e.g. scripts/deploy.sh /etc/wera/wera.env v0.9.0
#   scripts/deploy.sh <env-file> previous     the tag that ran before the last deploy
#
# Steps, each safe to repeat:
#   1. Pull ${WERA_IMAGE}:<tag> (or, with WERA_BUILD=1, build it here from this checkout).
#   2. Already running that exact image, and ready? Then nothing to do.
#   3. Migrate with the NEW image (`wera migrate`), while the old container still serves. The
#      container's own start-up then runs `wera prepare` (migrate again — a no-op — seed, settle runs a
#      dead process left running), as scripts/container-start.sh always has. `prepare` isn't run here:
#      it would settle the runs the still-running old container owns.
#   4. Stop the old container and keep it (renamed ${NAME}-previous), start the new one.
#   5. Poll the agent's /readyz (or /healthz where the image has no /readyz yet) and the web app's
#      /login inside the container, for up to DEPLOY_TIMEOUT seconds.
#   6. Ready: remove the old container, remember both tags. Not ready: print the new container's last
#      log lines, remove it, start the old one again, exit 1.
#
# A release that migrated can't simply go back: the old image's `wera prepare` stops at a revision it
# has never heard of. The script records the revision before migrating; on a rollback it downgrades to
# it first when DEPLOY_AUTO_DOWNGRADE=1, and otherwise prints the command and leaves that call to you
# (a downgrade drops what the new revision added). docs/wiki/Deploying.md, "Migrations".
#
# Secrets: none in this script, and it never reads or prints the env file. Docker reads it
# (`--env-file`), so the file stays where the host keeps it (chmod 600, owned by the deploy user).
#
# Settings, from the caller's environment (not the env file):
#   WERA_IMAGE       image repository (default ghcr.io/nkda1/wera)
#   WERA_NAME        container name (default wera)
#   WERA_PUBLISH     docker -p value (default 127.0.0.1:3000:3000; ngrok runs inside the container,
#                    so nothing needs the port on a public interface). Empty: no port published.
#   WERA_DATA_VOLUME volume for /app/data, where the local backups live (default wera-data)
#   WERA_STATE_DIR   where the deployed tags are remembered (default ~/.wera-deploy)
#   DEPLOY_TIMEOUT   seconds to wait for ready (default 240; the image's own start-up allows 90+)
#   WERA_BUILD=1     build the image from this checkout instead of pulling it
#   WERA_EXTRA_RUN_ARGS  extra `docker run` arguments, space-separated (e.g. "--memory 3g")
#   DEPLOY_AUTO_DOWNGRADE=1  on a rollback after a migration, downgrade to the old revision first
#   WERA_FORCE=1     recreate the container even when it already runs this image (after editing the
#                    env file: `docker restart` keeps the old environment)

set -euo pipefail

usage() {
  echo "usage: $0 <env-file> <tag|previous>" >&2
  exit 2
}

[[ $# -eq 2 ]] || usage
ENV_FILE="$1"
TAG="$2"

IMAGE_REPO="${WERA_IMAGE:-ghcr.io/nkda1/wera}"
NAME="${WERA_NAME:-wera}"
OLD_NAME="${NAME}-previous"
PUBLISH="${WERA_PUBLISH-127.0.0.1:3000:3000}"
DATA_VOLUME="${WERA_DATA_VOLUME:-wera-data}"
STATE_DIR="${WERA_STATE_DIR:-${HOME}/.wera-deploy}"
TIMEOUT="${DEPLOY_TIMEOUT:-240}"
AGENT="http://127.0.0.1:8787"
WEB="http://127.0.0.1:3000"
WERA_BIN="/app/services/agent/.venv/bin/wera"
ALEMBIC_BIN="/app/services/agent/.venv/bin/alembic"

log() { printf '[deploy] %s\n' "$*" >&2; }
die() {
  log "$*"
  exit 1
}

[[ -f "${ENV_FILE}" ]] || die "No env file at ${ENV_FILE}."
[[ -r "${ENV_FILE}" ]] || die "Can't read ${ENV_FILE}."
command -v docker >/dev/null 2>&1 || die "docker isn't installed."
mkdir -p "${STATE_DIR}"

if [[ "${TAG}" == "previous" ]]; then
  [[ -s "${STATE_DIR}/previous" ]] || die "No previous tag recorded in ${STATE_DIR}/previous."
  TAG="$(cat "${STATE_DIR}/previous")"
  log "Rolling back to ${TAG}."
fi
[[ "${TAG}" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$ ]] || die "${TAG} isn't a valid image tag."
IMAGE="${IMAGE_REPO}:${TAG}"

exists() { docker container inspect "$1" >/dev/null 2>&1; }

# A run cut off between the stop and the start leaves only the old container: put it back first.
if ! exists "${NAME}" && exists "${OLD_NAME}"; then
  log "Found ${OLD_NAME} from an interrupted deploy; restoring it as ${NAME}."
  docker rename "${OLD_NAME}" "${NAME}"
  docker start "${NAME}" >/dev/null || true
elif exists "${OLD_NAME}"; then
  docker rm -f "${OLD_NAME}" >/dev/null
fi

# --- 1. The image --------------------------------------------------------------------------------------
if [[ "${WERA_BUILD:-0}" == "1" ]]; then
  log "Building ${IMAGE} from $(pwd)."
  build_args=()
  for arg in NEXT_PUBLIC_SUPABASE_URL NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY NEXT_PUBLIC_TURNSTILE_SITE_KEY NEXT_PUBLIC_POSTHOG_KEY NEXT_PUBLIC_POSTHOG_HOST; do
    if [[ -n "${!arg:-}" ]]; then build_args+=(--build-arg "${arg}=${!arg}"); fi
  done
  docker build ${build_args[@]+"${build_args[@]}"} -t "${IMAGE}" .
else
  log "Pulling ${IMAGE}."
  docker pull "${IMAGE}" >/dev/null
fi
new_id="$(docker image inspect --format '{{.Id}}' "${IMAGE}")"

ready() {
  # Inside the container: the agent listens on loopback only. /readyz first (15 Dec, M45), /healthz on
  # an image that predates it (a 404 there means "no such route", not "not ready").
  local container="$1" code
  code="$(docker exec "${container}" curl -s -o /dev/null -w '%{http_code}' "${AGENT}/readyz" 2>/dev/null || true)"
  if [[ "${code}" == "404" ]]; then
    code="$(docker exec "${container}" curl -s -o /dev/null -w '%{http_code}' "${AGENT}/healthz" 2>/dev/null || true)"
  fi
  [[ "${code}" == "200" ]] || return 1
  docker exec "${container}" curl -fsS -o /dev/null "${WEB}/login" >/dev/null 2>&1
}

# --- 2. Already there? -------------------------------------------------------------------------------
current_image=""
current_id=""
if exists "${NAME}"; then
  current_image="$(docker container inspect --format '{{.Config.Image}}' "${NAME}")"
  current_id="$(docker container inspect --format '{{.Image}}' "${NAME}")"
  if [[ "${WERA_FORCE:-0}" != "1" ]] && [[ "${current_id}" == "${new_id}" ]] && [[ "$(docker container inspect --format '{{.State.Running}}' "${NAME}")" == "true" ]] && ready "${NAME}"; then
    log "${NAME} already runs ${IMAGE} and is ready. Nothing to do."
    exit 0
  fi
fi

# --- 3. Migrate with the new image ----------------------------------------------------------------------
revision() {
  # The database's Alembic revision, read with the new image (it knows every revision). Best effort.
  docker run --rm --env-file "${ENV_FILE}" -w /app/services/agent --entrypoint "${ALEMBIC_BIN}" "${IMAGE}" current 2>/dev/null |
    awk 'NF { rev = $1 } END { print rev }' || true
}
old_rev="$(revision)"
log "Migrating the database with ${IMAGE} (now at revision ${old_rev:-unknown})."
docker run --rm --env-file "${ENV_FILE}" --entrypoint "${WERA_BIN}" "${IMAGE}" migrate ||
  die "Migration failed; nothing was restarted. ${NAME} still runs ${current_image:-nothing}."
new_rev="$(revision)"
migrated=0
if [[ -n "${old_rev}" && -n "${new_rev}" && "${old_rev}" != "${new_rev}" ]]; then
  migrated=1
  log "Migrated ${old_rev} -> ${new_rev}."
fi

# --- 4. Swap -------------------------------------------------------------------------------------------
if exists "${NAME}"; then
  log "Stopping ${NAME} (${current_image}); kept as ${OLD_NAME} until the new one is ready."
  docker stop --time 30 "${NAME}" >/dev/null
  docker rename "${NAME}" "${OLD_NAME}"
  # The kept container must not come back on its own (a host reboot) next to the new one.
  docker update --restart=no "${OLD_NAME}" >/dev/null
fi

run_args=(--detach --name "${NAME}" --restart unless-stopped --env-file "${ENV_FILE}" -v "${DATA_VOLUME}:/app/data")
if [[ -n "${PUBLISH}" ]]; then run_args+=(-p "${PUBLISH}"); fi
if [[ -n "${WERA_EXTRA_RUN_ARGS:-}" ]]; then
  read -r -a extra <<<"${WERA_EXTRA_RUN_ARGS}"
  run_args+=("${extra[@]}")
fi

rollback() {
  log "${IMAGE} didn't become ready. Its last log lines:"
  docker logs --tail 60 "${NAME}" >&2 2>&1 || true
  docker rm -f "${NAME}" >/dev/null 2>&1 || true
  if ((migrated)); then
    local downgrade=(docker run --rm --env-file "${ENV_FILE}" -w /app/services/agent --entrypoint "${ALEMBIC_BIN}" "${IMAGE}" downgrade "${old_rev}")
    if [[ "${DEPLOY_AUTO_DOWNGRADE:-0}" == "1" ]]; then
      log "Downgrading the database ${new_rev} -> ${old_rev}."
      "${downgrade[@]}" || log "The downgrade failed: the old image may not start. See docs/wiki/Runbooks.md."
    else
      log "This release migrated ${old_rev} -> ${new_rev}; the old image stops at a revision it doesn't know."
      log "Either fix forward, or downgrade (drops what ${new_rev} added) and start the old container again:"
      log "  ${downgrade[*]} && docker start ${NAME}"
    fi
  fi
  if exists "${OLD_NAME}"; then
    log "Rolling back to ${current_image}."
    docker rename "${OLD_NAME}" "${NAME}"
    docker update --restart=unless-stopped "${NAME}" >/dev/null
    docker start "${NAME}" >/dev/null
    log "${NAME} runs ${current_image} again. Check it: docker logs -f ${NAME}"
  else
    log "There was no previous container to go back to."
  fi
  exit 1
}

log "Starting ${IMAGE}."
docker run "${run_args[@]}" "${IMAGE}" >/dev/null || rollback

# --- 5. Ready? ------------------------------------------------------------------------------------------
waited=0
until ready "${NAME}"; do
  if [[ "$(docker container inspect --format '{{.State.Running}}' "${NAME}" 2>/dev/null || echo false)" != "true" ]]; then
    log "${NAME} exited during start-up."
    rollback
  fi
  if ((waited >= TIMEOUT)); then
    log "Not ready after ${TIMEOUT}s."
    rollback
  fi
  sleep 5
  waited=$((waited + 5))
done
log "Ready after ${waited}s."

# --- 6. Done ----------------------------------------------------------------------------------------------
if exists "${OLD_NAME}"; then docker rm -f "${OLD_NAME}" >/dev/null; fi
if [[ -n "${current_image}" && "${current_image}" != "${IMAGE}" ]]; then
  printf '%s\n' "${current_image##*:}" >"${STATE_DIR}/previous"
fi
printf '%s\n' "${TAG}" >"${STATE_DIR}/current"
log "Deployed ${IMAGE}. Roll back with: $0 ${ENV_FILE} previous"
