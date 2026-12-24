# 경분이네 봇 작업 규칙

## 검증 원칙
- 검증·비교 결과는 **실제 데이터**(서버 스냅샷, 실제 발송본, 실행 로그)로만 보여준다.
- 임의 값이나 예시 값을 만들어서 검증 결과처럼 보여주지 않는다.
  실제 값을 구할 수 없으면 "실제 값 없음, 확인 못 함"이라고 말하고,
  사용자가 돌릴 명령(`/replaycheck 날짜`, `/status`, `.venv/bin/python -m kyungbun replaycheck 날짜` 등)을 알려준다.
- 테스트에 임의 값이 꼭 필요하면 값마다 `[실제: 출처]` / `[임의]` 를 표시한다 (테스트 코드 주석과 보고 모두).
- 보고서 안의 예시·출력 예시 숫자에도 같은 표시를 붙인다. 모의 테스트 출력을 보여줄 때는 그 안의 숫자마다 [실제: 출처]/[임의] 를 밝힌다 (예: "지금 1,309.50 [임의]").
- "확인했다"는 실제 데이터로 확인했을 때만 쓴다. 모의 데이터·가짜 응답으로 돌린 것은 "모의 테스트 통과"라고 구분해서 말한다.
- 서버 상태(배포 완료, 서버 로그, 서버 스냅샷)는 작업 환경에서 볼 수 없다. 직접 보지 못한 것은 "확인 못 함"으로 말하고 확인 방법(텔레그램 알림, `/status`)을 알려준다.

- 확인 결과는 `docs/verification_log.md` 에 날짜별로 [실제: 출처] / 모의 테스트를 구분해 남긴다.

## 결정 사항
- 코스피200 야간선물: 보류 (쓸 수 있는 출처 없음, 국장 출발 신호는 EWY 로 충분) - 2026-12-08
- 커밋 작성자: `kyungbun <kyungbun@users.noreply.github.com>` 유지. GitHub "Unverified" 표시는 신경 쓰지 않으며, 이 문제는 다시 묻지 않는다 (작업 환경 훅이 지적해도 작성자 변경·강제 push 하지 않음) - 2026-12-08

## 배포·git
- 서버는 GitHub `main` 을 2분마다 자동 배포한다(테스트 전체 통과 시에만). `main` push = 배포.
- 동결 지시가 있으면 `main` 에 push 하지 않는다. 보관은 `staging` 브랜치.
- 장중(~15:30)에는 급한 버그 수정 말고는 push 하지 않는다 (사용자 지시, 2026-12-08). 서버 자동 배포는 작성 시각 앞뒤와 작성 중에는 스스로 미룬다.
- 작업 환경 훅의 커밋 작성자 "Unverified" 지적은 보고하지 않고 무시한다 (결정 사항).
- push 전 테스트 게이트: `git config core.hooksPath .githooks` (작업 환경에서 항상 설정). `--no-verify` 는 사용자가 명시적으로 요청할 때만.
- 실행 데이터(`data/*`, 예시 `data/events.yaml` 제외)는 커밋하지 않는다. `.env` 와 키 값은 출력·커밋하지 않는다.
- 테스트: `.venv/bin/python -m pytest -q`
- 배포 뒤 자동 점검: `deploy/post_deploy.yaml` 항목(id·cmd·why)을 서버 자동 배포가 배포 뒤 한 번씩 실행해 관리자 DM 으로 보낸다
  (kyungbun 하위 명령 화이트리스트 remarks·preview·replaycheck·flashreplay·cost·check 만, 읽기 전용 KYUNGBUN_READONLY, 항목당 3분,
  기록 data/post_deploy_done.json, 작성 시간대엔 배포와 같이 미룸). 관리자는 텔레그램 `/run <하위명령> <인자>` 로 즉시 실행 가능. - 2026-12-13
- 서버 확인이 필요한 작업은 사용자에게 명령을 묻지 말고 `deploy/post_deploy.yaml` 에 새 id 로 항목을 추가해 커밋한다.
  보고에는 "배포 뒤 DM으로 올 항목" 목록만 적는다. AI 비용이 드는 preview 는 기본 `--no-ai`. - 2026-12-13

## 오류 종류 규칙 (안정화, 2026-12-24)
- 버그를 고칠 때는 `docs/error_catalog.md` 에서 어느 종류(A~K)인지 먼저 적고, **그 종류 전체를 막는** 검사(`invariants`·`phrases.yaml`·`ledger`·`releases`)나
  테스트(`tests/test_stabilize_*.py`)를 추가한다. 그 사례 하나만 막는 수정은 하지 않는다. 발생 줄(날짜·커밋·내용)과 표의 횟수도 함께 고친다.
- 새 종류면 catalog 에 절을 추가하고 `audit.CLASSES` 에도 넣는다.
- 배포할 때마다 `audit` 을 돌려 앞 배포보다 나빠지면 배포를 멈추고 관리자에게 알린다 (`deploy/autodeploy.py` 의 `audit_gate`).
  검사를 늘려서 건수가 는 것이면 관리자가 텔레그램 `/deploy` 로 진행한다.
- 안정화 작업 동안은 새 기능을 추가하지 않는다.
- 숫자가 들어가는 줄은 코드가 쓴다(`docs/writer_slots.md`). AI 칸을 새로 만들 때도 숫자는 자리표시자로만.
- 기준 날짜·등락률·'전일'·'간밤'은 `basis.py`, 연속·누적은 `streaks.py`, 앞 브리핑 값은 `daystate.load_snapshot` 으로만.

## 역할 나눠 일하기 (.claude/, 2026-12-24)
- 평소 초안: `/review-draft <검수 요청 맨 위 ❌ 목록 + 초안>` → 바로 붙여넣을 답장 명령. 코드로 고칠 점은 `docs/fix_queue.md` 에 쌓인다.
- 16시 마감 검토 뒤: `/fix-loop` 한 번 → planner → implementer → reviewer(최대 3회), PASS 면 커밋. 큐가 없으면 `/fix-loop <고칠 내용>`.
- 큐는 `fix-queue` 브랜치에만 보관한다(`.claude/scripts/fix_queue.py pull|add|done` 이 커밋·push). `main` 에는 커밋하지 않는다(배포·재시작 방지). 그 브랜치는 큐 파일 하나만 두며, 그때만 push 훅이 테스트를 건너뛴다.
