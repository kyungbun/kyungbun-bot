#!/usr/bin/env bash
# 네이버 클라우드(Ubuntu) 서버에서 한 번만 실행:  bash deploy/install.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
RUN_USER="$(whoami)"
cd "$APP_DIR"

echo "▶ 1/5 필요한 프로그램 설치"
sudo apt-get update -y
sudo apt-get install -y python3-venv python3-pip tzdata

echo "▶ 2/5 서버 시간대를 한국 시간으로 설정"
sudo timedatectl set-timezone Asia/Seoul

echo "▶ 3/5 파이썬 가상환경과 라이브러리 설치"
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

echo "▶ 4/5 설정 파일 준비"
if [ ! -f .env ]; then
  cp .env.example .env
  echo "  .env 파일을 만들었습니다. 다음 단계에서 키를 입력하세요."
fi
chmod 600 .env
mkdir -p data

echo "▶ 5/5 자동 실행 서비스 등록 (서버가 재부팅돼도 봇이 다시 켜짐)"
# 예전 이름(kyungbuni) 서비스가 있으면 정리
if [ -f /etc/systemd/system/kyungbuni.service ]; then
  sudo systemctl disable --now kyungbuni 2>/dev/null || true
  sudo rm -f /etc/systemd/system/kyungbuni.service
fi
sed "s|__APP_DIR__|$APP_DIR|g; s|__USER__|$RUN_USER|g" deploy/kyungbun.service \
  | sudo tee /etc/systemd/system/kyungbun.service > /dev/null
sudo systemctl daemon-reload
sudo systemctl enable kyungbun

cat <<'EOF'

✅ 설치 완료!

다음 순서로 진행하세요:
  1) 키 입력:        nano .env            (저장: Ctrl+O, Enter / 나가기: Ctrl+X)
  2) 점검:           .venv/bin/python -m kyungbun check
  3) 봇 시작:        sudo systemctl start kyungbun
  4) 상태 확인:      sudo systemctl status kyungbun
  5) 로그 보기:      journalctl -u kyungbun -f      (나가기: Ctrl+C)
EOF
