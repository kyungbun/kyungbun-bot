#!/usr/bin/env bash
# 5분마다 GitHub main 을 확인해 새 커밋이 있으면 pull → 라이브러리 갱신 → 문법 점검 → 봇 재시작.
# 실패하면 이전 커밋으로 되돌리고, 관리자(ADMIN_CHAT_ID)에게만 텔레그램으로 알립니다.
# systemd timer(kyungbun-update.timer)가 실행합니다. 직접 실행: sudo bash deploy/auto_update.sh
set -uo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$APP_DIR" || exit 1
PY="$APP_DIR/.venv/bin/python"
LOG_TAG="kyungbun-update"

envval() { grep -E "^$1=" .env 2>/dev/null | head -1 | cut -d= -f2- | tr -d '"'"'"' \r'; }
notify() {  # 키 값은 화면·로그에 찍지 않음
  local token chat; token="$(envval TELEGRAM_BOT_TOKEN)"; chat="$(envval ADMIN_CHAT_ID)"
  [ -n "$token" ] && [ -n "$chat" ] || { logger -t "$LOG_TAG" "알림 실패: 토큰/ADMIN_CHAT_ID 없음"; return; }
  curl -s -m 15 -o /dev/null "https://api.telegram.org/bot${token}/sendMessage" \
       --data-urlencode "chat_id=${chat}" --data-urlencode "text=$1" || true
}
fail() {
  logger -t "$LOG_TAG" "실패: $1"
  notify "🚨 서버 자동 업데이트 실패: $1
$(git log -1 --format='현재 커밋: %h %s' 2>/dev/null)"
  exit 1
}

git fetch -q origin main || fail "GitHub 에서 받아오기(fetch) 실패"
OLD="$(git rev-parse HEAD)"; NEW="$(git rev-parse origin/main)"
[ "$OLD" = "$NEW" ] && exit 0                                  # 변경 없음
FAILED_MARK="$APP_DIR/data/.update_failed"
[ "$(cat "$FAILED_MARK" 2>/dev/null)" = "$NEW" ] && exit 0      # 이미 실패 알린 커밋은 다시 시도·알림 안 함 (새 커밋 오면 재시도)

if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  fail "서버에서 직접 고친 파일이 있어 자동 업데이트를 멈췄습니다 (git status 확인 필요)"
fi
git merge -q --ff-only origin/main || fail "pull(fast-forward) 실패 - 서버 커밋이 GitHub 과 갈라짐"

rollback() {
  mkdir -p "$APP_DIR/data" && echo "$NEW" > "$FAILED_MARK"
  git reset -q --hard "$OLD"
  systemctl restart kyungbun
  fail "$1 → 이전 버전($(git rev-parse --short "$OLD"))으로 되돌렸습니다"
}
if git diff --name-only "$OLD" "$NEW" | grep -qx requirements.txt; then
  "$PY" -m pip install -q -r requirements.txt || rollback "라이브러리 설치 실패"
fi
"$PY" -m compileall -q kyungbun >/dev/null || rollback "코드 문법 오류"
"$PY" -c "import kyungbun.bot" || rollback "봇 코드를 불러오지 못함"

systemctl restart kyungbun
sleep 20
systemctl is-active --quiet kyungbun || rollback "재시작 후 봇이 켜지지 않음"
rm -f "$FAILED_MARK"
logger -t "$LOG_TAG" "업데이트 완료 $(git rev-parse --short "$OLD") → $(git rev-parse --short "$NEW")"
