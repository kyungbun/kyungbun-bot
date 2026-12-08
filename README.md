# 🐱 경분이네 국내주식 브리핑 봇

매일 정해진 시각에 국내 시장 데이터를 모아 Claude가 경분이 말투로 브리핑을 쓰고,
**내 텔레그램으로 검수 요청 → 버튼으로 승인 → 채널 발송**까지 자동으로 처리합니다.

## 하루 일정 (개장일만, 공휴일·주말 자동 건너뜀)

| 시각 | 하는 일 | 승인 마감 |
|---|---|---|
| 07:45 | 아침 장전 브리핑 초안 → 검수 요청 | 08:30 |
| 10:00 | 오전 장 시황 브리핑 (개장 후 1시간 흐름·강세/약세 종목) → 검수 요청 | 10:30 |
| 12:30 | 오전장 브리핑 초안 (오전장 지수·수급·특징주·오후장 체크포인트) → 검수 요청 | 13:00 |
| 16:00 | 마감시황 초안 → 검수 요청 | 17:30 |
| **일요일 21:00** | 주간 브리핑 (금요일 미국장: 지수·VIX·공포탐욕·업종·빅테크 + 지난주 성적표 + 다음 주 일정 + 기사) → 검수 요청 | 22:30 |
| 장중 5분마다 | 코스피·코스닥 ±2% 이상, 환율 ±10원 이상 급변 시 **속보 바로 발송** (하루 최대 3건) | - |

시각, 마감, 자동 발송 여부, 속보 기준은 모두 `config.yaml` 에서 바꿀 수 있습니다.

## 핸드폰에서 검수하는 법

초안이 오면 아래 버튼을 누르면 됩니다.

- **✅ 승인·발송**: 채널에 바로 올라감
- **🔄 다시 쓰기**: 같은 데이터로 AI가 새로 씀
- **❌ 취소**: 발송 안 함

고치고 싶으면 초안 메시지를 길게 눌러 **답장**으로 보냅니다.
- 고친 **전체 문장**을 보내면 그대로 교체
- **`!`로 시작**하면 AI에게 수정 요청: `!더 짧게`, `!삼성전자 얘기는 빼줘`

봇 명령어: `/status` `/run morning|early|midday|closing|weekly [날짜|live]` `/pause` `/resume` `/help`

## 일정 등록 (핸드폰 텔레그램에서)

아침 브리핑의 '오늘 일정'과 일요일 주간 브리핑의 '다음 주 일정'은 **등록한 일정만** 들어갑니다 (AI가 일정을 지어내지 않도록).

| 하고 싶은 것 | 봇에게 보내기 |
|---|---|
| 일정 추가 | `/event 12-10 22:30 미국 CPI 발표` |
| 앞으로 2주 일정 보기 | `/events` |
| 일정 삭제 | `/delevent 12-10 1` (12/10의 1번 일정) |

날짜는 `12-10`, `12/10`, `2026-12-10` 모두 됩니다.

## 전문가 시각 켜기 (선택)

아침·10시·12시30분 브리핑에 "키움증권 한지영: …" 처럼 증권사 연구원 발언 요약을 넣습니다.

네이버 검색 API 는 2026-07-31부터 **네이버 클라우드의 NAVER API HUB** 에서만 새로 신청할 수 있습니다.

1. console.ncloud.com 로그인 → Services → Application Service → **NAVER API HUB** → 이용 신청 (약관 동의)
2. Application → **Application 등록** → **NAVER 검색 > 뉴스** 선택, 이름 `kyungbun-bot`
3. Application 의 인증 정보에 나온 Client ID / Client Secret 을 서버 `.env` 의 `NAVER_CLIENT_ID=`, `NAVER_CLIENT_SECRET=` 에 입력
4. `systemctl restart kyungbun`

꼭 챙겨볼 사람은 `config.yaml` 의 `experts.watch` 에 "이름 증권사" 로 추가합니다.

## 데이터 출처

| 정보 | 출처 |
|---|---|
| 국내 지수, 수급, 상승·하락·시총 순위 | 네이버 증권(모바일) |
| 미국 지수, 업종 ETF, 빅테크, 환율, 선물, 금리, 원자재 | 야후 파이낸스 |
| 공포·탐욕 지수 | CNN Fear & Greed (공식 API 아님) |
| 뉴스 제목 | 구글 뉴스 RSS (기사 원문은 가져오지 않음, 언론사 표기) |
| 공시 | DART 오픈API |
| 전문가 시각 (증권사 연구원 발언) | 네이버 뉴스 검색 API (NAVER API HUB): 기사 제목·요약문만 사용, 언론사 표기 (키 없으면 섹션 생략) |
| 주간 등락률 | 야후 파이낸스 (최근 5거래일, 비트코인은 7일) |
| 오늘·이번 주·다음 주 일정 | 자동: 나스닥 경제·실적 캘린더(미국 CPI·FOMC·고용 등 주요 지표, 미국 대형주 실적), 국내 옵션만기일 / 직접: 텔레그램 `/event` |

데이터 하나가 실패해도 나머지로 초안을 만들고, 검수 메시지에 무엇이 빠졌는지 알려줍니다.
Claude 호출이 실패하면 숫자만 넣은 비상 초안을 보냅니다.

> ⚠️ 네이버·야후는 공식 API가 아니라서 사이트가 바뀌면 일부 항목이 빠질 수 있습니다.
> 서버에서 `check` 명령으로 수시로 점검하세요.

---

## 서버 설치 (네이버 클라우드, Ubuntu)

### 1. 서버 접속
내 PC나 핸드폰 SSH 앱(Termius 등)에서 접속합니다.
```bash
ssh -i 내키파일.pem ubuntu@서버공인IP
```
(네이버 클라우드는 처음 접속 시 root 계정과 관리자 비밀번호를 쓰는 경우도 있습니다. 콘솔의 "서버 접속 가이드"를 따르세요.)

### 2. 코드 올리기
서버에서 GitHub 저장소를 받습니다.
```bash
git clone https://github.com/kyungbun/kyungbun-bot.git
```

### 3. 설치 (한 번만)
```bash
cd ~/kyungbun-bot
bash deploy/install.sh
```

### 4. 키 입력
```bash
nano .env
```
`TELEGRAM_BOT_TOKEN`, `CHANNEL_KR`, `ANTHROPIC_API_KEY`, `DART_API_KEY` 를 채웁니다.
`ADMIN_CHAT_ID` 는 아래 5번에서 알아냅니다.

nano 가 불편하면 키 입력 도우미를 쓰세요 (입력값이 화면·기록에 남지 않음):
```bash
.venv/bin/python -m kyungbun setkey
```

### 5. 내 텔레그램 ID 알아내기
```bash
.venv/bin/python -m kyungbun run
```
텔레그램에서 내 봇에게 `/start` 를 보내면 내 ID 를 알려줍니다.
`Ctrl+C` 로 끄고, `.env` 의 `ADMIN_CHAT_ID=` 에 그 숫자를 넣습니다.

### 6. 점검
```bash
.venv/bin/python -m kyungbun check
```
모든 항목이 ✅ 인지 확인합니다.

### 7. 미리보기 (채널에 안 올라감)
```bash
.venv/bin/python -m kyungbun preview morning
```
그날 보낸 브리핑 4개를 새 코드로 다시 만들어 수정 전/후를 비교하려면 (보고서 파일 1개가 관리자 DM으로 옴, 채널엔 안 감):
```bash
.venv/bin/python -m kyungbun regen 2026-12-07
```
정해진 시간대 밖에서 `/run` 으로 만든 초안은 🧪 테스트 모드로 표시되고 채널 발송 버튼이 꺼집니다.
테스트 모드는 실시간 데이터 대신 그날 그 시간대 스냅샷(`data/snapshots/`)을 새 코드로 다시 처리해 재현합니다. 스냅샷이 없으면 없다고 알려 줍니다. `/run morning 12/4` 는 그날 스냅샷, `/run morning live` 는 지금 데이터로 테스트합니다. 테스트 실행분은 `data/snapshots/test/` 에 따로 저장됩니다.
재현할 스냅샷은 그날 채널로 나간 초안의 스냅샷 → 없으면 정해진 수집 시각(아침 07:45)에 가장 가까운 것 순으로 고릅니다(같은 날 밤에 돌린 스냅샷이 있어도 그 값을 쓰지 않음). 고른 파일과 원본 값·재현 값 비교는 서버에서 `.venv/bin/python -m kyungbun replaycheck 2026-12-07` 로 볼 수 있습니다.
모든 초안은 발송 전 검증(숫자 1:1 대조·기준가·수급·기사 날짜·전문가 원문 대조·일정 요일·시간대 표현·내부 문구)을 거치고, 실패하면 검수 요청에 🚫 항목이 표시되며 자동 발송되지 않습니다.

### 8. 봇 켜기 (24시간 자동 실행)
```bash
sudo systemctl start kyungbun
sudo systemctl status kyungbun
```
로그 보기: `journalctl -u kyungbun -f`
설정을 바꾼 뒤 재시작: `sudo systemctl restart kyungbun`

---

### 9. 자동 배포 켜기 (한 번만)
```bash
cd ~/kyungbun-bot && git pull && sudo bash deploy/install_autodeploy.sh
```
- 2분마다 GitHub main 을 확인해 새 커밋이 있으면: 임시 폴더에서 문법·import 검사 + **테스트 전체(pytest)** → 모두 통과하면 반영하고 봇 재시작
- 테스트가 하나라도 실패하면 배포하지 않고 지금 버전 유지 + 텔레그램 알림 (실패 개수·테스트 이름 한 줄). pytest 가 없으면 `requirements-dev.txt` 로 자동 설치
- 검사에 실패하거나 재시작 후 봇이 안 켜지면 이전 버전 유지(되돌림)
- 배포 시간 제한: 브리핑 작성 시각 앞 5분~뒤 10분(평일 07:40~07:55, 09:55~10:10, 12:25~12:40, 15:55~16:10 / 일요일 20:55~21:10)과 봇이 브리핑·regen 을 만드는 동안(`data/producing`)에는 배포·재시작을 미루고 끝난 뒤 반영. `/deploy` 로 요청했으면 "⏸ … 미룹니다" 알림
- 결과는 관리자에게만 텔레그램으로: "✅ 배포 완료 (커밋 메시지)" + [regen 오늘] 버튼
- 텔레그램 명령: `/deploy` 지금 배포, `/regen [날짜]` 재생성 비교, `/replaycheck [날짜] [종류]` 스냅샷 원본 값 vs 재현 값 비교(관리자만, AI·외부 요청 없음), `/status` 현재 커밋·마지막 배포·봇 상태, `/log [분]` 최근 봇 로그 중 시작·중지·수정·오류 줄(관리자만, 키·토큰 가림, `data/logs/bot.log`), `/alertlog [날짜] [시작] [끝]` 장중 속보 점검 기록
- 검수: '!' AI 수정 중에는 승인 버튼이 막히고, 실패·중단되면 '원본으로 승인 / 같은 요청으로 다시 수정' 버튼이 옵니다. 승인 버튼은 가장 최근 미리보기에만 유효합니다
- 배포 기록: `journalctl -u kyungbun-deploy -n 50 --no-pager`

## 비용 참고

- 기본 모델: Claude Sonnet 5.5 (effort medium). 하루 3~4회 브리핑 기준 월 1~2달러 수준 (재작성·AI 수정을 많이 하면 늘어남)
- 글을 더 꼼꼼하게 쓰게 하려면 `config.yaml` 의 `claude.model` 을 `claude-opus-5-5` 로 바꿀 수 있습니다 (약 2배 비용).
- Claude가 드물게 요청을 거절하면 서버가 다른 모델로 자동 재시도하도록 설정되어 있습니다 (`fallbacks="default"`).
- 사용량 기록: Claude 호출마다 `data/usage.jsonl` 에 용도·모델·입력/출력/캐시 토큰·예상 비용(USD)을 한 줄씩 남깁니다.
  - 검수 요청 메시지 맨 아래: `💰 이번 실행: 약 $0.04 (토큰 12,000개)` (초안 작성 + 전문가 판정 호출 합계)
  - `/status`: 오늘·이번 달 누적 예상 비용 / regen 보고서에도 이번 regen 비용 표시
  - 공개 단가(`kyungbun/usage.py` 의 PRICES, Sonnet 5.5: 입력 $2·출력 $10·캐시 읽기 $0.10 / 100만 토큰)로 계산한 예상치이며, 실제 청구액은 Anthropic Console 에서 확인하세요.

## 개발자용

```bash
pip install -r requirements.txt -r requirements-dev.txt
git config core.hooksPath .githooks              # push 전 테스트 게이트 켜기 (한 번만)
python -m pytest -q                              # 테스트
python -m kyungbun preview closing --offline    # 예시 데이터로 미리보기
python -m kyungbun replaycheck 2026-12-07        # 스냅샷 원본 값 vs 재현 값 나란히 (AI·외부 요청 없음)
```
- push 전 테스트 게이트(`.githooks/pre-push`): push 하려는 커밋 그대로를 임시 폴더에 꺼내 테스트 전체를 돌리고, 하나라도 실패하면 push 를 막습니다. 파이썬 경로는 `git config hooks.python <경로>` 로 지정 (없으면 `.venv` → `venv` → `python3`).
