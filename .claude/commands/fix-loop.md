---
description: fix-queue 브랜치의 큐(없으면 적은 요청)를 planner → implementer → reviewer 로 돌려 고치고, PASS 면 커밋한다
argument-hint: "[큐가 없을 때 고칠 내용]"
---

너는 조율만 한다. 계획·구현·검토는 각각 `planner`·`implementer`·`reviewer` 에이전트에게 Agent 도구로 맡기고, 한 단계의 결과를 받은 뒤 다음 단계를 시작한다.

적은 요청: $ARGUMENTS

## 0. 준비
- `python3 .claude/scripts/fix_queue.py pull` 로 `fix-queue` 브랜치의 큐를 `docs/fix_queue.md` 에 받는다. 실패하면 빈 큐로 보지 말고 오류를 보고한다(적은 요청이 있으면 그것만 처리한다).
- 대상: 받은 큐에 항목이 있으면 그 항목들(적은 요청이 있으면 함께). 큐가 없거나 비었으면 적은 요청. 둘 다 없으면 "고칠 항목 없음"이라고 보고하고 끝낸다.
- 대상 항목을 그대로 적어 둔다. 도는 동안 큐에 새로 들어온 줄은 이번에 처리하지 않는다.
- `git status --short` 에 이미 있던 변경이 있으면 시작하지 말고 무엇이 있는지 알린다.
- `git config core.hooksPath .githooks` 를 설정한다.

## 1. planner
대상 항목 원문을 넘기고 계획을 받는다. 처리할 항목이 하나도 없으면 이유를 보고하고 끝낸다.

## 2. implementer
계획 전문을 넘긴다. "계획에서 벗어난 점"이 돌아오면 그 이유를 planner 에게 넘겨 계획을 고친 뒤 다시 맡긴다. 이것도 아래 반복 횟수 1회로 센다.

## 3. reviewer
- 매번 **새** 에이전트로 부른다. 넘기는 것은 계획 전문과 "작업 사본의 git diff 를 검토하라"뿐이다. 수행자의 보고, 앞선 판정, 몇 번째인지는 넘기지 않는다.
- 부르기 전과 후에 아래 값을 비교한다. 다르면 검토자가 파일을 바꾼 것이므로 판정을 버리고 멈춰서 보고한다.

```bash
(git diff HEAD --binary; git ls-files -o --exclude-standard -z | xargs -0 -r sha256sum) | sha256sum
```

- 첫 줄이 `FAIL` 이면 계획과 고칠 점 전문을 implementer 에게 넘겨 2번부터 다시 한다. `PASS`/`FAIL` 이 분명하지 않으면 FAIL 로 본다.
- 구현 → 검토는 **최대 3회**다. 3회째도 FAIL 이면 커밋하지 말고 멈춘다. 변경은 작업 사본에 그대로 두고, 큐도 지우지 않고, 남은 문제를 보고한다.
- 판정을 네가 뒤집거나 고칠 점을 줄여서 전달하지 않는다.

## 4. PASS 뒤
1. 바뀐 파일만 이름으로 `git add` 한다(`git add -A` 금지). `docs/fix_queue.md`·`.env`·`data/*` 가 섞이지 않았는지 본다.
2. 작성자를 지정해 커밋한다. 메시지 끝에는 세션이 정한 표기 줄을 붙인다.
   `git -c user.name=kyungbun -c user.email=kyungbun@users.noreply.github.com commit …`
3. push 는 `TZ=Asia/Seoul date` 를 보고 정한다.
   - 거래일(평일, 휴장일 제외) 15:30 전이면 push 하지 않는다. "push 대기 중"으로 보고하고, 15:30 뒤 사용자가 말하면 push 한다.
   - 사용자의 동결 지시가 있으면 `main` 에 push 하지 않는다.
   - 그 밖에는 현재 브랜치와 `HEAD:main` 을 push 한다. `main` push 는 곧 배포다. `main` 이 앞서 있으면 fetch 해서 합치고 전체 테스트를 다시 돌린 뒤 push 한다. 강제 push 와 `--no-verify` 는 쓰지 않는다.
4. `main` push 가 끝난 뒤, 처리한 항목의 줄만 그대로 임시 파일에 적어 큐에서 지운다(스크립트가 `fix-queue` 에 push 한다). 계획에서 뺀 항목과 새로 들어온 줄은 남긴다. push 대기 중이면 고친 것이 사라져도 다시 할 수 있게 큐를 그대로 두고, push 한 뒤에 지운다.
   `FIX_QUEUE_TRAILER="<표기 줄>" python3 .claude/scripts/fix_queue.py done < <항목 파일>`

## 5. 보고 (한국어, 짧게)
- 처리한 항목 (뺀 항목이 있으면 이유)
- reviewer 판정과 반복 횟수
- 커밋과 push 상태 (push 함 / 대기 중 / 커밋 안 함)
- 배포 뒤 DM으로 올 항목 (이번에 추가한 post_deploy id)
- 확인 못 한 것 (서버 배포 여부는 직접 볼 수 없으므로 "확인 못 함"과 확인 방법)
