#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEFAULT_ENV_FILE="${PROJECT_ROOT}/data/runtime/email_order_flow.env"
ENV_FILE="${EMAILSKILL_ENV_FILE:-${DEFAULT_ENV_FILE}}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
PID_FILE="${SKILL_FLOW_PID_FILE:-${PROJECT_ROOT}/data/runtime/email_order_flow.pid}"
LOG_FILE="${SKILL_FLOW_LOG_FILE:-${PROJECT_ROOT}/data/runtime/email_order_flow.log}"

FOLDER=""
TODO_FOLDER=""
ATTACHMENT_NAME_CONTAINS=""
ETA_DAYS=""
POLL_SECONDS=""
INIT_TEMPLATES=1
SHOW_COMMAND=0
DRY_RUN=0
COMMAND="run"
EXTRA_ARGS=()

usage() {
  cat <<'EOF'
Usage:
  scripts/run_email_order_flow.sh [run|start|stop|restart|status|logs] [options] [-- extra quote_reply_skill.py args]

Runs the full EmailSkill flow from the command line:
  unread email -> Excel attachment -> MES import -> quote export -> Excel cleanup/autofix -> email reply

Options:
  --env-file PATH                 Load environment variables from PATH
  --folder NAME                   IMAP source folder, default INBOX
  --todo-folder NAME              Folder for manual todo emails, default 待办邮件
  --attachment-name-contains TEXT Only process attachments whose filename contains TEXT
  --eta-days N                    Default ETA days used in reply text, default 4
  --poll-seconds N                Run repeatedly every N seconds; default 0 means run once
  --skip-init-templates           Do not initialize guest_message.xlsx / SalesList.xlsx
  --show-command                  Print the final command before running
  --dry-run                       Print the final command and exit without running
  --pid-file PATH                 PID file for background mode
  --log-file PATH                 Log file for background mode
  -h, --help                      Show this help

Required environment variables, either exported or loaded from --env-file:
  ALIYUN_EMAIL
  ALIYUN_EMAIL_PASSWORD
  DY_WEB_URL
  DY_WEB_USER
  DY_WEB_PASSWORD

Default env file:
  data/runtime/email_order_flow.env
EOF
}

die() {
  echo "错误: $*" >&2
  exit 2
}

if [[ $# -gt 0 ]]; then
  case "$1" in
    run|start|stop|restart|status|logs)
      COMMAND="$1"
      shift
      ;;
  esac
fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --env-file)
      [[ $# -ge 2 ]] || die "--env-file 需要路径"
      ENV_FILE="$2"
      shift 2
      ;;
    --folder)
      [[ $# -ge 2 ]] || die "--folder 需要文件夹名称"
      FOLDER="$2"
      shift 2
      ;;
    --todo-folder)
      [[ $# -ge 2 ]] || die "--todo-folder 需要文件夹名称"
      TODO_FOLDER="$2"
      shift 2
      ;;
    --attachment-name-contains)
      [[ $# -ge 2 ]] || die "--attachment-name-contains 需要关键词"
      ATTACHMENT_NAME_CONTAINS="$2"
      shift 2
      ;;
    --eta-days)
      [[ $# -ge 2 ]] || die "--eta-days 需要数字"
      ETA_DAYS="$2"
      shift 2
      ;;
    --poll-seconds)
      [[ $# -ge 2 ]] || die "--poll-seconds 需要数字"
      POLL_SECONDS="$2"
      shift 2
      ;;
    --skip-init-templates)
      INIT_TEMPLATES=0
      shift
      ;;
    --show-command)
      SHOW_COMMAND=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      SHOW_COMMAND=1
      shift
      ;;
    --pid-file)
      [[ $# -ge 2 ]] || die "--pid-file 需要路径"
      PID_FILE="$2"
      shift 2
      ;;
    --log-file)
      [[ $# -ge 2 ]] || die "--log-file 需要路径"
      LOG_FILE="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    --)
      shift
      EXTRA_ARGS+=("$@")
      break
      ;;
    *)
      EXTRA_ARGS+=("$1")
      shift
      ;;
  esac
done

is_running() {
  [[ -f "${PID_FILE}" ]] || return 1
  local pid
  pid="$(cat "${PID_FILE}" 2>/dev/null || true)"
  [[ "${pid}" =~ ^[0-9]+$ ]] || return 1
  kill -0 "${pid}" 2>/dev/null
}

print_status() {
  if is_running; then
    echo "running pid=$(cat "${PID_FILE}")"
    echo "pid_file=${PID_FILE}"
    echo "log_file=${LOG_FILE}"
    return 0
  fi
  echo "stopped"
  echo "pid_file=${PID_FILE}"
  echo "log_file=${LOG_FILE}"
  return 1
}

stop_background() {
  if ! is_running; then
    rm -f "${PID_FILE}"
    echo "stopped"
    return 0
  fi
  local pid
  pid="$(cat "${PID_FILE}")"
  kill "${pid}" 2>/dev/null || true
  for _ in {1..10}; do
    if ! kill -0 "${pid}" 2>/dev/null; then
      rm -f "${PID_FILE}"
      echo "stopped pid=${pid}"
      return 0
    fi
    sleep 1
  done
  kill -KILL "${pid}" 2>/dev/null || true
  rm -f "${PID_FILE}"
  echo "killed pid=${pid}"
}

case "${COMMAND}" in
  status)
    print_status
    exit $?
    ;;
  stop)
    stop_background
    exit 0
    ;;
  logs)
    if [[ -f "${LOG_FILE}" ]]; then
      tail -f "${LOG_FILE}"
    else
      echo "日志文件不存在: ${LOG_FILE}" >&2
      exit 1
    fi
    ;;
  restart)
    stop_background
    COMMAND="start"
    ;;
esac

if [[ -f "${ENV_FILE}" ]]; then
  set -a
  # shellcheck source=/dev/null
  source "${ENV_FILE}"
  set +a
elif [[ "${ENV_FILE}" != "${DEFAULT_ENV_FILE}" ]]; then
  die "env 文件不存在: ${ENV_FILE}"
fi

FOLDER="${FOLDER:-${ALIYUN_EMAIL_FOLDER:-INBOX}}"
TODO_FOLDER="${TODO_FOLDER:-${ALIYUN_TODO_FOLDER:-待办邮件}}"
ATTACHMENT_NAME_CONTAINS="${ATTACHMENT_NAME_CONTAINS:-${SKILL_ATTACHMENT_NAME_CONTAINS:-}}"
ETA_DAYS="${ETA_DAYS:-${SKILL_ETA_DAYS:-4}}"
POLL_SECONDS="${POLL_SECONDS:-${SKILL_POLL_INTERVAL_SECONDS:-0}}"
if [[ "${COMMAND}" == "start" && "${POLL_SECONDS}" == "0" ]]; then
  POLL_SECONDS="${SKILL_FLOW_BACKGROUND_POLL_SECONDS:-60}"
fi

export SKILL_DOWNLOAD_DIR="${SKILL_DOWNLOAD_DIR:-${PROJECT_ROOT}/data/input}"
export SKILL_EXPORT_DIR="${SKILL_EXPORT_DIR:-${PROJECT_ROOT}/data/output}"
export SKILL_EMAILS_STORE_PATH="${SKILL_EMAILS_STORE_PATH:-${PROJECT_ROOT}/data/runtime/emails.db}"
export SKILL_ORDERS_STORE_PATH="${SKILL_ORDERS_STORE_PATH:-${PROJECT_ROOT}/data/runtime/orders.db}"
export SKILL_GUEST_MESSAGE_PATH="${SKILL_GUEST_MESSAGE_PATH:-${PROJECT_ROOT}/data/runtime/guest_message.xlsx}"
export SKILL_SALES_LIST_PATH="${SKILL_SALES_LIST_PATH:-${PROJECT_ROOT}/data/runtime/SalesList.xlsx}"
export ALIYUN_EMAIL_FOLDER="${FOLDER}"
export ALIYUN_TODO_FOLDER="${TODO_FOLDER}"

mkdir -p \
  "${SKILL_DOWNLOAD_DIR}" \
  "${SKILL_EXPORT_DIR}" \
  "$(dirname "${SKILL_EMAILS_STORE_PATH}")" \
  "$(dirname "${SKILL_ORDERS_STORE_PATH}")" \
  "$(dirname "${SKILL_GUEST_MESSAGE_PATH}")" \
  "$(dirname "${SKILL_SALES_LIST_PATH}")"

[[ -n "${ALIYUN_EMAIL:-}" ]] || die "缺少 ALIYUN_EMAIL"
[[ -n "${ALIYUN_EMAIL_PASSWORD:-}" ]] || die "缺少 ALIYUN_EMAIL_PASSWORD"
[[ -n "${DY_WEB_URL:-}" ]] || die "缺少 DY_WEB_URL"
[[ -n "${DY_WEB_USER:-}" ]] || die "缺少 DY_WEB_USER"
[[ -n "${DY_WEB_PASSWORD:-}" ]] || die "缺少 DY_WEB_PASSWORD"

if [[ "${INIT_TEMPLATES}" -eq 1 ]]; then
  "${PYTHON_BIN}" "${PROJECT_ROOT}/scripts/init_runtime_templates.py" >/dev/null
fi

CMD=(
  "${PYTHON_BIN}" "${PROJECT_ROOT}/scripts/quote_reply_skill.py"
  --email "${ALIYUN_EMAIL}"
  --password "${ALIYUN_EMAIL_PASSWORD}"
  --folder "${FOLDER}"
  --todo-folder "${TODO_FOLDER}"
  --download-dir "${SKILL_DOWNLOAD_DIR}"
  --export-dir "${SKILL_EXPORT_DIR}"
  --guest-message-path "${SKILL_GUEST_MESSAGE_PATH}"
  --sales-list-path "${SKILL_SALES_LIST_PATH}"
  --emails-store-path "${SKILL_EMAILS_STORE_PATH}"
  --orders-store-path "${SKILL_ORDERS_STORE_PATH}"
  --web-url "${DY_WEB_URL}"
  --web-user "${DY_WEB_USER}"
  --web-password "${DY_WEB_PASSWORD}"
  --eta-days "${ETA_DAYS}"
  --poll_interval_seconds "${POLL_SECONDS}"
)

if [[ -n "${ATTACHMENT_NAME_CONTAINS}" ]]; then
  CMD+=(--attachment-name-contains "${ATTACHMENT_NAME_CONTAINS}")
fi

if [[ -n "${ALIYUN_IMAP_HOST:-}" ]]; then
  CMD+=(--imap-host "${ALIYUN_IMAP_HOST}")
fi
if [[ -n "${ALIYUN_IMAP_PORT:-}" ]]; then
  CMD+=(--imap-port "${ALIYUN_IMAP_PORT}")
fi
if [[ -n "${ALIYUN_SMTP_HOST:-}" ]]; then
  CMD+=(--smtp-host "${ALIYUN_SMTP_HOST}")
fi
if [[ -n "${ALIYUN_SMTP_PORT:-}" ]]; then
  CMD+=(--smtp-port "${ALIYUN_SMTP_PORT}")
fi
if [[ -n "${ALIYUN_WEBMAIL_URL:-}" ]]; then
  CMD+=(--mail-web-url "${ALIYUN_WEBMAIL_URL}")
fi
if [[ -n "${ALIYUN_WEBMAIL_ACCOUNT:-}" ]]; then
  CMD+=(--mail-login-account "${ALIYUN_WEBMAIL_ACCOUNT}")
fi
if [[ -n "${ALIYUN_WEBMAIL_PASSWORD:-}" ]]; then
  CMD+=(--mail-login-password "${ALIYUN_WEBMAIL_PASSWORD}")
fi
if [[ -n "${ALIYUN_WEBMAIL_AUTH_STATE:-}" ]]; then
  CMD+=(--mail-auth-state-path "${ALIYUN_WEBMAIL_AUTH_STATE}")
fi

CMD+=("${EXTRA_ARGS[@]}")

cd "${PROJECT_ROOT}"
if [[ "${SHOW_COMMAND}" -eq 1 ]]; then
  printf '运行命令:'
  printf ' %q' "${CMD[@]}"
  printf '\n'
fi
if [[ "${DRY_RUN}" -eq 1 ]]; then
  exit 0
fi

if [[ "${COMMAND}" == "start" ]]; then
  if is_running; then
    echo "already running pid=$(cat "${PID_FILE}")"
    exit 0
  fi
  mkdir -p "$(dirname "${PID_FILE}")" "$(dirname "${LOG_FILE}")"
  nohup "${CMD[@]}" >> "${LOG_FILE}" 2>&1 &
  pid="$!"
  echo "${pid}" > "${PID_FILE}"
  echo "started pid=${pid}"
  echo "log_file=${LOG_FILE}"
  exit 0
fi

exec "${CMD[@]}"
