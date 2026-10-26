# Sourced by the install scripts: env_get KEY [DEFAULT] prints KEY's value from
# the repo's .env (quotes stripped), or DEFAULT when it is missing or empty.
# Reads the file as data - .env is never sourced/executed.

ENV_FILE="$(cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd)/.env"

env_get() {
  local value=""
  if [[ -f ${ENV_FILE} ]]; then
    value="$(grep -E "^[[:space:]]*$1[[:space:]]*=" "${ENV_FILE}" | tail -n 1 | cut -d= -f2- \
      | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e "s/^['\"]//" -e "s/['\"]\$//")"
  fi
  printf '%s' "${value:-${2:-}}"
}

# Account that runs the cron jobs and the web UI. Must already exist.
satellite_user() {
  local user
  user="$(env_get SATELLITE_USER pi)"
  id -u "${user}" >/dev/null 2>&1 || { echo "user '${user}' does not exist (SATELLITE_USER in .env)" >&2; exit 1; }
  printf '%s' "${user}"
}
