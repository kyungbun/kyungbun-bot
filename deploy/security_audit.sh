#!/usr/bin/env bash
# 서버 침해 여부 점검 (읽기 전용: 아무것도 바꾸지 않습니다. 키·비밀값은 출력하지 않습니다)
#   sudo bash deploy/security_audit.sh | tee ~/audit_$(date +%m%d_%H%M).txt
set -u
LOGS="/var/log/auth.log /var/log/auth.log.1"
ZLOGS=$(ls /var/log/auth.log.*.gz 2>/dev/null)
# auth.log 가 있으면 그것(약 1~4주 보관), 없으면 journalctl 7일
authlog() {
  if [ -s /var/log/auth.log ]; then { cat $LOGS 2>/dev/null; [ -n "$ZLOGS" ] && zcat $ZLOGS 2>/dev/null; }
  else journalctl --since "7 days ago" --no-pager 2>/dev/null; fi
}
sec() { echo; echo "================ $* ================"; }

sec "0. 기본 정보"
date; hostname; uptime
echo "auth.log 범위: $(authlog | head -1 | cut -c1-32)  ~  $(authlog | tail -1 | cut -c1-32)"

sec "1. 로그인 성공(Accepted): 횟수 / 방식 / 사용자 / IP"
authlog \
 | grep -E "Accepted (password|publickey|keyboard-interactive)" \
 | grep -oE "Accepted [a-z-]+ for [^ ]+ from [0-9a-fA-F.:]+" | sort | uniq -c | sort -rn
echo "※ 위 IP가 본인(집·회사·네이버 콘솔) IP인지 확인하세요. 특히 'Accepted password' 가 낯선 IP면 침해입니다."

sec "2. 실패 시도 상위 IP 10개"
authlog | grep -E "Failed password|Invalid user|authentication failure|Connection closed by authenticating user" \
 | grep -oE "from [0-9a-fA-F.:]+|rhost=[0-9a-fA-F.:]+" | sed -E 's/from |rhost=//' | sort | uniq -c | sort -rn | head -10
echo "실패 총합: $(authlog | grep -cE 'Failed password|Invalid user')"
echo "시도된 사용자 이름 상위 10:"
authlog | grep -oE "Invalid user [^ ]+|Failed password for [^ ]+" | awk '{print $NF}' | sort | uniq -c | sort -rn | head -10

sec "3. last (최근 성공 로그인 20개)"
last -a -n 20 2>/dev/null
sec "3-1. lastb (실패 로그인) 요약"
echo "총 $(lastb 2>/dev/null | grep -vc '^$\|btmp begins')건"; lastb -a 2>/dev/null | awk '{print $NF}' | sort | uniq -c | sort -rn | head -10

sec "4. authorized_keys (지문·설명만, 키 원문 아님)"
for f in /root/.ssh/authorized_keys /home/*/.ssh/authorized_keys; do
  [ -f "$f" ] || continue
  echo "--- $f  (수정: $(stat -c %y "$f" | cut -c1-19), 키 $(grep -cE '^(ssh|ecdsa|sk-)' "$f")개)"
  ssh-keygen -lf "$f" 2>/dev/null
  grep -nE '^(command=|from=|no-|environment=)' "$f" >/dev/null && echo "  ⚠️ 옵션(command= 등)이 붙은 키 있음"
done

sec "5. 계정·sudo"
echo "로그인 가능한 계정(쉘 있음):"; awk -F: '$7!~/(nologin|false|sync|halt|shutdown)$/{print "  "$1" uid="$3" home="$6" shell="$7}' /etc/passwd
echo "uid 0 계정:"; awk -F: '$3==0{print "  "$1}' /etc/passwd
echo "sudo/admin 그룹: $(getent group sudo | cut -d: -f4) / $(getent group admin 2>/dev/null | cut -d: -f4)"
echo "계정·권한 파일 수정 시각:"; ls -l --time-style=long-iso /etc/passwd /etc/shadow /etc/group /etc/sudoers 2>/dev/null; ls -l --time-style=long-iso /etc/sudoers.d/ 2>/dev/null
echo "최근 계정 변경 로그:"; authlog | grep -E "useradd|userdel|usermod|groupadd|new user|new group|password changed|chpasswd|added by" | tail -20

sec "6. 예약 작업(cron)"
for u in $(cut -d: -f1 /etc/passwd); do c=$(crontab -l -u "$u" 2>/dev/null | grep -vE '^\s*(#|$)'); [ -n "$c" ] && { echo "--- crontab $u"; echo "$c"; }; done
ls -l --time-style=long-iso /etc/crontab /etc/cron.d /etc/cron.hourly /etc/cron.daily /var/spool/cron/crontabs 2>/dev/null
echo "최근 7일 바뀐 cron 파일:"; find /etc/cron* /var/spool/cron -type f -mtime -7 2>/dev/null

sec "7. systemd (최근 7일 추가·변경된 서비스/타이머)"
find /etc/systemd/system /lib/systemd/system /usr/lib/systemd/system /root/.config/systemd /home/*/.config/systemd \
     -type f -mtime -7 2>/dev/null
echo "실행 중인 서비스:"; systemctl list-units --type=service --state=running --no-pager --no-legend | awk '{print "  "$1}'
echo "타이머:"; systemctl list-timers --all --no-pager --no-legend | awk '{print "  "$(NF-1), $NF}'

sec "8. CPU 상위 프로세스 / 채굴기 흔적"
ps -eo pid,user,%cpu,%mem,etime,comm --sort=-%cpu | head -12
echo "알려진 채굴기·악성 이름:"; ps -eo pid,user,args | grep -iE "xmrig|kdevtmpfsi|kinsing|minerd|cpuminer|xmr|stratum|\.x86_64|kthreaddi|tsunami|mirai" | grep -v grep || echo "  없음"
echo "/tmp, /var/tmp, /dev/shm 의 실행 파일:"; find /tmp /var/tmp /dev/shm -type f -perm -u+x 2>/dev/null | head -20
echo "삭제된 파일로 실행 중인 프로세스:"; ls -l /proc/*/exe 2>/dev/null | grep deleted || echo "  없음"
echo "ld.so.preload: $( [ -s /etc/ld.so.preload ] && cat /etc/ld.so.preload || echo 없음)"
echo "최근 7일 바뀐 시스템 실행 파일(apt 업데이트 포함일 수 있음):"; find /usr/bin /usr/sbin /bin /sbin -type f -mtime -7 2>/dev/null | head -20

sec "9. 네트워크"
echo "외부와 연결된 세션:"; ss -tunp state established 2>/dev/null
echo "열려 있는 포트:"; ss -tulnp 2>/dev/null

sec "10. SSH 설정 현황 (참고)"
sshd -T 2>/dev/null | grep -iE "^(port|permitrootlogin|passwordauthentication|pubkeyauthentication|maxauthtries|kbdinteractiveauthentication) "
systemctl is-active fail2ban 2>/dev/null | sed 's/^/fail2ban: /'
echo; echo "점검 끝 (아무것도 변경하지 않았습니다)"
