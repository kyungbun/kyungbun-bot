# 오류 정비 상태 표 (fix audit)

- **다음 세션은 이 표만 보고 이어서 한다**: 맨 위 '다음 할 일'부터. 묶음이 끝날 때마다 상태·근거를 고치고 커밋한다.
- 상태: `완료`(코드+테스트 있음) / `부분`(일부만) / `없음`. '완료'는 **모의 테스트 통과** 기준이며, 서버 실제 결과는 배포 뒤 DM 으로 본다.
- 12/16 [F]·12/17 [G]·12/18 [H] 의 요청 원문은 저장소에 없다. 항목 이름은 커밋 메시지·테스트·`docs/verification_log.md` 에서 되살린 것이다.
- 시작 기준: main = staging = `9080d89` (2026-12-29), 테스트 1807개 통과 [실제: 작업 환경 실행].

**다음 할 일: 끝. 배포 뒤 DM(every-recheck-7d·every-replaykinds·every-audit·2027-01-01-fix-*)에서 새로 막힌 정상 발송본이 있는지 보고 규칙을 고친다**

## 1. 앞선 요청

| 항목 | 내용 | 상태 | 근거 (커밋 · 함수 · 테스트) |
|---|---|---|---|
| F1 | '~는 편이 정확' 권유 어미 | 완료 | dba204c · `phrases.yaml` advice · `test_pyeoni_advice_caught` |
| F2 | AI 금지 모드(--no-ai) | 완료 | dba204c · `test_no_ai_blocks_every_claude_request`, `test_expert_relevance_skipped_in_no_ai` |
| F3 | PPI 발표 결과·flashlog | 완료 | f4527aa · `releases.TARGETS` · `test_ppi_is_release_target`, `test_ppi_rows_reach_morning_release_lines` |
| F4 | '앞둔' 일정 검증 | 완료 | f4527aa · `validate.check_ahead_events` · `test_ahead_event_not_in_schedule_fails` |
| F5 | EWY 줄 가격 필수 | 완료 | f4527aa · `test_ewy_line_without_price_fails` |
| F6 | 한마디 원칙(기준 시점·수급 인과) | 완료 | b10ed04 + 1/1 [B] · `facts._same`, `remarks.CAUSE_ANY` · `test_facts.py` |
| F7 | 본문 중복 의심 좁힘 | 완료 | dba204c · `remarks.body_overlap` · `test_body_overlap_only_pure_repeat` |
| F8 | 전환 줄 괄호 | 완료 | dba204c · `closingctx.turn_tail` · `test_turn_line_no_korean_days` |
| F9 | 한국 수출 비발표일 제외 | 완료 | f4527aa · `test_korea_exports_off_schedule_dropped` |
| F10 | 주간 일정 일부 실패 표시 | 완료 | f4527aa · `test_weekly_one_day_failed_shown_not_zero` |
| G1 | EWY 가격 검사(분배금·분할) | 완료 | 1697b0a · `collect.ewy_price_check` · `test_ewy_check_*` 3개 |
| G2 | 큰 사건 기사 2곳 | 완료 | 2027-01-01 [E]3 `usnews.confirm_big_events` |
| G3 | 제외 매체 공통 목록 | 완료 | 1697b0a · `sources.news.excluded_source` · `test_excluded_sources_everywhere` (목록에 빠진 매체는 E1) |
| G4 | 일정 기준 모르면 이름·시각만, PCE 라벨 | 완료 | 1697b0a · `test_pce_rows_labeled_and_unknown_has_no_paren` |
| G5 | '같은 기간' 혼동 | 완료 | b10ed04 · `remarks.same_period_mismatch` · `test_same_period_mismatch` |
| G6 | 기타법인 연속 기록(작은 금액도 이어짐) | 완료 | b10ed04 · `closingctx.other_streak` · `test_other_streak_continues_with_small_amount` |
| H1 | 발표 결과 누락 게이트 | 완료 | 2027-01-01 [D]1 `releases.settle` |
| H2 | 실업수당 수정치·속보 재확인 | 완료 | ee72a5f · `flash.g1_failed` · `test_dol_revised_previous_used`, `test_flash_ok_asks_again_when_g1_failed` |
| H3 | 네 마녀·토요일 새벽·금요일 다음 주 D-N | 완료 | ee72a5f · `econcal.us_quad_witching` · `test_us_quad_witching`, `test_friday_*` |
| H4 | 미국 종가 고정·EWY 거슬러 보기·전문가 줄 | 완료 | ed84bb7 · `collect.pin_us_close` · `test_pin_*`, `test_prev_sent_skips_priceless_morning` |
| H5 | 규칙 문구·틀 반복 | 완료 | ed84bb7 + 1/1 [B] · 같은 틀은 후보에서 뺌 `facts.select` · `test_real_failures.py` B-1218-ratio·B-1230-us_pre |
| H6 | 배포마다 최근 발송본 재검사 | 완료 | ed84bb7 · `recheck` · `test_recheck_lists_only_new_failures`, `test_every_deploy_item_runs_once_per_commit` |
| I1 | 지정학 큰 사건·톱뉴스 제외 | 완료 | f8890dd · `test_J_geopolitics_needs_two_sources`, `test_J_topnews_excluded_source` |
| I2 | 메타 문장 | 완료 | f8890dd · `phrases.yaml` · `test_H_meta_sentences_fail_everywhere` |
| I3 | 체크포인트 정보 | 완료 | 2027-01-01 [B]·[C] |
| I4 | 기타법인(추정) 자동 | 완료 | f8890dd · `writer.fix_other_estimate` · `test_C_other_estimate_fixed_automatically` |
| I5 | 일정 섹션 | 완료 | 2027-01-01 [C]3 `tidy.run` |
| I6 | 괄호 | 완료 | f8890dd · `writer.fix_parens` · `test_I_parens_fixed_and_checked` |
| I7 | 특징주 중복·가격 이유 | 완료 | 2027-01-01 [F]3 `tidy.stock_once`·`slots.resolve` |
| J1 | 일정 실패='확인 못 함'·'미국 정규장 개장' | 완료 | 7900aff · `test_E_nasdaq_timeout_is_unconfirmed_not_empty`, `test_E_open_line_named` |
| J2 | 지수 성격 | 완료 | 7900aff + 1/1 [B] · 후보 생성 때 성격 고정, 이름 없는 성격 비교 ❌ · `test_index_character_labels` |
| J3 | 지정학 주요 매체 | 완료 | 2027-01-01 [E]3 `usnews.confirm_big_events` |
| J4 | 금리 bp 기준 | 완료 | 7900aff · `basis.rebase_live` · `test_A_rate_bp_from_raw_value` (모든 브리핑 표기는 G3) |
| J5 | 숫자 뒤 조사 | 완료 | 2027-01-01 [G]6 `josa.UNIT` |
| J6 | 특징주 이유(등락률·언급만) | 완료 | 2027-01-01 [F]1·2 `writer.move_only` |
| J7 | 마감 내일 체크포인트 | 완료 | 7900aff · `test_J_closing_checkpoint_needs_tomorrow_info` |

## 2. 이번 요청 (2027-01-01 대규모 정비)

| 항목 | 내용 | 상태 | 근거·남은 것 |
|---|---|---|---|
| B1 | 사실 후보(FactCandidate) 계산·생성 단계 검증 | 완료 | `facts.candidates`·`_same`·`relation`·`CHARACTER` · `test_different_base_never_compared`, `test_index_character_labels`, `test_other_corp_always_labeled` |
| B2 | 후보 거르기(본문·최근 5개·전날 같은 시간대) | 완료 | `facts.select`·`remarks.FRAMES` · `test_filters`, `test_replay_looks_only_at_earlier_posts` |
| B3 | AI 는 후보 id 를 골라 1~2문장 | 완료 | `slots.prompt`(cands)·`facts.listing` · `test_ai_picks_an_id` |
| B4 | 한마디 검증 → 재작성 1회 → 템플릿 문장 | 완료 | `writer.remark_problems`·`facts.problems`·`validate.check_remark_fact` · `test_two_failures_fall_back_to_code_sentence` |
| B5 | 작성 규칙 9 다시 쓰기(예시 없이) | 완료 | `writer.RULES[9]` · `test_rule9_has_no_quoted_examples` |
| B6 | 실제 문제 문장 고정 자료 테스트 | 완료 | `tests/fixtures/real_failures.yaml` · `tests/test_real_failures.py` (12/18·12/30 정상 문장은 원문이 없어 같은 유형 [임의]) |
| C1 | 첫 문장(숫자·앞둔 일정·전망 꼬리) | 완료 | `writer.headline_problems`(전망 꼬리·'앞둔' 일정, 재작성 1회 → 코드 인사말) · `test_bad_headline_twice_becomes_code_greeting`, C-1215·C-1216 |
| C2 | 체크포인트 줄마다 앞으로의 항목 | 완료 | `tidy.forward_point`·`tidy.run` (삭제, 빈 섹션 생략) · C-1214·C-1228-morning·C-1229 |
| C3 | 섹션 제목–내용, '다가오는 일정' | 완료 | `tidy.is_schedule_row`, 제목 자동 '다가오는 일정' · `test_schedule_title_when_all_rows_are_other_days`, C-1228-closing |
| C4 | 같은 사실 세 번째부터 삭제 | 완료 | `tidy.third_times`(뒤쪽 문장 삭제)·`tidy.stale`(한마디 후보에서 뺌) · `tests/test_tidy.py` |
| D1 | 예정 발표 장부, '확인 못 함'은 관리자에게만 | 완료 | `releases.settle`(장부 `release_ledger`)·`ledger_gaps`·`validate.earlier_today_and_yesterday` · `tests/test_release_ledger.py` |
| D2 | 결과 출처 순서·나스닥 건너뛰기 | 완료 | `releases.backup_fill`(나스닥→ForexFactory→공식→기사 2곳), `econcal._skip_check`(반복 시간 초과 건너뛰기) · `test_nasdaq_skipped_after_repeated_timeouts` |
| D3 | 실적 같은 출처·ECB 금리 각각 | 완료 | `earnings_line`('일정 때 예상')·`_labels`(ECB 예금금리·기준금리) · `test_1215_e.py`, `test_1218_morning_claims_and_ecb_results` |
| D4 | 이전 값 '(수정)' 자동 | 완료 | `releases.mark_revised`·`last_actuals`, 속보도 같은 `is_revised` · `test_revised_previous` |
| D5 | 12/15·17·18·31 회귀 테스트 | 완료 | `test_every_scheduled_release_is_settled` (12/15·12/16·12/18·12/31 일정 [실제], 일부 값 [임의]) |
| E1 | 출처 등급 목록 하나(config) | 완료 | `config.yaml` news.major_sources·excluded_sources, `sources/grade.py` · `test_only_one_list`, 매체 확인 근거는 verification_log [E] |
| E2 | 모든 섹션 같은 목록 | 완료 | `news.allowed`(모든 검색 결과)·`relevance.why_unrelated`·`releases.news_texts`·`flash.articles_for`·`check_night_futures`(본문 인용) · `tests/test_source_grade.py` |
| E3 | 큰 사건 = 2곳 + 주요 1곳 | 완료 | `usnews.confirm_big_events`(모든 큰 사건 2곳+주요 1곳, 주간·미국 채널·관심주 사유도) · E-1217-deal·E-1229-cuba·E-deal-small |
| E4 | 야간선물 수치 인용 금지 | 완료 | `news.NIGHT_FUTURES`(기사째 수집 제외)·`tidy.run`(줄 삭제)·`check_night_futures`(국내·미국 ❌) · E-1215-night |
| F1 | 사유 인정 기준(원인만) | 완료 | `writer.move_only`·`NO_UNIT`·`feature_line_problem`('등락만') · F-move-only·F-1229-mention·F-1228-price·F-1230-unit |
| F2 | 사유 문장 안 등락률 삭제 | 완료 | `writer.fix_reason_pcts`(같은 값도 삭제, '운임 3.20% 상승' 같은 원인 숫자는 둠) · F-1229-hd·F-same-pct·F-ok-cause-pct |
| F3 | 같은 종목·기사 한 섹션에만 | 완료 | `tidy.stock_once`(테마의 결말 > 아침 신호 > 특징주·강세·약세 > 재료 > 대형주)·`slots.resolve`(같은 기사 번호)·`check_same_article` · `tests/test_stock_once.py` |
| F4 | 재료 문장 종목 등락률 | 완료 | `slots.with_pcts`(값을 붙이고, 모르거나 방향이 반대면 그 줄 삭제) · F-1214-hmm·F-hmm-unknown·F-hmm-opposite |
| G1 | EWY 마지막 가격 발송본까지·분배금 근거 | 완료 | ed84bb7 · `collect._prev_sent_ewy` · `test_ewy_two_sessions_back_explained_by_distribution` |
| G2 | preview 기준가 고정 | 완료 | ed84bb7 · `collect.pin_us_close` · `test_pin_us_close_uses_daily_bars` |
| G3 | 금리 변동폭 기준 통일·표기 | 완료 | 변동폭 계산은 `basis.rebase_live`·`set_change` 한곳, 표기는 `writer._fmt_row`(모든 브리핑) 하나: 기준 날짜를 모르면 수준만 · `text.rate_base`(⚠️) · G-1229-rate, `test_ten_year_in_bp` |
| G4 | 연속 기록 한 함수·(추정) 자동 | 완료 | `streaks.records`(LOOKBACK 60거래일) · `writer.fix_other_estimate` |
| G5 | 강한 업종은 오른 업종만 | 완료 | `writer.sector_lines`(미국장 마감·미국 주간) · `text.sector_strong`(⚠️) · G-0101-sector, `test_blog_still_reads_sections` |
| G6 | 숫자 뒤 조사(단위 포함) | 완료 | `josa.UNIT`(원·억·조·달러·bp·포인트·거래일 등 단위 뒤도) · G-1229-josa1·2, G-josa-won |
| G7 | 괄호 정리 | 완료 | f8890dd · `writer.fix_parens` · `test_I_parens_fixed_and_checked` |
| H1 | 네 마녀 일정 + 마감시황 한 줄 | 완료 | `econcal.us_quad_witching` → 마감 `collect.tonight_us` 한 줄 · `test_quad_witching_in_closing_preview` |
| H2 | 자정 넘는 시각·다른 날 일정 날짜 | 완료 | `collect.morning_events`(아침 새벽 시각 '내일(목) 04:00', 마감은 전부 날짜)·`text.undated_time`(⚠️) · `test_overnight_item_is_dated`, H-1230-undated |
| H3 | 폐장일·새해 첫 거래일 표기 | 완료 | `econcal.year_edge`·`year_edges`(일정)·`collect.trading_days_sentence`·`tidy.year_edge_word` · `test_year_edges`, `test_year_edge_sentences`, H-1230-last |
| H4 | 금요일 다음 주 D-N | 완료 | ee72a5f · `test_friday_close_has_next_week_upcoming` |
| H5 | 일정 실패와 0건 구분·'미국 정규장 개장' | 완료 | 7900aff · J1 참고 |
| H6 | 예상=이전·시각 차이·부등호 | 완료 | 예상=이전 `_econ_item`, 시각 차이 `cross_check_times`, 부등호 `econcal._clean`(모든 출처) · `test_less_than_sign_removed_everywhere` |
| H7 | 값이 바뀐 지표 원본 행 조회 기록 | 완료 | 한국 수출은 12/16 나스닥 원본 행 조회로 93.9%가 맞음(verification_log 12/16 F-9). 앞으로는 `collect.changed_previous` 가 바뀐 값·원본 행을 관리자 경고로 · `test_changed_previous_is_reported`. 1/1 재조회는 나스닥 ReadTimeout 으로 확인 못 함 |
| I1 | 출처 1곳 속보 승인 재확인 | 완료 | ee72a5f · `test_flash_ok_asks_again_when_g1_failed` |
| I2 | 속보 '(수정)' 같은 함수 | 완료 | `flash.mark_revised` → `releases.is_revised`·`last_actuals` (D4 와 같은 함수) · `test_revised_previous` |
| I3 | 노동부 주간 대조 유지·테스트 | 완료 | `flash.dol_source`(week ending ≠ 직전 토요일이면 버림) · `tests/test_flash_week.py` 3건 |
| J1 | tests/fixtures/real_failures.yaml | 완료 | `tests/fixtures/real_failures.yaml`(통과 기대 포함), 데이터가 필요한 사례는 맡은 테스트 이름을 적고 있는지 검사 · `tests/test_real_failures.py` |
| J2 | 배포마다 재검사 + 종류별 --no-ai 재현 | 완료 | `every-recheck-7d`·`every-replaykinds`(`kyungbun/replaykinds.py`) · `test_replaykinds_uses_latest_snapshot_without_ai`, `test_every_deploy_items_are_allowed` |
| J3 | 주간 오류 통계 DM | 완료 | `kyungbun/weekstats.py`, 일요일 정기 주간 브리핑 뒤 관리자 DM(`bot._produce`), `Draft.seen_checks` · `test_weekstats_counts_by_type` |
| J4 | CLAUDE.md '오류 유형별 원칙' | 완료 | CLAUDE.md '오류 유형별 원칙' |
