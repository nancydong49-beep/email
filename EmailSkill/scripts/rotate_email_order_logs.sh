#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${EMAILSKILL_ENV_FILE:-${PROJECT_ROOT}/data/runtime/email_order_daemon.env}"

if [[ -f "${ENV_FILE}" ]]; then
  set -a
  # shellcheck source=/dev/null
  source "${ENV_FILE}"
  set +a
fi

LOG_FILE="${SKILL_DAEMON_LOG_FILE:-${SKILL_FLOW_LOG_FILE:-${PROJECT_ROOT}/data/runtime/email_order_flow.log}}"
MAX_BYTES="${SKILL_LOG_ROTATE_MAX_BYTES:-52428800}"
KEEP_FILES="${SKILL_LOG_ROTATE_KEEP_FILES:-7}"

if [[ ! "${MAX_BYTES}" =~ ^[0-9]+$ ]] || [[ "${MAX_BYTES}" -le 0 ]]; then
  echo "错误: SKILL_LOG_ROTATE_MAX_BYTES 必须是正整数" >&2
  exit 2
fi
if [[ ! "${KEEP_FILES}" =~ ^[0-9]+$ ]] || [[ "${KEEP_FILES}" -le 0 ]]; then
  echo "错误: SKILL_LOG_ROTATE_KEEP_FILES 必须是正整数" >&2
  exit 2
fi

if [[ ! -f "${LOG_FILE}" ]]; then
  echo "日志文件不存在，跳过: ${LOG_FILE}"
  exit 0
fi

size="$(wc -c < "${LOG_FILE}")"
if [[ "${size}" -lt "${MAX_BYTES}" ]]; then
  echo "日志未达到轮转阈值: ${LOG_FILE} bytes=${size}/${MAX_BYTES}"
  exit 0
fi

for ((index=KEEP_FILES; index>=1; index--)); do
  current="${LOG_FILE}.${index}"
  next="${LOG_FILE}.$((index + 1))"
  if [[ "${index}" -eq "${KEEP_FILES}" ]]; then
    rm -f "${current}"
  elif [[ -f "${current}" ]]; then
    mv "${current}" "${next}"
  fi
done

mv "${LOG_FILE}" "${LOG_FILE}.1"
: > "${LOG_FILE}"
echo "日志已轮转: ${LOG_FILE}"
