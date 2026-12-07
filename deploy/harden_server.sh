#!/usr/bin/env bash
# 서버 보안 강화 (2단계). root 로 실행. 단계별로 나눠 실행하며, 지금 접속한 SSH 창은 끊지 않습니다.
#
#   sudo bash deploy/harden_server.sh user  kbadmin                  # ① 관리용 계정 만들기(sudo), root 키 복사
#   sudo bash deploy/harden_server.sh addkey kbadmin 'ssh-ed25519 AAAA… 휴대폰'   # 휴대폰 등 공개키 추가
#   (새 창에서  ssh kbadmin@서버IP  로 키 접속되는지 확인한 뒤에만 ↓)
#   sudo bash deploy/harden_server.sh apply kbadmin                  # ② 비번 로그인·root 로그인 끄기 + fail2ban + 자동 업데이트
#   sudo bash deploy/harden_server.sh rollback                       # 문제 생기면 SSH 설정만 원래대로
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
CONF=/etc/ssh/sshd_config.d/00-kyungbun-hardening.conf
[ "$(id -u)" = 0 ] || { echo "sudo 로 실행하세요"; exit 1; }

keys_of() { local h; h="$(getent passwd "$1" | cut -d: -f6)"; echo "$h/.ssh/authorized_keys"; }

case "${1:-}" in
user)
  U="${2:?계정 이름}"
  id "$U" >/dev/null 2>&1 || { adduser --gecos "" "$U"; }      # 여기서 sudo 용 비밀번호를 정합니다
  usermod -aG sudo "$U"
  H="$(getent passwd "$U" | cut -d: -f6)"; install -d -m 700 -o "$U" -g "$U" "$H/.ssh"
  if [ -s /root/.ssh/authorized_keys ]; then
    cat /root/.ssh/authorized_keys >> "$H/.ssh/authorized_keys"; sort -u -o "$H/.ssh/authorized_keys" "$H/.ssh/authorized_keys"
  fi
  touch "$H/.ssh/authorized_keys"; chown "$U:$U" "$H/.ssh/authorized_keys"; chmod 600 "$H/.ssh/authorized_keys"
  echo "등록된 키(지문):"; ssh-keygen -lf "$H/.ssh/authorized_keys" 2>/dev/null || echo "  아직 키 없음 → addkey 로 추가하세요"
  ;;
addkey)
  U="${2:?계정 이름}"; K="${3:?공개키 한 줄 (ssh-ed25519 ... 또는 ssh-rsa ...)}"
  [[ "$K" =~ ^(ssh-ed25519|ssh-rsa|ecdsa-sha2-[a-z0-9-]+)\  ]] || { echo "공개키 형식이 아닙니다 (.pub 파일 내용 한 줄)"; exit 1; }
  F="$(keys_of "$U")"; echo "$K" >> "$F"; sort -u -o "$F" "$F"; chown "$U:$U" "$F"; chmod 600 "$F"
  ssh-keygen -lf "$F"
  ;;
apply)
  U="${2:?키 접속을 확인한 계정 이름}"
  F="$(keys_of "$U")"
  [ -s "$F" ] || { echo "❌ $U 에 등록된 키가 없어 중단합니다 (잠길 수 있음)"; exit 1; }
  id -nG "$U" | grep -qw sudo || { echo "❌ $U 가 sudo 그룹이 아니라 중단합니다"; exit 1; }
  echo "▶ SSH: 키 로그인만, 비밀번호·root 로그인 끄기, 시도 3회"
  cat > "$CONF" <<CONF
# kyungbun: 보안 강화 (되돌리기: sudo bash deploy/harden_server.sh rollback)
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
PermitRootLogin no
MaxAuthTries 3
CONF
  if ! sshd -t; then rm -f "$CONF"; echo "❌ 설정 문법 오류 → 원래대로 둠"; exit 1; fi
  systemctl reload ssh       # reload 는 지금 접속한 세션을 끊지 않음
  sshd -T | grep -E "^(passwordauthentication|permitrootlogin|maxauthtries|pubkeyauthentication) "
  echo "▶ fail2ban: 10분 안에 5번 실패하면 1시간 차단"
  apt-get install -y -q fail2ban >/dev/null
  cat > /etc/fail2ban/jail.d/kyungbun-sshd.local <<JAIL
[sshd]
enabled  = true
backend  = systemd
maxretry = 5
findtime = 10m
bantime  = 1h
JAIL
  systemctl enable -q --now fail2ban; systemctl restart fail2ban; sleep 2
  fail2ban-client status sshd | sed -n 1,6p
  echo "▶ GitHub 자동 업데이트(5분마다)"
  for u in kyungbun-update.service kyungbun-update.timer; do
    sed "s|__APP_DIR__|$APP_DIR|g" "$APP_DIR/deploy/$u" > "/etc/systemd/system/$u"
  done
  systemctl daemon-reload; systemctl enable -q --now kyungbun-update.timer
  systemctl list-timers kyungbun-update.timer --no-pager | sed -n 1,2p
  cat <<MSG

✅ 적용 완료. 지금 창은 닫지 말고, 새 창에서 확인하세요:
   ssh $U@서버IP          → 키로 접속돼야 함 (그다음 sudo -i 로 root)
   ssh root@서버IP        → 거절돼야 함
   비밀번호 접속          → 거절돼야 함
안 되면 이 창에서:  sudo bash deploy/harden_server.sh rollback
MSG
  ;;
rollback)
  rm -f "$CONF"; sshd -t && systemctl reload ssh
  echo "SSH 설정을 원래대로 되돌렸습니다 (fail2ban·자동 업데이트는 그대로)."
  sshd -T | grep -E "^(passwordauthentication|permitrootlogin) "
  ;;
*) sed -n 2,9p "$0"; exit 1 ;;
esac
