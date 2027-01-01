# 오류 종류 목록 (error catalog)

- 출처: `git log`(12/06~12/24), `docs/verification_log.md`, `docs/경분이_개선요청서.md`, `tests/` 의 [실제: …] 표시.
- "발생"은 **기록에 남은 사례 수**다(같은 날 같은 원인은 한 줄). 기록에 없는 오류까지 센 것은 아니다. 서버 전체 스냅샷 기준 건수는 `audit` 명령이 센다.
- 버그를 고칠 때: ① 여기서 종류를 먼저 찾고 ② 그 종류 전체를 막는 검사·테스트를 넣고 ③ 발생 줄을 추가한다. 새 종류면 절을 새로 만든다 (CLAUDE.md).
- 발생 줄 형식: `- 날짜 · 커밋 · 내용` (`tests/test_stabilize_catalog.py` 가 형식과 아래 표의 횟수를 맞춰 본다).

## 요약

| 종류 | 발생 | 막는 곳 |
|---|---|---|
| A 기준일·기준가 | 13 | `basis.py`, `invariants` 등락률·기준 |
| B 앞선 값 재사용 | 3 | `daystate.py`, `invariants` 아침 값 |
| C 연속 일수·누적 | 5 | `streaks.py`, `invariants` 수급 |
| D 발표 결과 | 8 | `releases.structured`·`result_warnings`, `invariants` 발표 |
| E 일정 | 16 | `invariants` 날짜·일정, `validate.check_day_scope` |
| F 반복 | 9 | `ledger.py` |
| G 말투 | 8 | `phrases.py` + `phrases.yaml` |
| H 내부 문구 | 6 | `phrases.py` + `phrases.yaml`, 자리표시자 작성기 |
| I 형식 | 12 | 코드 템플릿 + `phrases.py` 형식 검사 |
| J 출처·내용 품질 | 14 | 일부만: `facts`(한마디), `slots`, `phrases`, `invariants` 내용(밸류에이션·전문가 방향은 경고) |
| K 운영 흐름 | 6 | `invariants` 시세 시각, `audit`, `test_stabilize_catalog` |
| L 빠진 내용 | 1 | `coverage.py`, `invariants` 섹션 대조 |

## A. 기준일·기준가 오류
발생
- 12/07 · fc17364 · 주간 등락을 봉 개수로 계산해 지난주 성적표에 엉뚱한 기준
- 12/07 · 4e9c0df · 전일 종가 기준이 브리핑마다 다름, 원/달러 기준가 제각각
- 12/14 · e1674a5 · 원자재 +0.00%(마지막 거래일이 아닌 값끼리 비교), 아침 전일 종가가 목요일 종가로 저장(5c08789)
- 12/17 · b10ed04 · EWY 분배금 반영 전 기준가로 -3.30%
- 12/18 · ed84bb7 · 미국 종가 등락률이 실행 시각에 따라 기준이 바뀜
- 12/21 · 12238cc · 월요일 선물 시각(휴장 전 시세)과 '간밤'·'전일' 표기
- 12/21 · 556504a · 프리마켓이 목요일 종가 대비(테슬라 +5.92%, 금요일 종가 대비 +1.26%)
- 12/22 · e6cbfa3 · '전일' 표기를 월요일만 고쳐 화요일에 재발
- 12/24 · da4501c · 야후 일봉 12/22 누락 → 이틀 전 종가와 비교(S&P500 +0.40%, 맞는 값 +0.82%) (점검에서 더 찾음: 고침 명령이 기준 날짜만 바꾸고 등락률은 그대로 둘 수 있었음 → 둘을 함께 바꿈; 주간 미리보기에서 야후 12/24 국내 지수 일봉이 비어 12/23 종가가 마지막 종가로 나옴 → 네이버로 채우고 못 채우면 ❌; 선물 한 줄에 틀린 값이 둘이면 명령이 하나만 고침)
- 12/27 · f94a050 · 주간 등락을 달력 7일 전 종가와 비교: 12/25 휴장이라 12/24 ÷ 12/17 이 됨(코스피 +1.80%, 맞는 값 12/18 대비 +1.86%), 저점에 지난주 12/18 종가가 들어감 → 기준일을 그 주 앞의 마지막 거래일로(`basis.week_base_day`), 달력으로 다시 계산해 다르면 ❌
- 12/27 · f94a050 · 주간 글의 '금요일 미국장'이 고정 글자라 12/24(목) 세션에도 금요일 → 세션 날짜에서 요일을 만듦(`basis.us_title`)
- 12/29 · 7900aff · 미국 10년물 변동폭이 미국장 마감 +1.2bp·아침 +0.8bp(둘 다 5.04%): 기준가를 바꿀 때 반올림한 5.04 에서 뺌(5.04-5.028) → 반올림 전 값(`price_raw`)으로, 줄에 '12/24(목) 미국 종가 대비' 표기
- 01/01 · d3ba9e6 · 맞는 문장을 숫자 불일치 ❌ 로 막음: '코스닥은 장중 -0.41%에서 출발해 마감 +2.27%', 다음 문장의 원/달러 값을 필라델피아 반도체 값으로 봄 → 항목 값은 그 문장 안에서만, '…%에서'는 출발값

근본 원인: 등락률을 만드는 곳이 여러 곳(야후 응답 값, 네이버 응답 값, 일봉, 5분봉)이고 기준값에 날짜가 붙어 있지 않아 "무엇과 비교했는지"를 코드가 모름. '전일' 같은 말은 날짜 계산과 따로 글자로 씀.

12/24 전의 방어: 일봉 고정(`pin_us_close`), `expected_prev_date`, 아침 값 재계산, `check_us_close_base`.

왜 다시 났나: 12/18 수정은 "일봉으로 고정"까지만 하고 일봉에 빠진 날이 있을 때 기준 날짜가 달력상 직전 거래일인지 확인하지 않음. 12/21 수정은 월요일 조건으로만 들어감.

이번 수정: `basis.py` 한곳에서 달력·기준 날짜·등락률·'전일/간밤' 표기. 모든 시세 줄에 (값, 기준값, 기준 날짜, 시세 시각) `quote`. 검사: 모든 등락률 재계산(0.05%p), 기준 날짜 = 달력상 직전 거래일, 기준 표기 ↔ 실제 기준, '전일·간밤' 글자는 basis 밖 코드에서 금지(테스트). 16개 사례 점검에서 더함: 일봉에도 앞선 스냅샷에도 직전 종가가 없으면 등락률을 비움(야후 값을 두지 않음), 실시간 줄(VIX·금리·원자재)도 같은 규칙, 기준 날짜 모름은 실패(12/24 전 스냅샷은 경고). 비운 금리 줄도 '%'는 그대로(I).

검사: 데이터 ❌ `data.base_date` `data.pct` `data.remark` `data.undated` `data.week_close` `data.week_base` `data.vs` `validate.week_vs_day` `snap.warnings` / 데이터 ⚠️ `data.undated.old` / 문장 ❌ `text.base` `text.label` `validate.check_numbers` `validate.check_block_basis` `validate.check_morning_basis` `validate.check_basis_dates` `validate.check_ewy_price` `validate.check_range_claims` `validate.check_article_prices` `validate.check_mover_pcts` `validate.check_us_intraday` `validate.check_us_pre_paths` / 문장 ⚠️ `text.base.wide` `text.rate_base` `text.session_day` `validate.check_us_close_base`

## B. 앞선 값 재사용
발생
- 12/08 · 6c3f1d0 · 10:00 반도체 줄이 아침 스냅샷에서 일부만 가져옴
- 12/21 · 824f40d · 마감이 옛 스냅샷 일정을 다시 써서 GDP 누락
- 12/24 · 74421e0 · 10:00·12:30·마감이 아침의 틀린 EWY -0.05%·필라델피아 반도체 -2.91% 를 그대로 씀(맞는 값 +2.19%·+1.75%) (점검에서 더 찾음: 재현이 기준을 모르는 옛 값을 그대로 남김; "12/8 아침 EWY -2.65%" 같은 다른 날 값을 오늘 아침 값으로 보던 오탐)

근본 원인: 브리핑끼리 공유하는 값의 저장소가 없어 앞 브리핑의 **스냅샷 파일**을 그때그때 읽음. 앞 값이 고쳐졌는지 알 방법이 없음.

12/24 전의 방어: `load_morning` 이 아침 5개 값만 다시 계산.

왜 다시 났나: 고친 값이 저장되지 않아 읽는 쪽마다 다시 고쳐야 했고, 새로 읽는 곳이 생기면 빠짐.

이번 수정: `daystate.py` 가 고친 값을 저장하고 뒤 브리핑은 `load_snapshot` 으로만 읽음. 답장으로 고친 발송본의 차이를 다음 검수 요청에 표시. 검사: 장중·마감의 아침 EWY·필라델피아 반도체 재계산. 16개 사례 점검에서 더함: 문장 모양과 상관없이 글에 적힌 아침 값을 그날 아침 스냅샷과 대조, 기준을 확인 못 한 아침 값은 옮기지 않음. 재현(오늘 스냅샷은 발송 가능)도 저장된 옛 값을 지우고 관리자 메모에 남김.

검사: 데이터 ❌ `data.morning` `data.morning_unknown` / 데이터 ⚠️ `data.morning_unknown.old` / 문장 ❌ `text.morning` `validate.check_core_theme` `validate.check_since_morning` / 문장 ⚠️ `text.morning.wide`

## C. 연속 매매 일수·누적
발생
- 12/15 · 68ec1a9 · 기타법인 연속을 5거래일만 거슬러 봄
- 12/17 · 1697b0a · 5,000억 기준에서 기록이 끊김(b10ed04 와 같은 날)
- 12/22 · e6cbfa3 · 거슬러 보는 범위가 장중 10일·마감 20일 → 같은 날 11일/12일 (점검에서 더 찾음: 12/7 기록 하나만 빠져도 같은 '11일'이 확정으로 나갈 수 있었음; 12/8~12/9 마감 스냅샷에 방향이 없어 재현이 멈춤; audit 이 같은 날 아침 스냅샷의 빈 기록을 마감에 써서 마감 일수를 세지 못했음)
- 12/22 · e6cbfa3 · 장중 흐름에 오늘을 넣는지가 주체마다 다름
- 12/28 · f8890dd · 10:00 한마디 기타법인 '(추정)' 누락으로 검증 실패 → 작성 직후 코드가 '기타법인(추정)'으로 고침(`writer.fix_other_estimate`, 검사와 같은 판정 기준)

근본 원인: 연속 계산이 `other_streak`·`flow_streaks`·`flow_turns`·`flow_runs` 네 벌. 범위·끊기는 기준·오늘 포함 여부가 각자 다름.

12/24 전의 방어: 네 함수가 같은 상수 STREAK_LOOKBACK 을 씀.

왜 다시 났나: 한 함수를 고칠 때 나머지 셋은 그대로였음.

이번 수정: `streaks.records` 하나로 장중·마감 모두 계산(include_today 필수 인자), 전환 표기도 여기서만. 검사: 수급 합계 0, 금액 = 데이터, 일수·누적 = 전날 마감 기록 + 오늘. 16개 사례 점검에서 더함: 전날 기록 대조를 장중(10:00·12:30)에도, 마감 기록이 빠진 날이 있으면 일수를 쓰지 않고 검수 메모에 날짜(글에 쓰면 실패). 확정으로 보는 것은 기록 시작일 12/7(`streaks.FIRST_RECORD`)까지 빠짐없이 이어진 경우뿐(12/7 하나만 없어도 11일이 되어 같은 오류가 되살아남). 한계: 12/7 앞의 매매 방향은 기록이 없어 확인 못 함 → '12일 연속'은 기록이 있는 기간의 일수.

검사: 데이터 ❌ `data.flow_sum` `data.run_days` `data.run_unknown` `validate.flow_blocks` / 문장 ❌ `text.flow` `validate.check_flow_lead` `validate.check_flow_changes` `validate.check_turn_claims` `validate.check_other_estimate` `validate.check_flow_causal` / 문장 ⚠️ `text.kor_run` `text.flow.wide` `validate.check_flow_turn`

## D. 발표 결과 파싱·누락
발생
- 12/11 · 117bba1 · CPI 전년비·전월비 라벨 없음
- 12/13 · bc97142 · PPI·소매판매·ECB 라벨 없음
- 12/16 · dba204c · PPI 가 대상 목록에 없어 누락
- 12/18 · 1e8e0cf · 실업수당·ECB·마이크론 실적 누락, 전주 수정치(ee72a5f)
- 12/20 · 69ae354 · '결과 확인 못 함' 10줄
- 12/23 · 288afa1 · 나스닥 응답 실패 때 결과가 통째로 빠짐
- 12/24 · da4501c · 실업수당 '181K · 이전 1671K'(계속 청구 값), 근원 PCE 누락 (점검에서 더 찾음: 이전치가 수정된 정상 주까지 막지 않게 공식 출처로 다시 확인)
- 01/01 · bcb3787 · 12/16 PPI·12/18 실업수당·ECB·마이크론·나이키가 조용히 빠지고 12/31 프리뷰 본문에 '결과 확인 못 함'이 나감 → 예정 발표 장부 `releases.settle`: 앞 브리핑 일정의 지표·관심 실적을 모두 '결과' 또는 검수 경고 '확인 못 함'으로 처리, 본문엔 결과만

근본 원인: 결과가 처음부터 문장(`lines`)이라 값끼리 비교할 수 없음. 대상은 손으로 적은 목록이고 "일정에는 있었는데 결과가 없음"을 보지 않음.

12/24 전의 방어: 3배 초과·이전치 일치 경고, `missing_releases`.

왜 다시 났나: 지표를 하나씩 목록에 더하는 식으로 고쳐 목록에 없는 다음 지표에서 되풀이.

이번 수정: `releases.structured` 로 지표·기간·라벨·실제·예상·이전·시각·출처를 나눠 저장. 검사: 이전치와 같음, 3배 초과, 일정에 있던 핵심 지표(CPI·PCE·고용·GDP·FOMC·실업수당) 결과 없음, 라벨 없음. 16개 사례 점검에서 더함: 이전치와 같거나 3배 넘게 차이 나는 수준 지표는 공식 출처 + 기사로 다시 확인해 맞을 때만 쓰고, 아니면 '결과 확인 못 함'(3배 차이는 예외 없음, 이전치 겹침은 공식 출처와 다른 출처 1곳이 같은 값일 때만 통과), 앞 브리핑 일정에 있던 핵심 지표가 저장된 결과에 없으면 발송 전 실패(지표 이름은 정확히 비교: 근원 PCE ≠ PCE).

검사: 데이터 ❌ `data.release_size` `data.release_missing` `releases.structure` / 데이터 ⚠️ `releases.result_warnings` / 문장 ❌ `text.release_actual` `validate.check_forecast_arrows` `validate.usnews.check_big_events` / 문장 ⚠️ `text.release_size` `text.release_size.wide` `text.release_missing` `text.release_missing.wide` `validate.forecast_previous_warnings`

## E. 일정
발생
- 12/07 · 20b3c7e · 경제지표 날짜 하루 밀림(UTC 자정), FOMC 날짜
- 12/11 · bc97142 · 이미 발표된 코스트코 실적이 일정에 남음
- 12/14 · d65ca1c · 수집 실패와 일정 0건을 구분 못 함
- 12/15 · 68ec1a9 · 일본은행 시각(출처끼리 다름)
- 12/16 · dba204c · 한국 수출 비발표일, 하루치 수집 실패
- 12/18 · ee72a5f · 토요일 00:00 지표, 금요일 마감의 다음 주 일정
- 12/20 · 80855bc · 국내·미국 휴장, 조기 폐장이 일정에 없음
- 12/21 · 12238cc · 12/23 00:00 지표·GDP 누락, 휴장 이름('25일 연말 휴장')
- 12/21 · 12238cc · '거래일은 24일 하루'(이번 주 범위 없음)
- 12/22 · e6cbfa3 · 같은 시각 실업수당 누락
- 12/23 · d02e984 · 이미 지난 00:00 지표가 '오늘 일정'에 남음 (점검에서 더 찾음: '이번 주 일정'에서 날짜가 윗줄에 있는 맞는 일정을 지난 일정으로 막던 오탐)
- 12/24 · 74421e0 · 오늘 밤 미국장 줄 시각 표기
- 12/28 · f8890dd · 마감 '👀 이번 주 남은 일정'에 일정 없이 본문 요약 3줄 → 그 섹션은 코드가 일정 줄만 쓰고 휴장뿐·⏳ 와 겹치면 섹션째 생략(`writer.week_rest_lines`), 일정 섹션의 일정 아닌 줄 ❌(`validate.check_schedule_lines`)
- 12/29 · 7900aff · 미국장 마감: 나스닥 ReadTimeout 을 'ForexFactory 에 미국 지표 없음 → 지표 없음'으로 봄, 일정 섹션에 '23:30 개장'만 → 응답 실패는 '일정을 불러오지 못했습니다'(보조 캘린더 0건도 실패), 개장 줄 '23:30 미국 정규장 개장'
- 01/01 · 8e4f5f9 · 폐장일을 '이번 주 마지막 거래일'로만 씀, 체크포인트 '04:00 FOMC 의사록'에 날짜 없음(12/30) → `econcal.year_edge` 가 폐장일·새해 첫 거래일을 일정과 문장에, 오늘이 아닌 일정 줄에는 코드가 날짜를 붙임
- 01/01 · 5d07c09 · 국내만 쉰 다음 날 아침 제목을 코드가 '간밤 미국장'으로 씀 → 같은 날 '간밤' 금지 검사에 ❌ → `basis.us_session_label(kr_break)` 가 날짜로 (작업 환경 재현에서 찾음, 발송본 아님)

근본 원인: 일정이 문자열 목록이라 "브리핑 시각 전인가"를 한곳에서 거르지 못함. 섹션마다 날짜 범위를 따로 계산.

12/24 전의 방어: `split_released_today`, `drop_tonight_dups`, 달력 대조 검사들.

왜 다시 났나: 자정을 넘는 시각(00:00~06:00)을 섹션마다 따로 처리.

이번 수정: 일정 줄은 코드가 씀. 검사: 브리핑 시각 전 일정이 모든 '일정' 섹션에 없음, 요일, D-N. 16개 사례 점검에서 더함: 남은 거래일 수·날짜는 '이번 주' 같은 범위가 없으면 경고(전 종류), AI 칸은 거래일 수를 직접 못 씀, 휴장 이름 대조를 주간 브리핑에도.

검사: 데이터 ❌ `data.past_event` / 문장 ❌ `text.weekday` `text.dday` `text.past` `validate.check_calendar_labels` `validate.check_calendar_failed` `validate.check_ahead_events` `validate.check_upcoming_kept` `validate.check_checkpoint_events` `validate.check_released_in_today` `validate.check_trading_days` `validate.check_holiday_claims` `validate.check_dates` `validate.check_remark_events` `validate.check_schedule_lines` / 문장 ⚠️ `text.closure_day` `text.past.wide` `text.day_scope` `text.undated_time`

## F. 반복
발생
- 12/07 · 17e1ff7 · 같은 첫 문장·한마디가 이틀 연속(8328be0 이전 기록)
- 12/11 · 117bba1 · 같은 전문가·같은 요지 3일
- 12/14 · 5c08789 · 한마디가 본문 숫자를 되풀이, 같은 기사가 재료와 약세 종목에 함께
- 12/21 · 12238cc · 대형주 흐름이 다른 섹션 종목을 되풀이
- 12/22 · e6cbfa3 · '이번 주 남은 거래일 2일' 하루 3번
- 12/23 · d02e984 · 같은 문장이 말만 바뀌어('이틀') 하루 3번
- 12/24 · 74421e0 · 10:00 반도체 줄 중복, 한마디가 수급 블록을 되풀이
- 12/28 · f8890dd · 마감 삼성전자·SK하이닉스가 '아침 신호 대비'와 '특징주'에 중복 → 앞 섹션에 등락률과 함께 나온 종목은 특징주에서 뺌(`writer.drop_feature_dups`)
- 01/01 · b4cdbf4 · 체크포인트·한마디가 본문 숫자 되풀이(12/14·12/29), 일정 섹션에 본문 요약(12/28) → 작성 직후 `tidy` 가 세 번째 반복·정보 없는 체크포인트·일정 아닌 줄을 지움

근본 원인: 비교 대상이 체크포인트·한마디로 한정돼 있고, "무슨 사실을 말했나"가 아니라 글자로 비교.

12/24 전의 방어: `drop_sent_today_repeats`(거래일 문장), `cross_repeat`.

왜 다시 났나: 금지하는 문장을 정규식으로 하나씩 더함. 본문의 다른 섹션은 비교하지 않음.

이번 수정: `ledger.py` 가 그날 발송본의 문장·사실을 저장. 검사(경고): 앞선 브리핑·섹션끼리 같은 사실·문장, 한마디가 수급 숫자를 다시 말함. 16개 사례 점검에서 더함: 남은 거래일 사실은 말이 달라도('마지막 거래일', '오늘로 거래를 마칩니다') `repeat.is_trading_days_fact` 하나로 판정. 일수를 말한 문장은 자동 제외·실패, 다른 말로 바꾼 문장은 경고만(지우지 않음).

검사: 문장 ❌ `repeat.trading_days` `validate.check_closing_dups` `validate.check_same_article` `validate.check_repeats` `validate.check_bigcap_dups` `validate.usnews.check_prev_morning` `validate.sentlog.check` `validate._repeat.cross_repeat` / 문장 ⚠️ `ledger.repeat` `repeat.trading_days.wide` `validate.repeat.check` `validate.repeat.self_check`

## G. 말투
발생
- 12/10 · 5e4632f · '보셔도 괜찮겠습니다'
- 12/13 · c3373a7 · 금지한 말의 변형 '살펴보셔도 괜찮겠습니다'
- 12/14 · d65ca1c · 감정 짐작, 같은 끝맺음
- 12/16 · f4527aa · '함께 보는 편이 정확합니다'
- 12/17 · b10ed04 · 수급을 지수의 원인으로 단정
- 12/22 · e6cbfa3 · '보는 편이 좋겠습니다', '시가총액 1위답게'
- 12/23 · d02e984 · 헤드라인·체크포인트의 '살펴볼 필요가 있습니다'
- 01/01 · d3ba9e6 · 주어 없는 전망('내일도 더 오를 것으로 예상됩니다')이 통과(테스트에서 찾음, 발송본 아님) → `phrase.forecast_bare`

근본 원인: 검사가 한마디에만 걸려 있고 나머지 섹션은 검사 밖. 문구를 하나씩 금지.

12/24 전의 방어: `remarks.tone_problems`, `check_remark_tone`, `TONE_BANNED`.

왜 다시 났나: 섹션을 옮기거나 어미만 바꾸면 통과.

이번 수정: `phrases.yaml` 목록을 모든 줄에 적용(섹션 구분 없음), 국내·미국 같음.

검사: 문장 ❌ `phrase.advice` `phrase.emotion` `phrase.forecast` `phrase.forecast_tail` `phrase.evaluative` `validate.check_remark_tone` `validate.check_headline_rules` `validate.check_time_words` `validate.check_break_words` / 문장 ⚠️ `phrase.advice_soft` `phrase.forecast_bare` `validate.remark_ending_warnings`

## H. 내부 문구 노출
발생
- 12/07 · f2e5a5b · '생략', 'DATA' 같은 작성 메모
- 12/18 · ed84bb7 · '(기간은 서로 다름)' 규칙 문구
- 12/22 · e6cbfa3 · '아침 체크포인트 반도체:'
- 12/22 · 824f40d · 미국 프리뷰의 '나스닥 … 응답 없음'
- 12/24 · 74421e0 · '등록된 주요 일정 없음 대신 아래 휴장 일정 확인', '기사에서 상승 마감 확인' (점검에서 더 찾음: 결과 줄의 '나스닥 일정 1.56달러'를 코드가 만들고 있었음)
- 12/28 · f8890dd · 아침 한마디 '두 숫자는 기준 시점이 달라 방향을 맞붙여 보기 어렵고, … 별도로 확인되는 값이 더 정확합니다'(12/18 H5a 는 괄호만 잡음) → 비교·기준·확인 메타 문장 ❌(`phrase.meta_compare`)

근본 원인: AI 가 전체 본문을 쓰면서 지시문·DATA 이름을 문장으로 옮김.

12/24 전의 방어: `BANNED_PHRASES` 줄 삭제, `check_internal_phrases`, `check_label_leak`.

왜 다시 났나: 나온 문구만 목록에 더함. AI 에게 규칙 32개와 필드 이름을 통째로 넘기는 구조는 그대로.

이번 수정: AI 는 정해진 칸의 문장만 쓰고(`slots.py`) 섹션 제목·데이터 줄은 코드가 씀 + `phrases.yaml` 내부 문구 검사. 함께 찾은 문제: 코드가 만든 '결과 확인 못 함' 줄이 금지 문구에 걸려 지워지고 있었음(고침).

검사: 문장 ❌ `phrase.banned_line` `phrase.label_leak` `phrase.instruction` `phrase.article_meta` `phrase.rule_leak` `phrase.meta_compare` `phrase.source_state` `validate.check_cleanliness` `validate.check_repro_block`

## I. 형식
발생
- 12/14 · e1674a5 · 금리 세 자리, 등락률 괄호 두 번(5c08789)
- 12/15 · 68ec1a9 · '예상 상회+7.9%' 띄어쓰기
- 12/16 · dba204c · EWY 가격 누락
- 12/21 · 12238cc · 원/달러 '원' 누락, '12,983억'
- 12/22 · e6cbfa3 · 소수 자리('금 3,634.6', '28,003')
- 12/23 · d02e984 · 원자재 '달러' 누락 회귀, '(하락 신호) → 하락 신호와 달리' (점검에서 더 찾음: bp 를 비운 금리 줄에서 '%'가 빠짐, 배포 전에 고침)
- 12/27 · f94a050 · 모두 오른 날 '내린 업종' 아래에 기술 +0.45% → 부호로 나눠 '덜 오른 업종'(`writer.sector_groups`)
- 12/28 · f8890dd · 아침 '지난 거래일(지난 목요일(12/24))' 괄호 중첩, 마감 '(12/24(목) 서울 종가 대비) (12/28 16:00 기준)' 괄호 두 번 → 발송 전 한 괄호로(`writer.fix_parens`), 남으면 ❌(`phrase.paren_nest` `phrase.paren_double`)
- 12/29 · 7900aff · '5,183.64을', '15.43로' → 숫자 끝 읽는 소리로 조사 자동 교정(`josa.fix`, writer.clean), 남으면 ❌(`validate.josa.problems`)
- 01/01 · 7ffe59c · 미국 채널 '강한 업종'이 부호를 안 보고 위 2개를 씀(1/1 필수소비재 -0.27%), 단위(원·억·달러) 뒤 조사는 안 고침 → `writer.sector_lines` 는 오른·내린 업종만 세고 모자라면 'N개', `josa.UNIT` 로 단위 끝소리
- 01/01 · 5d07c09 · 10:00·12:30 글에서 원/달러 줄이 '📢 발표 결과' 아래로 들어가 거짓 ❌ → 발표 결과를 지수·환율 줄 뒤로 (작업 환경 재현에서 찾음, 발송본 아님)
- 01/01 · d3ba9e6 · 코드가 쓰는 첫 문장의 조사 '기관가 10거래일 연속' → `josa.subject`, 주체 뒤 조사 전체를 `josa.fix` 가 고치고 남으면 ❌ (점검 DM 에서 찾음, 발송본 아님)

근본 원인: 숫자 줄을 AI 가 프롬프트의 예시를 보고 베껴 씀 → 예시를 고치면 다른 형식이 흔들림.

12/24 전의 방어: 단위·소수·1조 검사 각각.

왜 다시 났나: 12/22 에 소수 자리 예시를 고치며 단위가 빠진 예시를 넣었고, 12/23 에 달러가 사라짐.

이번 수정: 숫자 줄은 모두 코드 템플릿, AI 문장의 숫자는 자리표시자만(밖에 쓰면 실패). `phrases.yaml` 단위·소수·1조·화살표 검사, 헤드라인 두 문장. 16개 사례 점검에서 더함: 달러 단위는 화살표가 없는 문장(답장 수정·한마디)에서도 검사, 금리 판정은 `yahoo.is_rate` 하나로(bp 를 비워도 '4.21%')·'N년물 금리' 뒤 '%' 없는 숫자와 화살표 없는 달러 값은 경고.

검사: 문장 ❌ `text.headline` `phrase.jo` `phrase.decimals` `phrase.signal_dup` `phrase.arrow_sign` `phrase.fx_unit` `phrase.usd_unit` `phrase.paren_nest` `phrase.paren_double` `validate.josa.problems` `validate.check_role` `validate.check_live_title` `validate.check_rate_decimals` `validate.check_price_decimals` `validate.check_checkpoint_numbers` `validate.check_tonight_preview` `validate.check_us` / 문장 ⚠️ `phrase.usd_unit_name` `text.sector_sign` `text.sector_strong` `phrase.fx_unit.wide` `phrase.usd_unit_plain` `phrase.rate_unit` `validate.check_headline_index`

## J. 출처·내용 품질
발생
- 12/08 · dae4dc0 · 서로 다른 기사의 원인을 한 문장으로('테슬라와 엔비디아가 합병 무산 여파로')
- 12/09 · 4f68cbf · 현대모비스 '외국인·기관 순매수 1위'(실제 외국인 순매도)
- 12/11 · 117bba1 · 전문가 요약의 방향이 원문과 다름
- 12/15 · 68ec1a9 · 야간선물 수치, 연예 매체
- 12/17 · 1697b0a · topstarnews, 큰 사건을 매체 1곳으로
- 12/21 · 824f40d · 전문가 방향이 현재 시세와 반대, '2~6%대'
- 12/22 · e6cbfa3 · 도메인 출처 ziksir.com, PER 3.5배, 현대차 +0.48% 를 강세 종목으로
- 12/23 · d02e984 · 채권 기사를 오전장 재료로, 신용평가사 S&P 혼동
- 12/24 · 74421e0 · 신규 상장 기사를 재료로, '+5%대', 등락을 되풀이하는 이유
- 12/28 · f8890dd · 아침 '백악관의 대만 공격 불가피 경고'(톱뉴스 1곳), 체크포인트 '…범위 밖의 일정도 함께 보입니다', 셀트리온 '22만2000원을 기록' → 큰 사건 2곳 규칙에 지정학·톱뉴스 제외 매체, 체크포인트 줄에 숫자·일정·종목 ❌(`validate.check_checkpoint_info`), 가격 서술 이유는 그 종목 삭제
- 12/29 · 7900aff · 미국장 마감 한마디 '대형주와 중소형주 사이 흐름이 달랐고'(근거는 필라델피아 반도체 vs 러셀2000, S&P500 도 하락)·'VIX 수준이 높지 않은 구간', 아침 '미국의 쿠바 공습'(오피니언뉴스·theconnectmoney), 특징주 '15% 안팎으로 상승'(지금 +28.60%)·'강세 종목으로 언급됐습니다', 마감 내일 체크포인트가 본문 반복 → 지수 성격 비교 ❌(`validate.check_index_character`)·수준 판단 ❌(`phrase.level_claim`), 지정학은 주요 매체 1곳 이상(config `news.major_sources`), 이유 속 다른 등락률 삭제·'언급만' 종목 제외, 내일 일정·데이터 없는 체크포인트 줄 삭제·❌
- 01/01 · bdbe57d · 12/16~12/31 한마디 묶음: 수급과 지수의 인과 단정('갈랐습니다'·'받친 모습'), 기간이 다른 누적을 '같은 기간'으로, 반대 방향을 '같습니다'로, 의미 없는 결합('같은 시간에 나타났습니다'), 같은 비교 틀 연속(반도체지수 N배, 프리마켓 방향) → 숫자 고르기·비교를 코드로 옮김(`facts.py` 사실 후보: 기준 시점·기간이 같을 때만, 방향은 부호로), AI 는 후보 하나를 옮기기만, 두 번 어긋나면 코드 문장
- 01/01 · 3069b2b · 출처 목록이 코드 여러 곳에 흩어져 섹션마다 통과가 달랐음(12/15 톱스타뉴스, 12/17 이코노미블록·topstarnews.net, 12/28 톱뉴스, 12/29 소형 매체 두 곳, 12/30 TIKR.com) → `config.yaml` 목록 하나 + `sources/grade.py`, 검색 결과가 모두 `news.allowed` 를 지남. 큰 사건은 종류와 관계없이 주요 매체 1곳 이상
- 01/01 · ac64995 · 특징주 사유가 가격 수준·등락률 되풀이·'강세를 보였다'·단위 없는 수(12/28·12/29·12/30), 같은 종목·기사가 여러 섹션(12/14·12/15·12/28), 재료 줄 등락률 없음(12/14 HMM) → 사유에서 등락 낱말을 뺀 나머지로 판단, 종목은 우선순위 한 섹션에만, 재료는 수집 등락률을 붙임

근본 원인: 기사 내용의 옳고 그름은 코드로 계산할 수 없음. 매체·주제 목록과 숫자 대조로만 거름.

12/24 전의 방어: 제외 매체, 큰 사건 2곳 확인, 종목 수급 대조, 전문가 원문 대조(판정 AI).

왜 다시 났나: 새 매체·새 주제가 계속 나옴. **이번에도 완전히 막지 못한다.**

이번 수정: 종목 등락률·언론사 이름은 코드가 넣고, 근거 기사·등락률이 없거나 ±3% 미만인 강세·약세 종목은 뺌. 도메인 출처·'+5%대'는 실패, PER·PBR 이상값은 수집에서 빼고 글에 있으면 경고(지수·종목 모두), 지금 지수와 반대인 전문가 줄도 경고. 내용의 옳고 그름은 못 막음.

검사: 데이터 ❌ `validate.news_age` / 문장 ❌ `phrase.domain` `phrase.rough_pct` `validate.check_stock_reasons` `validate.stockflow.check` `validate.check_driver_lines` `validate.check_theme_outcome` `validate.check_materials` `validate.check_night_futures` `validate.check_weekly_kr_point` `validate.check_remark_facts` `validate.check_sp_agency` `validate.check_bond_drivers` `validate.check_feature_quality` `validate.check_mover_threshold` `validate.check_fact_sources` `validate.check_experts` `validate.attribution.check` `validate.usnews.check_moves` `validate.check_checkpoint_info` `validate.check_index_character` `validate.check_remark_fact` `phrase.level_claim` / 문장 ⚠️ `text.valuation` `text.valuation.wide` `text.expert_direction` `validate.core_theme_warnings` `validate.person_warnings` `validate.valuation_warnings`

## K. 운영 흐름
발생
- 12/10 · f144b78 · 선물 5분봉이 늦게 와서 반응 값 없음
- 12/13 · 22c0a64 · 주간 수집이 3분을 넘김
- 12/20 · 8eb5718 · 주간 브리핑 미도착(승인 없으면 마감에 취소)
- 12/24 · 4405085 · 10:00 초안 #0e837be3 이 10:30 자동 취소, 시간대 밖 /run 발송 불가(12/23 요청 때 반영 안 됨) (점검에서 더 찾음: 배포 게이트가 `python deploy/autodeploy.py` 로 돌 때 kyungbun 을 찾지 못함, 작업 환경에서 재현; 게이트가 데이터 검사로 바뀐 C·D·E 의 증가를 세지 않음)
- 12/24 · 74421e0 · 16:00 마감에 13:55 선물 시세
- 01/01 · 5d07c09 · 미국 3종 설정이 `auto:` 로 적혀 읽히지 않음 → `auto_publish_on_timeout` 으로 맞추고 테스트로 고정. 마감 예약은 1초만 늦어도 건너뛰던 기본값을 10분으로

근본 원인: 마감 = 취소라는 설계, 시세 시각을 저장만 하고 보지 않음.

12/24 전의 방어: 마감 자동 취소 없음(4405085), 선물 시세 경고 함수(테스트에서만 불려 실제로는 돌지 않았음).

왜 다시 났나: 12/23 요청이 커밋되지 않았는데 확인하는 단계가 없었음.

이번 수정: 마감 자동 취소 없음·시간대 밖 발송 가능을 테스트로 고정. 실시간 시세 전부 30분 검사(16개 사례 점검에서 경고 → 실패, 프리마켓 포함), 글에 적힌 선물 시각 = 시세 시각(코드가 쓴 제목·줄은 실패, 문장을 해석한 것은 프리뷰만 실패·나머지 경고), 휴장 중 원자재에도 '휴장 전 마지막 시세'. 시간대 밖 /run 의 오늘 스냅샷은 빠진 값이 있어도 발송 가능(빠진 값은 관리자 메모). 배포마다 audit. 함께 찾은 문제: 마감 KRX 종가 조회가 인자 이름과 겹쳐 쓰이지 않고 있었음(고침).

검사: 데이터 ❌ `data.stale` `data.stale.premarket` `data.quote_time` / 데이터 ⚠️ `data.no_ts` `snap.price_warnings` `snap.source_warnings` / 문장 ❌ `text.futures_time` / 문장 ⚠️ `text.futures_time.wide`

## L. 빠진 내용
발생
- 12/22 · d02e984 · 미국장 프리뷰에 급락 이유(엔비디아 -5.13%)·금리·달러·16:00 대비 선물·국내 장 연결·다음 날 밤 지표가 모두 없음 (점검에서 더 찾음: 금리만 있고 달러인덱스가 없는 것처럼 섹션 안의 빠진 줄)

근본 원인: 작성기는 자료가 비면 섹션을 말없이 생략함. "원래 없음"과 "수집 실패"를 구분하는 값이 없어 빠진 것을 아무도 모름.

12/24 전의 방어: 프리마켓 재료 줄 누락 검사(`check_us_pre_movers`)와 일정 실패 문구만.

왜 다시 났나: 12/23 에 섹션은 만들었지만 자료를 못 받으면 다시 조용히 사라지는 구조는 그대로였음(이유 기사 검색 오류도 버려짐).

이번 수정: `coverage.py` 에 종류별(8종) 있어야 할 섹션 표. 수집이 섹션마다 받음·실패·해당 없음과 이유를 `snap["coverage"]` 에 남김. 검사: 수집 실패 → 실패, 자료가 있는데 제목·줄이 글에 없음 → 경고, 해당 없음(휴장·0건 등) → 통과, 기록이 없는 예전 스냅샷 → 경고. 일정 실패를 본문이 밝히면 경고만. 섹션 안에서도 지수·금리·달러·환율·선물 줄을 하나씩 봄(금리만 있고 달러인덱스가 없으면 실패), 받은 자료가 뒤에 없어져도 실패.

검사: 데이터 ❌ `coverage.collect` / 데이터 ⚠️ `coverage.said` `coverage.unknown` / 문장 ❌ `validate.check_week_review` `validate.check_week_wrap_numbers` `validate.check_us_failures` `validate.check_us_pre_movers` `validate.check_remark_week` / 문장 ⚠️ `coverage.text`

## 공통: 데이터 검사와 문장 검사 (2026-12-25)
모든 검사는 `kyungbun/checks.py` 등록부에 있고, 등급(❌/⚠️)과 명령 여부는 거기서만 정한다. 종류마다 '검사:' 줄에 id 를 적는다(`tests/test_checks_registry.py` 가 대조).
- **데이터 검사**: 저장된 값·기준값·기준 날짜·시세 시각끼리만 다시 계산. 글에서는 코드가 만든 조각이 글자 그대로 있는지만 본다. ❌, 다시 계산한 값으로 답장 명령.
  저장된 값은 틀렸는데 글은 고쳐 쓴 줄이면 id 뒤에 `.reworded` 가 붙은 ⚠️(명령 없음). 이름도 없으면 발송 전에는 조용하고 audit 의 '저장된 값' 열에만 나온다.
- **문장 검사**: 사람·AI 문장을 해석. 명령은 만들지 않는다. 새로 넣거나 넓힌 것(`….wide` 등)은 ⚠️.
- **⚠️ → ❌ 승격**: audit 가 문장 검사마다 발송본의 [경고, 의심]을 센다. 7거래일 동안 걸렸고 의심 0건이면 '❌로 올려도 됨'으로 알린다. 등급은 관리자가 승인할 때 등록부에서 고친다(자동으로 바꾸지 않음).
- **배포 비교**: 양쪽 배포본에 다 있는 검사 id 끼리만 건수를 비교한다. 새 검사 건수는 알리기만 한다.

## 공통: 숫자의 쓰임 (오탐 막기, 2026-12-24)
숫자 모양만 보고 판단하면 맞는 문장을 ❌ 로 막는다("지난주 EWY +4.10%", "PER 이 1.5배로 뛰었다", "21일 중 13일", "22:30 지표 결과 전까지").
그래서 등락률·배수·거래일 수·시각은 `numuse.py` 한곳에서 앞뒤 말로 쓰임을 먼저 정한다. 그 검사가 보는 쓰임이라고 **확실할 때만** 원래 검사 id 로, 다른 쓰임이면 보지 않고, 모르면 `….wide`(⚠️). 때를 나타내는 말이 섞여 있으면("12/8 아침", "간밤까지 이틀간") 모름으로 본다.
문장을 해석한 결과로는 **수정 명령을 만들지 않는다**.
맞는 문장이 막히면 검사에 예외를 더하지 말고 `numuse` 의 판정을 고친다. 실제 문장 묶음(`tests/fixtures/real_sentences.json`, 판정과 근거 포함)에서 맞는 문장의 ❌ 는 0이어야 한다(`tests/test_real_sentences.py`).
audit 요약 첫 줄의 "오탐 의심"은 발송본에 뜬 ❌ 가운데 저장된 값·달력으로 다시 계산해 틀렸다고 확인되지 않은 것이다. 정말 맞는 글인지는 사람이 본다.

## 남은 위험 (이번에 막지 못한 것)
- **문장 속 틀린 숫자 (A·B·C·D·E·I·J·K)**: 새로 넣거나 넓힌 문장 검사는 ⚠️ 만 띄운다(코드가 만드는 줄의 틀린 값은 데이터 검사가 ❌). ⚠️ 를 보고도 보내면 막지 못한다. 2027-01-01 부터 자동 발송은 위험한 ⚠️(`checks.auto`)가 남으면 보류.
- **사람·AI 가 고쳐 쓴 줄**: 저장된 값이 틀렸어도 글자가 코드 조각과 다르면 `….reworded` ⚠️ 만 나옴. 기사 속 숫자 자리표시자(`{n3.1}`)로 들어온 값은 데이터 검사로 모름. 우리말 일수("열하루 연속")는 `text.kor_run` ⚠️(맞는지는 계산하지 않음, 2027-01-01).
- **두 규칙이 부딪히던 표기 (H) → 해결**: "예상 1.89달러(기사 기준, 나스닥 일정 1.56달러)"는 사용자 지시(12/25)로 "예상 1.89달러(기사 기준)"만 쓴다. 두 값이 다르다는 것은 관리자 경고에만.
  실적 속보(`us_earnings`)의 출처 괄호 "(나스닥 실적 일정)"은 그대로 남아 있음.
- **기사·전문가 내용의 옳고 그름 (J)**: 새 매체·새 주제, 기사 자체의 오류는 코드로 계산할 수 없음 → 경고와 사람 검수.
- **AI 문장의 뜻**: 숫자는 막지만 '올랐다/내렸다' 같은 말이 값의 방향과 어긋나는 경우는 기존 방향 검사로 일부만 잡음. 우리말 수('두 배' 등)는 지시로만 막음(거래일 수는 막음).
- **출처가 모두 틀리거나 빠질 때 (A·D)**: 일봉과 앞선 스냅샷이 둘 다 없으면 등락률이 빈칸으로 나감. 두 출처가 똑같이 틀린 값은 못 잡음.
- **새 말투·내부 문구 (G·H)**: 목록에 없는 표현은 통과. 나오면 `phrases.yaml` 에 어미·유형 단위로 더함.
- **시세 시각이 없는 줄 (K)**: 출처가 시각을 주지 않으면 30분 검사를 못 하고 경고만 함.
- **빠진 줄 가운데 안 보는 것 (L)**: 프리마켓·기사 속 종목·업종은 값이 없으면 줄을 생략하는 것이 정해진 동작이라 검사하지 않음. 급락 이유 기사가 실제로 없으면 숫자만 나가고 관리자 메모.
- **기준값이 우연히 비슷한 날 (A)**: 다른 날 종가라도 맞는 기준값과 0.02 또는 0.05% 안이면 출처 끝자리 차이로 보고 넘어감(등락률 차이도 그만큼 작음. 값이 40보다 작으면 0.05%p 보다 클 수 있음).
- **서머타임 아침 원자재 (A)**: 2027-03-15 부터 07:45 는 뉴욕 18:45 라, 새 거래일 일봉이 없으면 기준일을 정할 수 없어 WTI·금 등락률이 빈칸으로 나감(가격은 나옴). 야후 일봉에 언제 생기는지는 확인 못 함.
- **예전 스냅샷**: 12/24 이전 것은 기준 날짜가 없어 audit 이 앞뒤 스냅샷의 종가로만 대조. 대조할 값이 없으면 세지 못함.
- **이름이 다른 문장에 있는 지수 PER (J)**: "코스피는 저평가 상태다. 12개월 선행 PER은 3.5배"처럼 지수 이름이 앞 문장에만 있으면 경고만 함(지수 범위로 봄, 2027-01-01). 경고가 남으면 자동 발송은 보류.
- **단위 검사가 모르는 이름 (I)**: "국제유가", "WTI가 84.52로", "금값", "천연가스", "달러/원"은 `phrase.usd_unit_name` ⚠️ (2027-01-01). 그 밖의 이름은 못 잡음.
- **옮긴 아침 값 (B)**: 장중·마감 글의 S&P500·나스닥·다우·VIX·"SOX" 표기는 그 줄이나 제목에 '간밤'·'아침'·'미국장' 이 있을 때만 대조해 ⚠️ (2027-01-01).
- **돌려 말한 표현 (E·G)**: "금요일 연말 휴장"·"거래는 이제 하루 남았습니다"·"확인해 두면 좋겠습니다"는 ⚠️ (2027-01-01). 새로 돌려 말한 것은 통과.
