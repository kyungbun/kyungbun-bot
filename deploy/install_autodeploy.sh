#!/usr/bin/env bash
# 자동 배포 설치 (서버에서 한 번만):  sudo bash deploy/install_autodeploy.sh
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
[ "$(id -u)" = 0 ] || { echo "sudo 로 실행하세요"; exit 1; }
cd "$APP_DIR"
[ -x .venv/bin/python ] || { echo "❌ $APP_DIR/.venv 가 없습니다. 먼저 deploy/install.sh 를 실행하세요."; exit 1; }

echo "▶ 1/4 예전 자동 업데이트 타이머 정리"
for u in kyungbun-update.timer kyungbun-update.service; do
  systemctl disable --now "$u" 2>/dev/null || true
  rm -f "/etc/systemd/system/$u"
done

echo "▶ 2/4 배포 서비스(kyungbun-deploy, 봇과 별도)와 2분 타이머 등록"
for u in kyungbun-deploy.service kyungbun-deploy.timer; do
  sed "s|__APP_DIR__|$APP_DIR|g" "deploy/$u" > "/etc/systemd/system/$u"
done
systemctl daemon-reload
systemctl enable -q --now kyungbun-deploy.timer

echo "▶ 3/4 새 텔레그램 명령(/regen /deploy /status)을 쓰도록 봇 재시작"
mkdir -p data
systemctl restart kyungbun
sleep 5
systemctl is-active --quiet kyungbun && echo "  봇: 실행 중" || { echo "  ❌ 봇이 켜지지 않았습니다: journalctl -u kyungbun -n 30"; exit 1; }

echo "▶ 4/4 확인"
systemctl list-timers kyungbun-deploy.timer --no-pager | sed -n 1,2p
cat <<'MSG'

✅ 자동 배포 설치 완료
 - 2분마다 GitHub main 을 확인해서 새 커밋이 있으면 검사 후 배포하고 텔레그램으로 알려드립니다.
 - 텔레그램: /deploy (지금 바로 배포)  /regen [날짜]  /status
 - 배포 기록 보기: journalctl -u kyungbun-deploy -n 50 --no-pager
MSG
