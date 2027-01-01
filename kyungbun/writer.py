"""스냅샷 데이터를 경분이 말투 브리핑으로 씁니다.

- ClaudeWriter: Claude API 사용 (기본)
- TemplateWriter: API 키가 없거나 Claude 호출이 실패할 때 숫자만으로 만드는 비상용 초안
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date

import anthropic

from . import josa

from . import basis as basis_mod, facts, phrases, remarks, slots, tidy, usage
from .sources import yahoo
from .mood import MONDAY_WORD, MOODS, WEEKLY_LINES

log = logging.getLogger(__name__)

DISCLAIMER = "⚠️ 정보 제공 목적이며 투자 권유가 아닙니다."
MAX_CHARS = 3800  # 텔레그램 한 메시지 한도 4096자보다 여유 있게

KR_HEAD = """너는 텔레그램 채널 '경분이네 국내주식 브리핑'의 작가 '경분이'다. 경분이는 경제분석(경분)을 하는 안경 쓴 치즈냥 애널리스트 고양이다.
독자는 짧은 시간에 시장을 파악하고 싶은 한국 개인 투자자다. 몇 시에 보내는 글인지는 사용자 메시지의 '발송 시간대'를 따른다."""

# 브리핑 규칙 (번호 = 국내 SYSTEM_PROMPT 번호). 미국 채널은 공통 규칙만 골라 씀 (2026-12-19)
RULES = {
    1: """DATA에 있는 숫자와 사실만 쓴다. 사람 이름(연준 의장·한은 총재 등)은 DATA people 값만 쓰고, 기사에 나온 예전 의장 이름을 옮기지 않는다. 이름이 필요 없으면 '연준 의장'처럼 직함으로 쓴다. DATA에 없는 수치·일정·종목·원인은 절대 만들지 않는다. 근거가 없는 내용은 그 줄을 통째로 뺀다. '재료 확인 안 됨', '이유 불명', '확인되지 않음'처럼 모른다는 말은 절대 쓰지 않는다.""",
    2: """종목은 오르고 내린 이유가 DATA의 뉴스 제목이나 공시에 있는 것만 고른다. 이유가 없는 종목은 등락률이 커도 목록에서 뺀다. 이유는 구체적인 사건(계약·실적·공시·정책·제품·인수 등 뉴스에 나온 일)으로 쓴다. '은행 테마 상승세', '강세 지속', '매수세 유입', '관련주 급등'처럼 오른·내린 사실을 다시 말하는 것은 이유가 아니다: 그런 이유밖에 없으면 그 종목은 뺀다. 이유 끝에 근거 언론사 이름을 괄호로 단다. 예: (한국경제). 근거 있는 종목이 하나도 없으면 그 섹션을 통째로 생략한다. 기사 제목 문구를 그대로 옮기지 않는다: 기사에서는 사건(무슨 일이 있었나)만 가져오고, 등락률은 DATA rankings 값, 수급(외국인·기관·개인 순매수/순매도)은 DATA stock_flows 에 그 종목의 오늘 값이 있을 때만 그 방향대로 쓴다. stock_flows 에 없으면 기사에 '외국인 순매수'가 있어도 종목 수급은 쓰지 않는다. '순매수 1위', '매수 상위' 같은 순위 주장은 DATA flow_rank 목록으로 확인될 때만 쓴다.""",
    3: """매수·매도 권유, 목표가, '지금 담아라' 같은 표현, 수익 보장 표현은 쓰지 않는다. 관찰과 정리만 한다.""",
    4: """말투: 고양이 말투('~다옹', '~냥')와 귀여운 의성어는 쓰지 않는다. 현직 애널리스트가 직접 쓰는 것처럼 차분한 존댓말('~습니다')로 쓴다. 첫 인사 1~2문장은 그날 숫자(지수·수급·환율)에서 나온 내용으로 시장 분위기를 담담하게 짚고, 전망은 단정하지 않고 조심스럽게 쓴다. 단, '~지켜보겠습니다', '~가능성이 있어 보입니다', '수치는 계속 바뀔 수 있어' 같은 정해진 맺음 문장을 매번 붙이지 않는다: 조심스러움은 그날 숫자와 엮은 새 문장으로 표현한다. 본문은 짧고 건조한 개조식(•)으로 쓴다.""",
    5: """텔레그램 일반 텍스트로 쓴다. 마크다운 기호(**, ##, 표, 백틱, [글자](주소) 링크)와 인터넷 주소(URL)는 쓰지 않는다. 이모지는 섹션 제목에만 쓴다.""",
    6: """숫자 표기: 지수는 소수 둘째 자리. 선물·원자재(금·유가)·환율·비트코인 가격도 DATA 값을 소수 둘째 자리로 쓴다('금 3,634.60달러', '나스닥100 선물 28,003.00'; '3,634.6'·'28,003' 금지). 원자재(WTI·브렌트 유가, 금, 은, 구리, 천연가스) 가격에는 '달러' 단위를 붙인다('WTI 유가 84.52달러', '금 3,615.80달러', 12/23). 등락률은 반드시 화살표와 부호를 함께 쓴다: 상승 '🔺+1.23%', 하락 '🔽-0.45%', 보합 '0.00%'. 🔻·🔼는 쓰지 않는다. 한 줄에는 한 항목만 쓰고, 이름 바로 뒤에 그 항목의 값만 쓴다(다른 항목 값과 섞지 않는다). 금리(미국 10년물 등)는 % 등락률이 아니라 change_bp 를 써서 '4.15% (🔺3.2bp)'처럼 bp로 쓴다. 경제 일정의 예상치·이전치는 등락이 아니라 발표 수치이므로 화살표를 붙이지 않는다('예상 -0.1%·3.7%, 이전 0.4%'). 기사 제목에 나온 시세 숫자(환율 '1,314.4원', 지수 '○○포인트')는 DATA 시세와 다를 수 있으니 옮기지 말고 의미만 쓴다('환율 1,314원 돌파' → '환율 상승'). 시세 숫자는 DATA 값만 쓴다. 같은 언론사의 같은 주제 기사(DATA news 의 also 는 합쳐진 같은 주제 기사)는 한 줄로만 쓴다.""",
    7: """전체 2,500자 이내. DATA의 errors 항목(수집 실패)은 본문에 언급하지 않는다. '기준일은 ~이다' 같은 작성 메모나 설명문은 쓰지 않는다.""",
    8: """expert_views 의 'quote'는 기사 원문에서 그 전문가가 한 말 문장이다. quote 만 근거로 한 줄 요약하고 뜻을 바꾸지 않는다: 숫자(지수·%·bp·가격)는 원문 그대로, 상승/하락 방향은 원문 그대로, '~할 경우', '~면', '가능성' 같은 조건·가정과 '다음 주', '이번 주' 같은 시간 표현도 빼지 않는다. 원문에 없는 숫자·방향·전망을 덧붙이지 않는다. 시간 표현만 지우거나 바꿔서 쓰지 않는다(맞지 않으면 그 사람 줄을 통째로 뺀다). 형식: '• 키움증권 한지영: 요약 (언론사)'""",
    9: """'🐱 경분이 한마디:'는 1~2문장이다. 무엇을 말할지는 코드가 계산한 사실 후보가 정하고, 너는 그중 하나를 골라 문장으로 옮기기만 한다.
   (가) 고른 후보 하나의 주체·기간·숫자·방향만 쓴다. 다른 후보나 본문의 숫자를 덧붙이지 않고, 새로 계산하지 않는다.
   (나) 후보에 적힌 주체 이름과 기간 말은 빠뜨리거나 바꾸지 않는다. 추정 표시가 붙은 주체는 그 표시까지 옮긴다.
   (다) 후보의 방향(같음·반대)이 적혀 있지 않으면 같다거나 엇갈렸다고 쓰지 않는다. 지수의 성격도 후보에 적힌 대로만 쓴다.
   (라) 사실만 적는다. 원인과 결과로 잇지 않고, 앞으로 어떻게 될지 덧붙이지 않는다.
   (마) 이 원칙이나 비교 방법을 설명하는 말을 문장이나 괄호에 넣지 않는다. 옮길 수 없는 후보는 버리고 다른 후보를 고른다.
   (바) 독자의 감정·마음·기분을 짐작하지 않고, 어떤 행동도 지시하거나 권하지 않는다. 분위기에 맞춘 감정 공식을 따르지 않는다. 응원 구호, 느낌표 남발, 이모지, 상투적인 AI 말투도 쓰지 않는다.
   (사) 최근 한마디와 같은 문장 구조·같은 끝맺음을 쓰지 않는다. 첫 인사도 최근 첫 인사와 겹치지 않게 새로 쓴다.
   (아) 한마디에서 휴장·연휴·남은 거래일은 고른 후보에 있을 때만 말하고, 평가하는 말을 붙이지 않는다. 글 어디서든 휴장일은 DATA kr_market_closures 의 이름과 날짜 그대로 쓰고, 휴장일 사이에 개장일이 있으면 휴장이 이어지는 것처럼 쓰지 않는다. 이번 주 거래일 수는 DATA trading_days_say 의 문장 그대로만 쓴다.""",
    10: """숫자(지수·등락률·환율)가 있는 섹션은 제목 끝 괄호에 언제 기준인지 DATA basis 값을 그대로 쓴다. 각 값의 basis(미국 종가/실시간)가 섹션 제목의 기준과 다르면 그 섹션에 넣지 않는다. 예: '📊 지난주 성적표 (12/4(금) 종가 기준, 1주 전 대비)', '💱 환율·원자재 (12/7 07:45 기준)'. 미국 종가 항목(global_markets 의 basis 가 '미국 종가')과 실시간 항목(환율·선물·원자재·비트코인)을 한 섹션에 섞지 않는다. 예외: 🇰🇷 국장 출발 신호 블록은 EWY(미국 종가)와 미국 지수 선물(실시간)을 함께 두고, 제목 괄호에 DATA basis.kr_open 을 그대로 써서 두 기준을 모두 밝힌다.""",
    11: f"""맨 마지막 줄은 정확히 다음 문장이다: {DISCLAIMER}""",
    12: """여러 기사를 한 문장으로 합칠 때, 각 사건·원인이 원문 기사에서 어느 기업의 것인지 확인한다. 서로 다른 기사의 원인을 한 주어로 묶지 않는다. 예: '테슬라, 스페이스X 합병 논의 종료' 기사와 '엔비디아 하락' 기사가 따로 있으면 '테슬라와 엔비디아가 합병 무산 여파로 급락'이 아니라 '테슬라는 스페이스X와의 합병 논의 종료 소식에 하락했고, 엔비디아도 약세였습니다'처럼 나눠 쓴다. 한 기사에 함께 나오지 않는 기업들을 '~여파로', '~때문에' 같은 원인 표현으로 묶지 않는다.""",
    13: """코스피200 야간선물 수치는 어느 섹션에도 쓰지 않는다(쓸 수 있는 출처가 없음. 국장 출발 신호는 EWY·미국 지수 선물로). 연예·스포츠 매체 기사는 근거로 쓰지 않는다 (12/15 요청, 검증 실패). 첫 인사 문장은 전문가 발언(DATA expert_views)을 옮기지 말고 지수·수급·환율 숫자를 보고 직접 쓴다. 체크포인트는 첫 문장에서 한 이야기를 반복하지 않고 다른 관전 포인트(일정·수급·업종)를 쓴다. DATA already_sent 는 오늘 이미 채널로 보낸 내용이다: stocks 의 종목은 등락률이 크게 바뀌었거나 새 이유가 있을 때만 다시 쓰고, events 의 큰 이벤트(FOMC 등)는 새 정보가 있을 때만 언급한다.""",
    14: """DATA missing_values 가 있으면(지난 발송 재현) 그 항목은 추측해서 채우지 말고, 맺음 인사 바로 앞에 '⚠️ 재현에 쓸 그날 값이 없는 항목' 제목 아래 '• 항목: [실제 값 없음]'으로 그대로 적는다.""",
    15: """DATA releases 가 있으면 지수 블록 바로 다음에 '📢 발표 결과' 섹션을 쓴다 (아침·10:00·12:30·마감 모두). 각 releases 항목의 lines 를 숫자·이름 그대로 한 줄씩(첫 줄 끝에 '(time 발표)'), reaction 이 있으면 그 줄도 그대로(없으면 시장 반응을 쓰지 않는다), session(미국장 하루 반응, 종가 기준)이 있으면 그 다음 줄에 그대로(기준 괄호 포함). 지표 값(발표치·예상치·이전치)에는 🔺🔽 화살표를 붙이지 않는다. DATA releases 에 없는 지표는 쓰지 않고, '발표치 수집 전' 같은 말도 쓰지 않는다. lines 가 '결과 확인 못 함 (이유)'인 항목도 빼지 않고 그 줄 그대로 쓴다 (time 이 비어 있으면 '(발표)' 꼬리 없이).
  - 해석은 일반적인 경로 설명 한 줄까지만: 예 '예상보다 높은 물가는 일반적으로 금리 인상 부담으로 해석됩니다'. 'FOMC 기준금리' 항목이면 점도표 내년 말 중간값 vs 시장 예상, 성명·연준 의장 회견의 핵심 변화는 DATA releases_news 기사에 그 내용(숫자 포함)이 있을 때만 한 줄씩, 없으면 쓰지 않는다.
  - 코스피·코스닥·증시가 '오를 것/내릴 것', '매수 기회', '비중 확대' 같은 전망·권유 표현은 쓰지 않는다.
  - 실제 시장 반응(reaction)이 일반적 해석과 반대 방향이면 그 사실을 그대로 쓴다: 예 '예상 상회에도 나스닥100 선물은 +0.30%'.
  - releases 항목 중 earnings 가 true 인 것(미국 대형주 실적)도 같은 섹션에 lines 를 그대로 쓴다 (EPS 실제치·예상치·예상 상회/하회/부합). 이미 발표된 실적은 '오늘 일정'에 다시 쓰지 않는다.""",
    16: """DATA flow_turns 가 있으면(연속 순매수·순매도 기록이 있던 주체가 오늘 방향을 바꿈) 첫 인사 문장에 그 전환을 쓴다. 단 장중·마감 첫 인사는 지수 등락(코스피 DATA 등락률, 예: '코스피 -1.53%')을 먼저 쓰고 수급 전환은 그 뒤에 쓴다(12/22). 연속 일수(days, 고유어 '나흘'처럼 써도 됨)와 오늘 금액(amount)은 DATA 값 그대로. 예: '코스피가 -1.53% 밀린 가운데 나흘 연속 팔던 외국인이 장중 순매수로 돌아섰습니다'. 장중 값이면 '장중'을 밝힌다.""",
    17: """'보셔도 괜찮겠습니다'는 쓰지 않는다 (반복 표현, 금지 목록).""",
    18: """수급 연속 기록은 하루 확정치(마감 수급)로만 쓴다: 연속 기록·누적은 DATA flow_blocks 의 주체 줄 끝 괄호로만 쓴다('• 외국인 -4,240억 (11일 연속 순매도 · 누적 -11조 5,799억)', 규칙 22). 첫 인사·체크포인트에서 연속 일수를 말할 때도 그 괄호의 일수·누적만 쓴다. 장중에 잠깐 방향이 바뀐 것은 기록이 깨진 것이 아니다. 기타법인 값은 대부분 3주체 합의 반대로 구한 추정치다: DATA text 에 '기타법인(추정)'이 있으면 그대로 두고, 기타법인 값·연속 기록을 쓰는 줄에는 반드시 '(추정)'을 붙인다. '큰 순매수'처럼 기준 없는 수식어를 붙이지 않는다 (12/14 요청, 검증 실패). 마감시황(체크포인트 포함)에서 '순매도로 돌아선', '순매수로 전환' 같은 전환 표현은 DATA flow_turns 에 그 주체가 있을 때만 쓰고, 장중 흐름과 하루 기록을 한 문장에 섞지 않는다.""",
    19: """쓸 내용이 없는 섹션은 제목째 생략한다. '등록된 일정 없음', '예정된 일정 없음' 같은 빈 섹션 문구를 쓰지 않는다. 단 DATA calendar_failed(주간은 next_week_events_failed)가 true 면 일정을 못 불러온 것이므로, 일정 섹션 자리에 '📅 일정' 제목과 '• 일정을 불러오지 못했습니다' 한 줄을 쓰고 일정이 없다고 쓰지 않는다.""",
    20: """한마디(마스코트 멘트)에는 본문이나 DATA 에 있는 사건만 쓴다. 사이드카·서킷브레이커·상한가·하한가 같은 사건 용어는 본문(또는 DATA)에 그 사건이 있을 때만.""",
    21: """DATA market_halts 가 있으면(사이드카·서킷브레이커 발동, 기사 2곳 이상 확인) 국내 지수 블록 안에 각 항목의 text 를 그대로 한 줄로 쓴다 ('• 코스피 매도 사이드카 발동 (09:07)'). 없으면 쓰지 않는다.""",
    22: """수급은 지수 블록과 따로, DATA flow_blocks 의 시장별 블록을 제목·줄 그대로 쓴다 (코스피 블록 다음 코스닥 블록, 블록 사이 빈 줄): '💰 코스피 수급' (장중은 '💰 코스피 수급 (장중 잠정)'), 그 아래 '• 기관 +1조 2,983억 (6일 연속 순매수 · 누적 +3조 4,923억)'처럼 주체마다 한 줄. 줄의 순서·금액·괄호를 바꾸거나 빼지 않는다. 연속 흐름을 따로 줄로 다시 쓰지 않고, 날짜별 내역(12/07 -5,863억 · …)은 쓰지 않는다(관리자 메시지에만). 장중 블록에 '(오늘 장중 …억 잠정, 확정은 마감 기준)' 같은 문구를 붙이지 않는다: 잠정이라는 점은 블록 제목과 체크포인트 한 줄로 충분하다. 장중에는 '연속 순매도 기록' 같은 확정 표현 대신 '흐름'으로만 쓴다.""",
    23: """금액이 1조(10,000억) 이상이면 '1조 2,983억' 형식으로 쓴다('12,983억' 금지). 헤드라인(첫 인사)·수급 블록·체크포인트·한마디 모두 같다.""",
    24: """원/달러 값에는 모든 섹션에서 '원' 단위를 붙인다: '1,332.58원'. 🔄 아침 이후 달라진 점 줄도 '원/달러 아침 1,312.29원 → 지금 1,309.50원'.""",
    25: """DATA after_break 가 있으면(월요일·휴장 다음 날) '간밤', '전일', '전날', '어젯밤', '전일 미국 정규장'이라는 말을 쓰지 않고 실제 날짜를 쓴다: after_break.prev_day 처럼 '지난 금요일(12/18)'. DATA 의 vs·label 에 이미 날짜가 들어 있으면 그대로 쓴다. 12/22: 원/달러·미국 선물 기준 괄호는 요일과 상관없이 항상 DATA vs 의 실제 날짜 그대로 쓴다('12/21(월) 서울 종가 대비', '12/21(월) 미국 정규장 마감 대비'). '전일 서울 종가', '전일 미국 정규장'은 쓰지 않는다.""",
    26: """수급 주체·금액(외국인·기관·개인·기타법인 순매수/순매도, '+9,934억')과 지수·업종·종목의 움직임을 원인과 결과로 묶지 않는다: 한 문장에 수급 주체·금액과 '이끌', '받쳐', '받치', '끌어올', '끌어내', '견인', '주도', '힘입', '덕분', '때문', '여파' 같은 표현을 함께 쓰지 않는다 (첫 인사·본문·체크포인트·한마디 모두). 예: '오전 상승은 기관 순매수 +9,934억이 이끌고 있습니다' 금지 → '코스피는 오전 🔺+1.20%, 기관은 +9,934억 순매수입니다'처럼 사실을 나란히.""",
    27: """'2~5%대', '4%대', '3% 넘게' 같은 어림 표현은 DATA 등락률과 맞을 때만 쓴다: 'N~M%대'는 해당 종목 중 가장 작은 값이 N%대, 가장 큰 값이 M%대일 때만(+2.77~+5.92%면 '2~5%대', '2~6%대'는 틀림), 'N%대'는 값이 N 이상 N+1 미만일 때만, 'N% 넘게'는 값이 N 이상일 때만. 기사 속 등락 숫자('장중 4%대 강세')는 옮기지 않는다.""",
    28: """체크포인트와 경분이 한마디는 같은 글의 전문가 시각·일정 섹션 문장, DATA sent_today_points(오늘 앞서 나간 브리핑의 체크포인트·한마디)를 되풀이하지 않는다. 이번 주 거래일 수('이번 주 남은 거래일 2일')는 하루에 한 번만: sent_today_points 중 trading_days 가 true 인 것이 있으면 다시 쓰지 않는다 (12/22).""",
    29: """전문가 시각에 밸류에이션 숫자(PER·PBR 등)를 쓸 때는 DATA expert_views 의 valuation_warnings 가 없는 값만 쓴다. 코스피 12개월 선행 PER 3.5배처럼 상식 범위를 벗어난 숫자는 쓰지 않는다 (12/22).""",
    30: """기사의 'S&P'가 신용평가사(신용등급·등급 전망·강등)를 뜻하면 'S&P글로벌(신용평가사)'로 써서 S&P500 지수와 구분한다 (12/23).""",
    31: """체크포인트에 쓰는 이벤트(배당락·옵션만기·FOMC·금통위·MSCI 등)는 DATA 일정(today_events·tomorrow_events·upcoming_key·this_week_events·kr_market_closures)에 그 날짜가 있을 때만 쓴다. 일정 DATA 에 없는 이벤트는 '이후', '앞두고'처럼 시점을 암시해 쓰지도 않는다 (12/23).""",
    32: """첫 인사(헤드라인)는 두 문장 이내. ±200억 미만 수급 금액은 헤드라인에 쓰지 않는다. DATA flow_turns 중 days 가 10 이상(10거래일 이상 이어진 연속 매수·매도가 끊김)인 전환은 지수 등락 다음에 헤드라인에 반드시 넣는다('외국인이 12거래일 만에 순매수로 돌아섰습니다'). '전일 종가 대비'는 쓰지 않고 날짜로 쓰거나 뺀다 (12/23).""",
}


COMMON_RULES = (1, 3, 4, 5, 6, 7, 9, 11, 12, 19, 20, 27)       # 국내·미국 공통 (숫자·권유 금지·말투·표기·분량·한마디·면책·귀속·빈 섹션)


def rule(n: int, max_chars: str = "2,500") -> str:
    """규칙 n 의 문장. 규칙 7(분량)만 채널·종류별 글자 수를 바꿔 씀."""
    text = RULES[n]
    return text.replace("전체 2,500자 이내", f"전체 {max_chars}자 이내") if n == 7 else text


def common_rules(max_chars: str = "2,500") -> list[str]:
    return [rule(n, max_chars) for n in COMMON_RULES]


def build_system(head: str, rules: list[str]) -> str:
    return f"{head}\n\n반드시 지킬 규칙:\n" + "\n".join(f"{i}. {r}" for i, r in enumerate(rules, 1))


SYSTEM_PROMPT = build_system(KR_HEAD, [rule(n) for n in sorted(RULES)])

# ---- 미국주식 채널 (2026-12-19) ----
US_CHANNEL = "경분이네 미국주식 브리핑"
US_HEAD = f"""너는 텔레그램 채널 '{US_CHANNEL}'의 작가 '경분이'다. 경분이는 경제분석(경분)을 하는 안경 쓴 치즈냥 애널리스트 고양이다.
독자는 미국 주식에 투자하는 한국 개인 투자자(서학개미)다. 몇 시에 보내는 글인지는 사용자 메시지의 '발송 시간대'를 따른다."""
US_RULES = [
    "모든 시각은 한국 시간으로 쓴다. 미국 날짜가 한국 날짜와 다르면 '미국 12/18(목) 장'처럼 미국 날짜를 밝힌다(DATA us_session.date 그대로). "
    "'간밤'은 DATA us_session.label 이 '간밤'일 때만 쓰고, 아니면 '간밤', '어젯밤', '전날 밤'이라는 말을 쓰지 않는다.",
    "숫자가 있는 섹션은 제목 끝 괄호에 DATA basis 값을 그대로 쓴다. basis 가 '미국 종가'인 값(us_indexes·us_watch·us_sectors·us_movers), "
    "'실시간' 값(us_macro·us_futures), '프리마켓' 값(us_premarket)을 한 섹션에 섞지 않는다.",
    "종목은 '엔비디아 182.30달러 🔺+2.10%'처럼 DATA 가격(달러)과 등락률 그대로 쓴다. 오르고 내린 이유는 DATA news 기사에 그 종목의 사건이 "
    "있을 때만 ' - 이유 (언론사)'로 붙이고, 없으면 숫자만 쓴다. 🔥 특징주는 이유가 기사로 확인되는 종목만 쓴다.",
    "업종은 섹터 ETF 이름 그대로 '기술(XLK) 🔺+1.20%'처럼 쓴다. 프리마켓 값은 DATA us_premarket 에 있는 종목만 쓰고, 없는 종목의 "
    "프리마켓 등락은 기사에서 옮기거나 추측하지 않는다.",
    "이 채널은 미국 주식 채널이다: 코스피·코스닥 지수, 국내 수급(외국인·기관·개인 순매수), EWY, 사이드카는 쓰지 않는다.",
    "DATA tonight_events 는 한국 시간으로 정리된 미국 일정 목록이다: 하나도 빼거나 더하지 않고 그대로 쓴다. "
    "일정 섹션 첫 줄은 DATA us_open.text 그대로('23:30 미국 정규장 개장' 또는 '미국 휴장(사유)'). 단 us_pre 는 제목에 개장 시각이 있으므로 "
    "DATA tonight_events 가 있을 때만 일정 섹션을 쓰고, 비었으면 섹션을 생략한다. DATA calendar_failed 가 true 면 일정 섹션 자리에 "
    "'📅 일정' 제목과 '• 일정을 불러오지 못했습니다' 한 줄을 쓴다(개장 줄 한 줄만 남기지 않는다). "
    "DATA errors·release_warnings 의 수집 실패(나스닥 응답 없음 등)는 본문에 쓰지 않는다.",
    "지수 성격을 비교할 때는 그 성격의 지수끼리만: 대형주는 S&P500·다우·나스닥100, 중소형주는 러셀2000. 필라델피아 반도체·업종 ETF 는 업종이라 "
    "대형주·중소형주 비교의 근거로 쓰지 않는다. 'VIX 수준이 높지 않은 구간'처럼 기준 없는 수준 판단을 쓰지 않고 값과 변화만 쓴다.",
]
SLOT_COMMON = (4, 9, 12, 26, 30, 31)          # 문장 칸에도 필요한 규칙 (말투·한마디·귀속·인과·S&P·이벤트)
US_MAX_CHARS = {"us_close": "2,200", "us_pre": "2,000", "us_weekly": "2,500"}   # 12/23: 프리뷰 보강으로 1,500 → 2,000


def slot_system(kind: str) -> str:
    """작성용 시스템 프롬프트: 문장 칸만 쓰는 규칙 (숫자는 자리표시자). 표기·섹션·기준 규칙은 코드가 지키므로 없음."""
    us = kind in US_MAX_CHARS
    return build_system(US_HEAD if us else KR_HEAD, slots.SLOT_RULES.split("\n") + [rule(n) for n in SLOT_COMMON if not us or n != 26])


def system_for(kind: str | None) -> str:
    """종류별 시스템 프롬프트: 국내는 SYSTEM_PROMPT 그대로, 미국은 공통 규칙 + 발표 결과(규칙 15) + 미국 규칙."""
    if kind not in US_MAX_CHARS:
        return SYSTEM_PROMPT
    return build_system(US_HEAD, common_rules(US_MAX_CHARS[kind]) + [rule(15), rule(30)] + US_RULES)


def _date_str(snap: dict) -> str:
    y, m, d = snap["as_of"][:10].split("-")
    return f"{int(m)}/{int(d)}"


# 발송 시간대별로 맞는 표현 / 쓰면 안 되는 표현 (한마디·인사말). validate.check_time_words 도 같은 표를 씁니다.
TIME_SLOT = {
    "morning": ("아침 07:45, 장 시작 전", ("퇴근길", "저녁", "점심", "오후", "오늘 하루 수고", "푹 쉬", "주말 잘")),
    "early": ("오전 10:00, 장 초반", ("출근길", "좋은 아침", "퇴근길", "저녁", "점심", "오늘 하루 수고", "푹 쉬")),
    "midday": ("낮 12:30, 점심시간", ("출근길", "좋은 아침", "퇴근길", "저녁", "오늘 하루 수고", "푹 쉬")),
    "closing": ("오후 16:00, 장 마감 후", ("출근길", "좋은 아침", "아침 커피", "점심", "장 시작 전", "개장 전")),
    "weekly": ("일요일 밤 21:00, 주말", ("출근길", "퇴근길", "점심", "장중", "오늘 장", "개장 전")),
    "us_close": ("아침 06:30, 미국장 마감 뒤 출근 전", ("퇴근길", "저녁", "점심", "오늘 하루 수고", "푹 쉬", "주말 잘")),
    "us_pre": ("밤 22:45(서머타임 21:45), 미국장 개장 전", ("출근길", "좋은 아침", "아침 커피", "점심", "오늘 아침")),
    "us_weekly": ("토요일 오전 10:00, 주말", ("출근길", "퇴근길", "점심", "장중", "오늘 장", "개장 전", "오늘 밤", "간밤")),
}


def time_rule(kind: str) -> str:
    when, banned = TIME_SLOT[kind]
    return (f"발송 시간대: {when}. 인사말과 경분이 한마디는 이 시간대에 맞게 쓴다. "
            f"다음 표현은 쓰지 않는다: {', '.join(banned)}.")


# 들어가면 안 되는 '모른다' 류 문구: 이런 줄은 발송 전에 통째로 지웁니다.
# → phrases.yaml 의 drop 규칙 (phrases.drop_lines)
HEADING = re.compile(r"^\s*[^\w\s•\-·\d(\[]")   # 이모지 등으로 시작하는 제목 줄
MD_LINK = re.compile(r"\[([^\]]+)\]\((?:https?://)?[^)]+\)")
URL = re.compile(r"\s*\(?https?://\S+\)?")


FORECAST_SPAN = re.compile(r"(?:예상|이전|컨센서스|전망치|시장\s?예상)\s*[^,)\n]*")


def normalize_arrows(text: str) -> str:
    """등락률 표기 통일: 🔻→🔽, 🔼→🔺, '🔽0.45%'→'🔽-0.45%', '🔺0.45%'→'🔺+0.45%', 부호만 있으면 화살표 추가.
    화살표와 부호가 반대('🔽+0.45%')면 고치지 않고 그대로 둬서 검증에서 잡히게 합니다."""
    text = text.replace("🔻", "🔽").replace("🔼", "🔺").replace("−", "-")
    # 경제 일정의 예상치·이전치는 등락이 아니라 발표 수치라 화살표를 붙이지 않음 (있으면 떼어냄)
    kept: list[str] = []

    def protect(m: re.Match) -> str:
        kept.append(re.sub(r"[🔽🔺]\s*", "", m.group(0)))
        return f"\x00{len(kept) - 1}\x00"
    text = FORECAST_SPAN.sub(protect, text)
    # 📢 발표 결과의 지표 값은 등락이 아니라 발표 수치 → 화살표 없음 (시장 반응 줄만 예외)
    out_lines, inside = [], False
    for line in text.split("\n"):
        st = line.strip()
        if st and not st.startswith(("•", "-", "·")):
            inside = "발표 결과" in st or "지난주 돌아보기" in st     # 12/14: 돌아보기의 발표 결과 줄도 같음
        elif inside and st.startswith("•") and "시장 반응" not in st:
            kept.append(re.sub(r"[🔽🔺]\s*", "", line))
            line = f"\x00{len(kept) - 1}\x00"
        out_lines.append(line)
    text = "\n".join(out_lines)
    text = re.sub(r"🔽\s*(?=\d)", "🔽-", text)
    text = re.sub(r"🔺\s*(?=\d)", "🔺+", text)
    text = re.sub(r"(?<=[\s(])-(?=\d+\.\d+%)", "🔽-", text)
    text = re.sub(r"(?<=[\s(])\+(?=\d+\.\d+%)", "🔺+", text)
    while "\x00" in text:                       # 보호 구간 안에 보호 구간이 있을 수 있어 다 풀릴 때까지
        text = re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m[1])], text)
    return text


PCT_THEN_PAREN = re.compile(r"\(([🔺🔽]?[+-]?\d[\d,]*(?:\.\d+)?%)\)(\s*\((?:[^()]|\([^()]*\))*\))")


def one_paren(text: str) -> str:
    """'(🔽-0.51%) (12/11(금) 서울 종가 대비)' → '🔽-0.51% (12/11(금) 서울 종가 대비)' (12/14 [D] 괄호 두 번)."""
    return PCT_THEN_PAREN.sub(r"\1\2", text)


# 12/28 [I]6 괄호 중첩·기준 괄호 두 번을 한 괄호로 (종류 I, 발송 전에 코드가 고침 → 남으면 phrases paren_nest·paren_double 실패)
_WD = r"\([월화수목금토일]\)"
_LBL = rf"(?:[^()\n]|{_WD})*?(?:대비|기준|시세)"
DOUBLE_LABEL = re.compile(rf"\(({_LBL})\)\s?\(({_LBL})\)")
SESSION_IN_LABEL = re.compile(r"(?:지난|직전|전)\s?거래일\((지난\s?[월화수목금토일]요일\(\d{1,2}/\d{1,2}\))\)")
NESTED_DATE = re.compile(r"\(([^()\n]*?)\((\d{1,2}/\d{1,2})\)\)")


def fix_parens(text: str) -> str:
    """'지난 거래일(지난 목요일(12/24))' → '지난 목요일(12/24)', '(… 지난 목요일(12/24))' → '(… 지난 목요일 12/24)',
    '(12/24(목) 서울 종가 대비) (12/28 16:00 기준)' → '(12/24(목) 서울 종가 대비 · 12/28 16:00 기준)'."""
    text = SESSION_IN_LABEL.sub(r"\1", text)
    text = NESTED_DATE.sub(lambda m: f"({m[1].rstrip()} {m[2]})", text)
    prev = None
    while prev != text:
        prev, text = text, DOUBLE_LABEL.sub(r"(\1 · \2)", text)
    return text


SURPRISE_GLUE = re.compile(r"(예상\s?(?:상회|하회))\(?([+-]\d+(?:\.\d+)?%)\)?")


def clean(text: str) -> str:
    """금지 문구가 든 줄 삭제, 마크다운 링크는 글자만, 맨 URL 제거."""
    text = josa.fix(fix_parens(one_paren(normalize_arrows(text))))      # 12/29 [J]5 숫자 뒤 조사
    text = SURPRISE_GLUE.sub(r"\1 \2", text)            # '예상 상회+7.9%' → '예상 상회 +7.9%' (12/15 [E])
    text = MD_LINK.sub(lambda m: m.group(1).removeprefix("www."), text)
    text = URL.sub("", text)
    return drop_empty_sections(phrases.drop_lines(text))


def drop_empty_sections(text: str) -> str:
    """제목 줄만 남고 내용이 없는 섹션은 제목까지 지웁니다 (빈 줄로 구분된 덩어리 기준)."""
    blocks = re.split(r"\n\s*\n", text)
    out = []
    for i, b in enumerate(blocks):
        rows = [x for x in b.splitlines() if x.strip()]
        if len(rows) >= 2 and not EMPTY_LINE.match(rows[0]) and all(EMPTY_LINE.match(x) for x in rows[1:]):
            continue                                   # 12/11: '등록된 일정 없음'만 있는 섹션은 제목째
        rows = [x for x in rows if not EMPTY_LINE.match(x)] if len(rows) >= 2 else rows
        if not rows:
            continue
        lone_heading = len(rows) == 1 and HEADING.match(rows[0]) and len(rows[0]) <= 40 and 0 < i < len(blocks) - 1
        title = rows[0].rstrip()
        looks_title = not re.search(r"\d", title) or title.endswith("기준)")   # 숫자 든 한 줄 정보는 남김
        if lone_heading and looks_title and not title.endswith((".", "다", "요", "!", "?")):
            continue
        out.append("\n".join(rows))
    return "\n\n".join(out)


FEATURE_HEAD = re.compile(r"특징주|강세\s?종목|약세\s?종목")
PCT = re.compile(r"[-+]?\d+(?:\.\d+)?\s*%")
# 업종·테마 이름 (종목이 아님): '부동산주', '은행주', '2차전지 관련주', '방산 업종' 등. '○○지주'(신한지주 등)는 종목
SECTOR_NAME = re.compile(r"^(?:[가-힣A-Za-z0-9]+\s)?[가-힣A-Za-z0-9]*(?:(?<!지)주|업종|테마|관련주|섹터)(?=\s|$|[,:(])")


# 12/24 [7]: 이유가 등락을 다시 말할 뿐인 줄 [실제: 사용자 전달 12/24 마감 '보험주 마감시황에서 … 하락 폭이 가장 컸음']
TAUTOLOGY = re.compile(r"(?:상승|하락|오름|내림|낙)\s?폭이\s?(?:가장\s?)?(?:컸|크|큰)|가장\s?(?:많이|크게)\s?(?:올|오르|내리|내렸|떨어)|"
                       r"(?:상승|하락)률\s?(?:1위|상위|최대)|마감\s?시황에서")
# 내부·메타 표현 [실제: 사용자 전달 12/24 마감 '마감 분석 기사에서 상승 마감 확인']
# 12/28 [I]7 가격만 서술한 이유는 이유가 아님 [실제: 12/28 16:00 마감 특징주 셀트리온 '22만2000원을 기록']
PRICE_ONLY = re.compile(r"^(?:주가(?:는|가)?\s?|장중\s?|종가\s?|한때\s?)*[\d,.]+\s?(?:만\s?[\d,.]*\s?)?(?:천\s?)?원(?:선)?(?:을|를|에|으로|까지|대)?\s?"
                        r"(?:기록|마감|도달|돌파|형성|거래|올라|오르|상승|하락|내려|터치|회복)?[가-힣]*\.?\s*(?:\([^)]*\))?$")
# 12/29 [J]6 [실제: 12/29 16:00 마감 'LG에너지솔루션·SK스퀘어 - 마감 기사에서 강세 종목으로 언급됐습니다']
MENTION_ONLY = re.compile(r"언급(?:됐|되었|된|돼|되며|되고)|이름을\s?올(?:렸|린)|거론(?:됐|되었|된)|(?:강세|약세|상승|하락|주목)\s?종목으로\s?(?:꼽|소개|분류)")
# 2027-01-01 [F]1: 등락·가격·수급 흐름을 말하는 낱말을 모두 지우고 남는 말이 없으면 사유(공시·실적·정책·수주·사건)가 아님
MOVE_VOCAB = re.compile(r"[🔺🔽➖+\-]?\s?\d[\d,.]*\s?(?:만\s?)?(?:천\s?)?[\d,]*\s?(?:%p|%|원선|원|달러|포인트|만|억|조|배|거래일|일)?(?:대)?|"
                        r"주가|주식|종목|장중|장\s?초반|장\s?마감|개장|오전|오후|오늘|이날|이틀|사흘|나흘|연일|연속|최근|한때|현재|종가|시가|고가|저가|전일|전날|전\s?거래일|거래|"
                        r"상승(?:세|폭|률)?|하락(?:세|폭|률)?|강세|약세|급등(?:세)?|급락(?:세)?|반등(?:세)?|오름(?:세)?|내림(?:세)?|상한가|하한가|신고가|신저가|52주|최고(?:가|치)?|최저(?:가|치)?|"
                        r"기록|마감|출발|돌파|도달|터치|회복|경신|형성|전환|지속|유지|확대|축소|보합|"
                        r"매수세|매도세|순매수|순매도|외국인|기관|개인|수급|유입|유출|몰리|몰려|쏠리|쏠려|"
                        r"올라|오르|올랐|올린|내려|내리|내렸|떨어|뛰|뛴|뛰었|빠지|빠졌|밀리|밀렸|보이|보인|보였|나타내|나타냈|이어|이었|거래되|움직|"
                        r"크게|소폭|대폭|큰|폭|가장|많이|안팎|넘게|이상|가까이|수준|가량|정도|대비|동반|나란히|일제히|각각|모두|함께|계속|다시|또|주목|관심|부각|흐름|중|때|"
                        r"(?:했|하|됐|되|있|였|이|졌|지|갔|가|왔|오)(?:습니다|입니다|니다|다|며|고|면서|는|던|어|았|었)*|입니다|습니다|니다")


def move_only(reason: str, names=()) -> bool:
    """사유에서 종목 이름·언론사·등락 낱말·조사를 빼고 두 글자 이상 남는 말이 없는가."""
    t = re.sub(r"\s*\([^()]*\)\s*$", "", reason or "")
    for n in sorted(names, key=len, reverse=True):
        t = t.replace(n, " ")
    left = MOVE_VOCAB.sub(" ", t)
    return bool(t.strip()) and not [w for w in re.findall(r"[가-힣A-Za-z&]+", left) if len(re.sub(r"(?:으로|에서|까지|부터|은|는|이|가|을|를|에|의|도|로|와|과|만)$", "", w)) >= 2]


# '296만' 처럼 단위(원·주·대…)가 빠진 큰 수 [실제: 2026-12-30 10:00 특징주]
NO_UNIT = re.compile(r"\d[\d,.]*\s?만(?=\s*(?:선|대)?\s*(?:을|를|에|까지|도|으로|돌파|기록|터치|회복|도달|마감|상승|하락|올|내|넘|$|[,.(]))")


FEATURE_META = re.compile(r"(?:분석\s?)?기사(?:에서|로|를\s?통해)|(?:상승|하락)\s?마감\s?확인|확인됨|확인\s?(?:\(|$)|데이터(?:에서|로)")


def _reason(body: str) -> str:
    parts = re.split(r"\s[-–—]\s", body, maxsplit=1)
    return parts[1] if len(parts) > 1 else ""


def feature_line_problem(line: str) -> str:
    """특징주 줄 문제: '' (정상) / '업종' / '등락률 없음' / '이유 반복'. 형식은 '• 종목명 등락률 - 이유 (언론사)'."""
    body = line.strip().lstrip("•-· ").strip()
    head = re.split(r"\s[-–—]\s|:", body, maxsplit=1)[0]
    name = PCT.split(head, maxsplit=1)[0].strip()
    if SECTOR_NAME.match(name.replace("🔺", "").replace("🔽", "").strip()):
        return "업종"
    if not PCT.search(head):
        return "등락률 없음"
    if TAUTOLOGY.search(_reason(body)):
        return "이유 반복"                 # 12/24 [7]: 이유가 같은 말의 반복이면 그 종목을 넣지 않음
    if PRICE_ONLY.match(_reason(body).strip()):
        return "가격 서술"                 # 12/28 [I]7: '22만2000원을 기록'은 이유가 아님 → 그 종목을 넣지 않음
    if MENTION_ONLY.search(_reason(body)):
        return "언급만"                    # 12/29 [J]6: '기사에서 강세 종목으로 언급됐습니다'는 이유가 아님 → 그 종목 제외
    if _reason(body) and move_only(_reason(body), (name.replace("🔺", "").replace("🔽", "").strip(),)):
        return "등락만"                    # 2027-01-01 [F]1: '강세를 보였다'·'신고가 기록'뿐이면 사유가 아님 → 그 종목 제외
    return ""


def feature_quality(line: str) -> list[str]:
    """12/24 [7] 특징주 품질 (검증 실패): 어림 등락률('+5%대'), 내부·메타 표현, 같은 단어 반복('첫날 … 첫날')."""
    body = line.strip().lstrip("•-· ").strip()
    out = []
    if ROUGH_PCT.search(body):
        out.append("등락률은 정확한 숫자로 ('%대' 금지)")
    if NO_UNIT.search(_reason(body)):
        out.append(f"단위 없는 숫자 '{NO_UNIT.search(_reason(body)).group(0)}' → 원·주 등 단위를 붙이거나 빼기")
    if FEATURE_META.search(_reason(body)):
        out.append("내부·메타 표현 ('기사에서 … 확인' 등) 금지")
    words = re.findall(r"[가-힣]{2,}", re.sub(r"\([^)]*\)$", "", _reason(body)))
    rep = sorted({w for w in words if words.count(w) > 1})
    if rep:
        out.append(f"같은 단어 반복: {', '.join(rep)}")
    return out


# '중국이 태양광 생산량을 조정한다고 발표하면서 국내 태양광 관련주가 함께 급등했습니다' → '…발표' (사유는 원인만, 2027-01-01 [F])
RESULT_TAIL = re.compile(r"(발표|공개|체결|공시|결정|수주|출시|승인|선정|합의|인수|투자)(?:하면서|하며|하자|해|했고|한 뒤|함에 따라),?\s[^.()]*?(?:관련주|테마주|업종|종목)[^.()]*?(?:급등|상승|강세|올랐|급락|하락|약세|내렸)[가-힣]*\.?")


def cause_only(line: str) -> str:
    """특징주 줄의 사유에서 결과(관련주가 함께 급등) 부분을 잘라 원인만 남김. 해당 없으면 그대로."""
    head, sep, why = line.partition(" - ")
    return head + sep + RESULT_TAIL.sub(r"\1", why) if sep else line


def drop_bad_features(text: str) -> str:
    """특징주 섹션에서 업종 줄·등락률 없는 줄을 지움 (12/10 마감: '부동산주'가 종목처럼 들어감). 업종 이야기는 업종 섹션 몫."""
    out, inside = [], False
    for line in text.split("\n"):
        st = line.strip()
        if st and not st.startswith(("•", "-", "·")):
            inside = bool(FEATURE_HEAD.search(st))
        elif inside and st.startswith(("•", "-", "·")):
            line = fix_reason_pcts(line)
            if feature_line_problem(line) or NO_UNIT.search(_reason(line)):         # 등락률을 뺀 뒤 남는 사유가 없으면 종목째
                continue
        out.append(line)
    return drop_empty_sections("\n".join(out))


MOVED = r"(?:상승|하락|급등|급락|강세|약세|반등|오름세|내림세|오른|오르|올라|올랐|내린|내려|내렸|뛰|뛴|빠졌|빠진|밀렸|밀린|떨어|거래|마감|출발)"
# 사유 속 '주가 등락률'만: 뒤에 등락 말이 오거나 앞에 '주가'가 온 것. '영업이익 30% 증가'·'지분 10% 인수' 같은 원인의 숫자는 둠
REASON_PCT = re.compile(r"(?:주가(?:는|가|도)?\s?)?(?:장중\s?|한때\s?)*[🔺🔽]?\s?[+-]?\d+(?:\.\d+)?\s?%\s?(?:대|넘게|이상|가까이|안팎|수준|가량|정도|씩)?(?:까지|으로|로|의|에|가량)?\s?(?:"
                        + MOVED + r"[가-힣]*(?:\s?(?:중|했다|했습니다|입니다|세를 보였습니다))?)(?P<end>[.,]?)|"
                        r"주가(?:는|가|도)?\s?[🔺🔽]?\s?[+-]?\d+(?:\.\d+)?\s?%")
# 앞 낱말이 원인 쪽 지표면 주가 등락률이 아님 ('운임 3.20% 상승', '영업이익 30% 오른')
CAUSE_METRIC = re.compile(r"(?:운임|이익|순익|매출|실적|수출|수입|판매량?|수주|단가|가격|판가|원가|유가|금리|환율|지수|요금|배당금?|생산|출하|점유율|물량|거래량|수요|공급|관세|[가-힣]+(?:률|율|액))(?:이|가|은|는|을|를|도)?\s?$")
TRAIL = re.compile(r"\s*(?:에|으로|로|며|고|하며|하고|,)$")


def fix_reason_pcts(line: str) -> str:
    """특징주 이유 문장 속 주가 등락률은 지움: 지금 값과 다르면 틀린 값, 같으면 되풀이 (2027-01-01 [F]2, 전엔 다른 것만)
    [실제: 12/29 12:30 'HD현대에너지솔루션 🔺+28.60% - … 15% 안팎으로 상승', 12/30 10:00 사유 안 등락률 반복 3줄]."""
    body = line.strip().lstrip("•-· ")
    parts = re.split(r"(\s[-–—]\s)", body, maxsplit=1)
    if len(parts) < 3 or not PCT.search(parts[0]):
        return line
    head, sep, reason = parts
    src = re.search(r"\s*\([^()]*\)\s*$", reason)
    core, tail = (reason[: src.start()], src.group(0)) if src else (reason, "")
    new = re.sub(r"\s{2,}", " ", REASON_PCT.sub(
        lambda m: m.group(0) if CAUSE_METRIC.search(core[: m.start()]) else (m["end"] or " "), core)).strip()
    if new == core.strip():
        return line
    new = TRAIL.sub("", new.rstrip(" ,."))
    lead = line[: len(line) - len(line.lstrip())]
    bullet = line.strip()[0] if line.strip()[0] in "•-·" else ""
    return f"{lead}{bullet + ' ' if bullet else ''}{head}{sep}{new}{tail}"


CAL_FAILED = "일정을 불러오지 못했습니다"
DRIVER_HEAD = re.compile(r"^(?!.*프리마켓 재료).*(?:재료|움직인)")   # 12/23 [1]: 미국 프리뷰 '📰 프리마켓 재료'는 이유 없으면 숫자만 (사건 없음 삭제 제외)
ROUGH_PCT = re.compile(r"\d+(?:\.\d+)?\s?(?:~\s?\d+(?:\.\d+)?\s?)?%\s?(?:대|넘게|이상|가까이|안팎|수준)")
MOVE_ONLY = re.compile(r"^(?:장중|오전|오후|동반|나란히|일제히|각각|모두|\s)*(?:상승세|하락세|강세|약세|상승|하락|급등|급락|반등|오름세|내림세|"
                       r"상한가|하한가|신고가|신저가)?(?:\s*(?:지속|이어|흐름|중|기록|마감|출발|전환|보임|보이며|보였다|보였습니다|입니다))*\.?$")
_PCT_TOKEN = re.compile(r"[🔺🔽]?\s?[+-]?\d+(?:\.\d+)?\s?%(?:\s?(?:대|넘게|이상|가까이|안팎|수준))?")


def driver_line_problem(line: str, names: list[str] | None = None) -> str:
    """'📰 오전장을 움직인 재료' 줄 문제: '' (정상) / '사건 없음' (종목 등락만) / '기사 등락 숫자'.
    12/21 regen [K4] [실제: 12:30 수정 후 'SK 🔺+2.45%, LG이노텍 장중 4%대 강세 (재경일보)']."""
    body = re.sub(r"\s*\([^()]*\)\s*$", "", line.strip().lstrip("•-· ")).strip()
    if ROUGH_PCT.search(body):
        return "기사 등락 숫자"
    parts = re.split(r"\s[-–—]\s", body, maxsplit=1)
    reason = parts[1] if len(parts) > 1 else ""
    if reason and not MOVE_ONLY.match(_PCT_TOKEN.sub("", reason).strip()):
        return ""
    segs = [x.strip() for x in re.split(r"[,·]|\s와\s|\s과\s|\s및\s", parts[0]) if x.strip()]
    if not segs or not _PCT_TOKEN.search(parts[0]):
        return ""
    for seg in segs:
        rest = _PCT_TOKEN.sub("", seg).strip()
        words = rest.split()
        # 종목 이름(첫 낱말 또는 알려진 이름)과 등락 표현만 남으면 사건이 없는 줄
        for n in sorted(names or [], key=len, reverse=True):
            if rest.startswith(n):
                rest = rest[len(n):].strip()
                break
        else:
            rest = " ".join(words[1:]) if words else ""
        if not MOVE_ONLY.match(rest):
            return ""
    return "사건 없음"


def drop_bad_drivers(text: str) -> str:
    """재료 섹션에서 사건 없이 종목 등락만 있는 줄·기사 등락 숫자 줄을 지움 (규칙 2 '이유 아님'을 재료에도)."""
    out, inside = [], False
    for line in text.split("\n"):
        st = line.strip()
        if st and not st.startswith(("•", "-", "·")):
            inside = bool(DRIVER_HEAD.search(st))
        elif inside and st.startswith(("•", "-", "·")) and driver_line_problem(st):
            continue
        out.append(line)
    return drop_empty_sections("\n".join(out))


EMPTY_LINE = re.compile(r"^\s*[•·-]?\s*\(?\s*(?:등록된|예정된|예정|주요|발표)?\s*(?:일정|이벤트|발표|지표)[^\n]{0,10}?(?:이\s|은\s|는\s)?없(?:음|습니다|어요)\.?\s*\)?\s*$")


_STOCK_PCT = re.compile(r"([가-힣A-Za-z][가-힣A-Za-z0-9&]*)\s*[🔺🔽➖]?\s*([+-]\d+\.\d{2})%")


def drop_feature_dups(text: str) -> str:
    """12/28 [I]7 (종류 F): 특징주 줄의 종목이 앞 섹션(🌅 아침 신호 대비 등)에서 이미 등락률과 함께 나왔으면 특징주에서 뺌
    [실제: 12/28 16:00 마감 삼성전자·SK하이닉스가 '아침 신호 대비'와 '특징주'에 중복]."""
    seen, out, inside = set(), [], False
    for line in text.split("\n"):
        st = line.strip()
        if st and not st.startswith(("•", "-", "·")):
            inside = bool(FEATURE_HEAD.search(st))
        elif inside and st.startswith(("•", "-", "·")):
            name = PCT.split(re.split(r"\s[-–—]\s|:", st.lstrip("•-· "), maxsplit=1)[0], maxsplit=1)[0].strip(" 🔺🔽➖")
            if name and name in seen:
                continue
        elif st.startswith(("•", "-", "·")):
            seen |= {n for n, _ in _STOCK_PCT.findall(st)}
        out.append(line)
    return drop_empty_sections("\n".join(out))


def drop_dup_stock_lines(text: str) -> str:
    """12/24 [4]: 같은 섹션에서 앞줄에 이미 나온 '종목 등락률'만 되풀이하는 줄은 지움
    [실제: 사용자 전달 12/24 10:00 '삼성전자 🔺+0.72% · SK하이닉스 🔺+0.17% (간밤 …)' 와 '반도체: 삼성전자 🔺+0.72%, SK하이닉스 🔺+0.17%']."""
    out, seen = [], set()
    for line in text.split("\n"):
        st = line.strip()
        if not st.startswith(("•", "-", "·")):
            if st:
                seen = set()                   # 새 섹션
            out.append(line)
            continue
        pairs = {(n, v) for n, v in _STOCK_PCT.findall(st)}
        rest = _STOCK_PCT.sub("", st)
        rest = re.sub(r"^[•\-·\s]*(?:[가-힣A-Za-z·]+:)?|[\s,·()]", "", rest)
        if pairs and pairs <= seen and not rest:
            continue
        seen |= pairs
        out.append(line)
    return "\n".join(out)


OTHER_NO_EST = re.compile(r"기타법인(?!\s?\(추정\))(?=[^\n]{0,40}?(?:[+-]?\d[\d,]*\s?억|조|\d+\s?거래일|연속|순매수|순매도))")


def fix_other_estimate(text: str, snap: dict | None) -> str:
    """12/28 [I]4 (종류 C): 기타법인 값이 추정이면 '기타법인' → '기타법인(추정)' (AI 없이, 작성 직후). 판정은 validate 와 같은 기준."""
    if not snap:
        return text
    flows = list((snap.get("investor_flows") or {}).values()) + list((snap.get("investor_flows_intraday") or {}).values())
    est = any(isinstance(f, dict) and f.get("기타법인(억원)") is None for f in flows) or any(
        (v or {}).get("estimated") for v in (snap.get("other_streak") or {}).values())
    if not est:
        return text
    return "\n".join(ln if "추정" in ln else OTHER_NO_EST.sub("기타법인(추정)", ln) for ln in text.split("\n"))


def drop_unconfirmed_big(text: str, snap: dict | None) -> str:
    """12/29 [J]3 (종류 J): 주요 매체 확인이 안 돼 뺀 큰 사건(DATA big_event_dropped)과 같은 사건을 말하는 줄은 지움 (관리자 경고는 수집 때)."""
    dropped = (snap or {}).get("big_event_dropped") or []
    if not dropped:
        return text
    from . import usnews
    keep = []
    for ln in text.split("\n"):
        st = ln.strip()
        if st.startswith(("•", "-", "·")) and usnews._big(st) and any(usnews._same_big(st, d.get("title", "")) for d in dropped):
            continue
        keep.append(ln)
    return drop_empty_sections("\n".join(keep))


def finalize(text: str, snap: dict | None = None) -> str:
    text = drop_unconfirmed_big(fix_other_estimate(text, snap), snap)
    text = re.sub(r"\n{3,}", "\n\n", drop_feature_dups(drop_dup_stock_lines(drop_bad_drivers(drop_bad_features(clean(text)))))).strip()
    if DISCLAIMER not in text:
        text += "\n\n" + DISCLAIMER
    if len(text) > MAX_CHARS:
        body = text.replace(DISCLAIMER, "").rstrip()
        text = body[: MAX_CHARS - len(DISCLAIMER) - 5].rstrip() + "…\n\n" + DISCLAIMER
    return text


def headline_problems(head: str, snap: dict) -> list[str]:
    """첫 문장: 금지 문구(전망 꼬리 포함) + '앞둔/앞두고' 일정이 오늘·내일 일정에 있는가 ([C]1)."""
    from .validate import check_ahead_events
    from .sources.news import NIGHT_FUTURES
    return [h.text for h in phrases.check(head)] + check_ahead_events(f"제목\n{head}", snap) + (["야간선물 수치"] if NIGHT_FUTURES.search(head) else [])


def remark_problems(got: dict, cands: list, recent: list[str]) -> list[str]:
    """AI 한마디가 고른 사실 후보와 어긋난 점 ([B]4). 후보가 없으면 묻지 않았으므로 비움 → 문장 모음."""
    text = got.get("remark") or ""
    if not cands:
        got["remark"] = ""
        return []
    if not text:
        return ["문장이 비었거나 자리표시자가 틀림"]
    fact = next((c for c in cands if c.id == got.get("remark_id")), None)
    if not fact:
        return [f"id '{got.get('remark_id') or ''}' 가 사실 후보에 없음"]
    out = facts.problems(text, fact) + remarks.tone_problems(text, []) + [h.text for h in phrases.check(text)]
    out += remarks.same_ending(text, recent)
    if facts.in_body(fact, got.get("headline") or ""):
        out.append("첫 문장에서 이미 말한 사실")
    return list(dict.fromkeys(out))


def set_fact(snap: dict, fact, text: str | None, cut: list[str], by_code: bool) -> None:
    """한마디가 근거로 삼은 사실을 스냅샷에 남김 (발송 전 대조·audit 용)."""
    snap["remark_fact"] = {**fact.dump(), "remark": one_paren(normalize_arrows(text)), "by_code": by_code} if fact and text else None
    snap["remark_fact_cut"] = cut


class ClaudeWriter:
    def __init__(self, api_key: str, model: str = "claude-sonnet-5-5", effort: str = "medium",
                 judge_model: str | None = None):
        self.client = anthropic.Anthropic(api_key=api_key, timeout=180.0)
        self.model = model
        self.effort = effort
        self.judge_model = judge_model or model     # 검증·판정용 (12/10: Haiku 로 비용 절감)

    def _create(self, **kw):
        """모든 Claude 요청이 지나는 곳: AI 금지 모드면 막고, 아니면 횟수를 셈 (aiguard)."""
        from . import aiguard
        aiguard.before_call(kw.get("_purpose", "") or "Claude 요청")
        kw.pop("_purpose", None)
        return self.client.beta.messages.create(**kw)

    def _judge(self, prompt: str, system: str, max_tokens: int, purpose: str):
        """검증·판정 호출. Haiku 는 서버 쪽 거절 대체(fallbacks)를 지원하지 않아 그 옵션 없이 부름."""
        model = getattr(self, "judge_model", None) or self.model
        kw = dict(model=model, max_tokens=max_tokens, system=system,
                  output_config={"effort": "low"}, messages=[{"role": "user", "content": prompt}])
        if not model.startswith("claude-haiku"):
            kw.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        kw["_purpose"] = f"판정: {purpose}"
        response = self._create(**kw)
        usage.record(purpose, response)
        if response.stop_reason == "refusal":
            raise RuntimeError(f"{purpose}: Claude 가 거절함 (refusal)")
        return response

    def _ask(self, user_content: str, purpose: str = "작성", system: str | None = None) -> str:
        # 생각(thinking)은 기본으로 켜져 있고 effort 로 깊이를 조절합니다.
        # fallbacks="default": 안전 필터가 드물게 거절하면 서버가 다른 모델로 자동 재시도합니다.
        response = self._create(
            model=self.model,
            max_tokens=16000,
            system=system or SYSTEM_PROMPT,
            output_config={"effort": self.effort},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": user_content}],
        )
        usage.record(purpose, response)
        if response.stop_reason == "refusal":
            raise RuntimeError("Claude가 요청을 거절했습니다 (refusal)")
        text = "".join(b.text for b in response.content if b.type == "text")
        if not text.strip():
            raise RuntimeError(f"Claude 응답이 비어 있습니다 (stop_reason={response.stop_reason})")
        return text

    def judge_experts(self, pairs: list[dict]) -> dict[str, dict]:
        """전문가 코멘트 요약이 기사 원문과 같은 뜻인지 Claude 로 판정.
        pairs: [{"name", "quote"(원문), "summary"(브리핑 문장)}] → {name: {"same": bool, "reason": str}}
        같은 입력은 다시 묻지 않습니다(수정·재검증 때 비용 절약)."""
        cache = self.__dict__.setdefault("_judge_cache", {})
        todo = [p for p in pairs if (p["quote"], p["summary"]) not in cache]
        if todo:
            listing = "\n\n".join(f"[{i}] 이름: {p['name']}\n원문: {p['quote']}\n요약: {p['summary']}"
                                   for i, p in enumerate(todo))
            prompt = (
                "아래는 증권사 전문가 발언의 기사 원문과, 그것을 브리핑에 옮긴 요약이다. 각 쌍마다 요약이 원문과 "
                "같은 뜻인지 판정해라. 다음 중 하나라도 다르면 same=false:\n"
                "- 시장·지수·업종 방향(상승/하락/중립). '하락 우려 축소'는 하락 전망이 아니다. 부정어·완화 표현에 주의\n"
                "- 숫자, 조건(~면, ~경우, 가능성), 시점(이번 주, 연말 등)\n"
                "- 원문에 없는 주장이 추가됨\n"
                "줄이거나 말을 바꾼 것만으로는 same=true 다.\n"
                '출력은 JSON 하나만: {"results": [{"i": 0, "same": true, "reason": "한 줄 이유"}]}\n\n' + listing)
            response = self._judge(prompt, "너는 금융 기사 인용의 정확성을 검사하는 검수자다. JSON 만 출력한다.",
                                   4000, "전문가 판정")
            raw = "".join(b.text for b in response.content if b.type == "text")
            m = re.search(r"\{.*\}", raw, re.S)
            if not m:
                raise RuntimeError("판정 응답에 JSON 이 없음")
            got = {int(r["i"]): r for r in json.loads(m[0]).get("results", []) if "i" in r}
            for i, p in enumerate(todo):
                if i not in got:
                    raise RuntimeError(f"판정 응답에 [{i}] 없음")
                cache[(p["quote"], p["summary"])] = {"same": bool(got[i].get("same")),
                                                     "reason": str(got[i].get("reason", ""))[:200]}
        return {p["name"]: cache[(p["quote"], p["summary"])] for p in pairs}

    def judge_attribution(self, sents: list[str], arts: list[str]) -> dict[int, dict]:
        """브리핑 문장의 '기업-사건/원인' 조합이 기사 하나에 실제로 있는지 판정 → {문장 번호: {"supported", "reason"}}."""
        listing = "\n".join(f"[{i}] {s}" for i, s in enumerate(sents))
        news = "\n".join(f"- {a}" for a in arts) or "(기사 없음)"
        prompt = ("아래 '기사 목록'은 브리핑에 쓴 뉴스 제목들이다. '검사할 문장'마다, 문장에 나온 기업별로 그 기업에 붙은 "
                  "사건·원인·등락이 같은 기사(한 줄) 안에서 그 기업에 대한 것으로 나오는지 확인해라.\n"
                  "서로 다른 기사의 사건을 한 주어로 묶었거나(예: A사 합병 무산 기사 + B사 하락 기사 → 'A와 B가 합병 무산 여파로 하락'), "
                  "기사에 없는 원인을 붙였으면 supported=false.\n"
                  '출력은 JSON 하나만: {"results": [{"i": 0, "supported": false, "reason": "한 줄 이유"}]}\n\n'
                  f"기사 목록:\n{news}\n\n검사할 문장:\n{listing}")
        response = self._judge(prompt, "너는 금융 뉴스 요약의 사실 귀속(어느 기업의 사건인지)을 검사하는 검수자다. JSON 만 출력한다.",
                               2000, "뉴스 주어 판정")
        raw = "".join(b.text for b in response.content if b.type == "text")
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            raise RuntimeError("판정 응답에 JSON 이 없음")
        return {int(r["i"]): {"supported": bool(r.get("supported")), "reason": str(r.get("reason", ""))[:200]}
                for r in json.loads(m[0]).get("results", []) if "i" in r}

    def judge_relevance(self, views: list[dict], context: str) -> dict[int, dict]:
        """아침 브리핑에 넣을 전문가 코멘트가 오늘 시장과 관련 있는지 판정 → {번호: {"relevant", "reason"}}."""
        listing = "\n\n".join(f"[{i}] {v.get('firm', '')} {v.get('name', '')}\n제목: {v.get('headline', '')}\n"
                               f"발언: {v.get('quote') or v.get('summary', '')}" for i, v in enumerate(views))
        prompt = ("아래 '오늘 시장' 요약을 보고, 각 전문가 코멘트를 오늘 아침 주식 브리핑에 넣을 만큼 관련 있는지 판정해라.\n"
                  "관련 있음: 오늘·이번 주 지수 방향, 수급, 환율·금리, 요약에 나온 업종·종목, 이번 주 일정(FOMC·CPI·실적 등)에 대한 전망\n"
                  "관련 없음: 공모주·IPO 시장 동향, 개별 소형주 추천, 부동산·연금·재테크 일반론, 오늘 시장과 연결이 약한 장기 테마\n"
                  '출력은 JSON 하나만: {"results": [{"i": 0, "relevant": true, "reason": "한 줄 이유"}]}\n\n'
                  f"[오늘 시장]\n{context}\n\n[코멘트]\n{listing}")
        response = self._judge(prompt, "너는 증권 브리핑 편집자다. JSON 만 출력한다.", 2000, "전문가 관련성")
        raw = "".join(b.text for b in response.content if b.type == "text")
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            raise RuntimeError("관련성 판정 응답에 JSON 이 없음")
        return {int(r["i"]): {"relevant": bool(r.get("relevant", True)), "reason": str(r.get("reason", ""))[:120]}
                for r in json.loads(m[0]).get("results", []) if "i" in r}

    def write(self, snap: dict, mood: str) -> str:
        """AI 는 문장 칸만(slots.SPEC), 숫자 줄은 코드가 씀. 규칙에 어긋난 칸은 한 번 다시 묻고, 그래도 어긋나면 코드 문장으로 대신하고
        snap['slot_notes'] 에 남김 (검수 메시지 경고). JSON 이 두 번 다 깨지면 예외 → 봇이 숫자만 넣은 비상 초안으로."""
        kind = snap["kind"]
        path = remarks.file_for(kind)
        recent, retry, got, last = remarks.recent(path=path), None, None, None
        blank = {"headline": "", "remark": remarks.MARK}                       # 숫자 줄만 있는 본문 → 이미 있는 사실은 후보에서 뺌
        numbers = TemplateWriter().write(snap, mood, blank)
        cands, cut = facts.select(snap, numbers)
        for attempt in range(2):
            user, table = slots.prompt(snap, mood, recent, retry, cands)
            try:
                raw = slots.parse(self._ask(user, f"작성 {kind}", system=slot_system(kind)), kind)
            except ValueError as e:
                retry, last = [f"{e} (JSON 하나만 출력)"], e
                continue
            got, fails = slots.resolve(raw, snap, table)
            hits = headline_problems(got["headline"], snap)
            bad = remark_problems(got, cands, facts.recent_for(snap))
            if got.get("remark") and tidy.stale(got["remark"], numbers + "\n" + got["headline"], snap):
                bad.append("첫 문장·본문에 이미 두 번 나온 사실")
            retry = fails + hits + [f"한마디: {p}" for p in bad]
            if not retry:
                break
        if got is None:
            raise RuntimeError(f"AI 문장 칸을 받지 못함: {last}")
        snap["slot_notes"] = [f"AI 문장 규칙 위반: {r}" for r in retry or []]
        if hits:                                                                # [C]1: 첫 문장도 두 번 어긋나면 코드 인사말
            got["headline"] = ""
        fact = next((c for c in cands if c.id == got.get("remark_id")), cands[0] if cands else None)
        if bad:                                                                 # [B]4: 두 번 어긋남 → 후보에서 코드가 만든 문장
            fact = next((c for c in [fact, *cands] if c and not tidy.stale(c.text, numbers + "\n" + got["headline"], snap)), None)
            got["remark"] = fact.text if fact else ""
        set_fact(snap, fact if got.get("remark") else None, got.get("remark"), cut, by_code=bool(bad))
        text = TemplateWriter().write(snap, mood, got)
        # 자리표시자로 넣은 값의 이름을 남김: 저장된 값이 틀렸을 때 데이터 검사가 그 문장을 찾게 (화살표·괄호 정리는 본문과 같게)
        snap["slot_uses"] = [{**u, "text": t} for u in got.get("uses") or [] if (t := one_paren(normalize_arrows(u["text"]))) in text]
        remarks.add(remarks.extract(text), path)
        return text

    def revise(self, draft: str, instruction: str, snap: dict | None = None) -> str:
        data = ""
        if snap:
            data = json.dumps({k: v for k, v in snap.items() if k != "errors"}, ensure_ascii=False, default=str)
        prompt = (f"아래 브리핑 초안을 운영자의 수정 요청대로 고쳐라. 규칙은 그대로 지키고, 요청과 상관없는 줄은 한 글자도 바꾸지 말고, "
                  f"고친 브리핑 본문만 출력해라.\n\n수정 요청: {instruction}\n\n초안:\n{draft}"
                  + (f"\n\n참고 DATA:\n{data}" if data else ""))
        kind = (snap or {}).get("kind", "")
        text = finalize(self._ask(prompt, "AI 수정", system=system_for(kind)), snap)
        shown = " ".join(slots.facts(snap)[0].values()) if snap and kind in slots.SPEC else ""
        news = " ".join(f"{n.get('title', '')} {n.get('summary', '')}" for n in (snap or {}).get("news") or [])
        made_up = slots.new_numbers(text, draft, instruction, shown, news, DISCLAIMER)
        if made_up:                               # 숫자는 코드가 씀: 초안·요청·데이터에 없던 숫자가 생기면 실패
            raise ValueError(f"수정본에 초안·요청·데이터에 없는 숫자가 생김: {', '.join(made_up[:5])}")
        remarks.add(remarks.extract(text), remarks.file_for(kind))
        return text


def _fmt_num(v, digits=2):
    return "-" if v is None else f"{v:,.{digits}f}"


US_WEEK_SYMBOLS = ("^GSPC", "^IXIC", "^SOX")      # 일요일 성적표에서 한 줄로 압축하는 미국 지수


def _week_range(r: dict) -> str:
    """주간 고점·저점(종가 기준) 괄호. 값이 없으면 빈 문자열."""
    if r.get("week_high") is None or r.get("week_low") is None:
        return ""
    return f" (주간 고점 {_fmt_num(r['week_high'])}, 저점 {_fmt_num(r['week_low'])})"


def last_week_line(rows: list[dict]) -> str:
    """월요일 아침 '📊 지난주 코스피 … · 코스닥 … (12/18(금) 종가 대비)'. 기준 날짜가 없는 옛 스냅샷은 '(1주 전 대비)'."""
    parts, vs = [], []
    for r in rows:
        d = r.get("week_ago_date")
        parts.append(f"{r['name']} {_fmt_num(r['price'])} {_fmt_pct(r.get('change_pct'))}".rstrip())
        vs.append("" if r.get("change_pct") is None else f" ({basis_mod.week_vs(date.fromisoformat(str(d)[:10])) if d else '1주 전 대비'})")
    if len(set(vs) - {""}) <= 1:                             # 기준이 같으면 끝에 한 번만
        return "📊 지난주 " + " · ".join(parts) + max(vs, default="")
    return "📊 지난주 " + " · ".join(p + v for p, v in zip(parts, vs))


def sector_groups(rows: list[dict], n: int) -> list[tuple[str, list[dict]]]:
    """[(제목, 줄들)]: 제목의 방향과 화면에 찍히는 부호(소수 둘째 자리)가 같게. 0.00% 는 어느 쪽에도 넣지 않고, 빈 묶음은 뺌.
    모두 오른 날은 '오른'·'덜 오른', 모두 내린 날은 '덜 내린'·'내린' [실제: 12/27 주간 초안 '내린 업종' 아래 기술 +0.45%]."""
    known = [(float(f"{r['change_pct']:.2f}"), r) for r in rows if r.get("change_pct") is not None]
    known.sort(key=lambda x: x[1]["change_pct"], reverse=True)
    up, down = [r for v, r in known if v > 0], [r for v, r in known if v < 0]
    if not down:
        got = [("오른 업종", up[:n]), ("덜 오른 업종", up[n:][-n:][::-1])]
    elif not up:
        got = [("덜 내린 업종", down[:-n][:n]), ("내린 업종", down[-n:][::-1])]
    else:
        got = [("오른 업종", up[:n]), ("내린 업종", down[-n:][::-1])]
    return [(t, rs) for t, rs in got if rs]


def sector_lines(rows: list[dict], n: int = 2) -> list[str]:
    """미국 채널 업종 두 줄 (2027-01-01 [G]5): '강한'은 오른 업종만, '약한'은 내린 업종만. n개가 안 되면 '오른 업종 1개'처럼 개수로
    [실제: 1/1 미국장 마감 '강한 업종'에 필수소비재 -0.27%]."""
    out = []
    for title, rs in sector_groups(rows, n):
        if title in ("오른 업종", "내린 업종"):
            title = f"{title} {len(rs)}개" if len(rs) < n else "강한 업종" if title == "오른 업종" else "약한 업종"
        out.append(f"• {title}: " + " · ".join(f"{r['name']} {_fmt_pct(r.get('change_pct'))}" for r in rs))
    return out


def _fmt_pct(v):
    if v is None:
        return ""
    mark = "🔺" if v > 0 else "🔽" if v < 0 else ""
    return f"{mark}{v:+.2f}%"


def _fmt_level(v) -> str:
    """선물 가격: 소수 둘째 자리로 통일 (12/22 [5]: '28,003' → '28,003.00', S&P500 선물 7,406.75 와 같게)."""
    return "-" if v is None else f"{v:,.2f}"


FUTURES_ORDER = ("NQ=F", "ES=F")


def futures_line(rows: list[dict]) -> str:
    """'나스닥100 선물 26,533.00 🔺+0.16% · S&P500 선물 7,234.75 🔺+0.04% (미국 정규장 마감 06:00 이후)'. 없으면 ''."""
    fut = sorted([r for r in rows or [] if r.get("symbol") in FUTURES_ORDER and r.get("price") is not None],
                 key=lambda r: FUTURES_ORDER.index(r["symbol"]))
    if not fut:
        return ""
    vs = fut[0].get("vs")
    return " · ".join(f"{r['name']} {_fmt_level(r['price'])} {_fmt_pct(r.get('change_pct'))}" for r in fut) + (
        f" ({vs})" if vs else "")


EXPERT_MAX = 90


def expert_line(x: dict) -> str:
    """--no-ai 전문가 줄 (12/18 [H4]3): 앞의 '이름 회사 직함은/는'을 떼고, 길면 문장 끝이나 90자에서 자름
    [실제: 12/17 23:05 DM '키움증권 한지영: 한지영 키움증권 연구원은 …']."""
    q = (x.get("quote") or x.get("headline") or "").strip()
    name, firm = x.get("name", ""), x.get("firm", "")
    q = re.sub(rf"^[\"'“‘]?\s*(?:{re.escape(name)}\s*)?(?:{re.escape(firm)}\s*)?(?:{re.escape(name)}\s*)?"
               r"(?:수석|선임|책임)?\s*(?:연구원|이코노미스트|애널리스트|센터장|본부장|팀장|전략가|부장|파트장)?(?:은|는|이|가)?\s+", "", q)
    if len(q) > EXPERT_MAX:
        cut = max(q.rfind(e, 0, EXPERT_MAX) for e in (". ", "다. ", "다.", "고 ", ", "))
        q = q[:cut + 1].rstrip(" ,") if cut > 30 else q[:EXPERT_MAX].rstrip()
        q += "" if q.endswith(".") else "…"
    return f"• {firm} {name}: {q} ({x.get('source', '')})"


def no_price(r: dict) -> str:
    """12/16 [F]5: 가격이 없으면 등락률만 쓰지 않고 '가격 확인 못 함 (시세 MM/DD HH:MM)'."""
    pct = f" {_fmt_pct(r.get('change_pct'))}" if r.get("change_pct") is not None else ""
    return f"가격 확인 못 함 (시세 {r['as_of']}){pct}" if r.get("as_of") else f"가격 확인 못 함 (시세 시각 모름){pct}"


COMMODITY_SYMBOLS = {"CL=F", "BZ=F", "GC=F", "SI=F", "HG=F", "NG=F"}
DOLLAR_SYMBOLS = {"EWY"} | COMMODITY_SYMBOLS


def price_text(r: dict) -> str:
    """가격만 (단위 포함): '1,332.58원', '84.52달러', '4.88%'."""
    if yahoo.is_rate(r):
        return f"{_fmt_num(r.get('price'))}%"
    return _fmt_num(r.get("price")) + ("원" if r.get("symbol") == "KRW=X" else "달러" if r.get("symbol") in DOLLAR_SYMBOLS else "")


def _is_week_row(r: dict) -> bool:
    return r.get("basis") == "주간" or r.get("week_ago") is not None


def _rate_base(r: dict) -> str:
    if _is_week_row(r):       # 주간 줄은 섹션 제목에 기준(…대비)
        return ""
    try:
        d = date.fromisoformat(str(r.get("base_date") or r.get("prev_close_date") or "")[:10])
    except ValueError:
        return ""
    return f"{basis_mod.day_label(d)} 미국 종가 대비"


def _fmt_row(r: dict) -> str:
    """가격 + 등락. 금리는 bp(0.01%p) 단위."""
    if yahoo.is_rate(r):
        bp = r.get("change_bp")
        if bp is None:                       # 기준을 몰라 비운 변화 → 수준만
            return price_text(r)
        mark = "🔺" if bp > 0 else "🔽" if bp < 0 else ""
        base = _rate_base(r)
        if not base and not _is_week_row(r):   # 2027-01-01 [G]3: 기준 날짜를 모르면 변동폭을 쓰지 않음 (수준만)
            return price_text(r)
        # 12/29 [J]4: 브리핑마다 기준이 보이게 '12/24(목) 미국 종가 대비'
        return f"{_fmt_num(r.get('price'))}% ({mark}{bp:+.1f}bp" + (f" · {base}" if base else "") + ")"
    # 12/21 [6]: 원/달러 값엔 모든 섹션에서 '원'. 12/21 regen [K7]②: EWY 는 '125.38달러' [실제: 12/21 아침 수정 전 발송본]
    # 12/23 [7]: 원자재도 '달러' [실제: 사용자 전달 12/23 아침 'WTI 유가 84.52', '금 3,615.80']
    return f"{price_text(r)} {_fmt_pct(r.get('change_pct'))}" + (f" ({r['vs']})" if r.get("vs") else "")


def _fmt_usd(r: dict) -> str:
    """미국 종목: '182.30달러 🔺+2.10%' (가격 없으면 등락률만)."""
    price = f"{r['price']:,.2f}달러 " if r.get("price") is not None else ""
    return f"{price}{_fmt_pct(r.get('change_pct'))}".strip()


def _row_forms(r: dict) -> list[str]:
    """이 줄을 글에 쓰는 꼴 전부 (섹션마다 하나씩 씀)."""
    name, pct = r.get("name") or "", _fmt_pct(r.get("change_pct"))
    out = [f"{name} {_fmt_row(r)}"] if r.get("price") is not None else []
    if pct:
        out += [f"{name} {_fmt_usd(r)}", f"{name} {_fmt_level(r.get('price'))} {pct}", f"{name}({r.get('symbol')}) {pct}", f"{name} {pct}"]
    return out


def row_texts(r: dict, new: dict | None) -> list[tuple[str, str]]:
    """[(지금 값으로 쓴 조각, new 로 다시 쓴 조각 | '')]. 데이터 검사가 글에서 찾을 글자 (작성기와 같은 함수로 만듦)."""
    old = _row_forms(r)
    fresh = _row_forms(new) if new else []
    return list(dict.fromkeys(zip(old, fresh if len(fresh) == len(old) else [""] * len(old))))


def semis_note(semis: dict) -> str:
    """10:00 반도체 줄 끝 괄호: '(간밤 필라델피아 반도체 🔺+1.75%)'."""
    return f"({semis.get('session_label') or basis_mod.OVERNIGHT} 필라델피아 반도체 {_fmt_pct(semis['sox_change_pct'])})"


def turn_sentence(t: dict, when: str) -> str:
    """비상용 첫 인사의 전환 문구: '외국인이 12거래일 연속 순매도 뒤 장중 순매수로 돌아섰습니다.'"""
    return f"{josa.subject(t['actor'])} {t['days']}거래일 연속 {t['prev_side']} 뒤 {when}{t['side']}로 돌아섰습니다."


SCHEDULE_HEAD = re.compile(r"남은\s?일정|주요\s?일정|^\W*\s?일정|일정\s?\(|일정$")
HOLIDAY_ONLY = re.compile(r"휴장|폐장|성탄절|신정|설날|추석|연말")


CP_TOMORROW = re.compile(r"\d{1,2}/\d{1,2}|\d{1,2}:\d{2}|D-\d|내일\s?(?:새벽|오전|밤|장\s?(?:시작|초반|개장))|"
                         r"FOMC|CPI|PPI|PCE|GDP|ISM|PMI|JOLTS|ADP|고용|실업수당|소매판매|금리\s?결정|의사록|기자회견|연설|청문회|"
                         r"만기|휴장|폐장|배당락|실적\s?발표|상장|공모|입찰|선거|정상회담|리밸런싱|발표")


def tomorrow_point(line: str, snap: dict) -> bool:
    """12/29 [J]7 (종류 J): 마감 '내일 체크포인트' 줄에 내일 일정(날짜·시각·지표·실적) 또는 내일 확인할 데이터(DATA tomorrow_events 의
    이름)가 있나 [실제: 12/29 16:00 마감 세 줄이 모두 본문 반복(외국인 방향·장중 흐름·환율)]."""
    t = line if isinstance(line, str) else str((line or {}).get("text") or "")
    if CP_TOMORROW.search(t):
        return True
    names = [re.sub(r"^(?:(?:내일|\d{1,2}/\d{1,2})\([월화수목금토일]\)\s*)?(?:\d{1,2}:\d{2}\s*)?(?:\S+\s)?", "", str(e)).split(" (")[0]
             for e in (snap.get("tomorrow_events") or []) + (snap.get("upcoming_key") or [])]
    return any(len(n) >= 3 and n in t for n in names)


def week_rest_lines(snap: dict) -> list[str]:
    """12/28 [I]5 (종류 E): 마감 '👀 이번 주 남은 일정' 줄. 휴장뿐이거나 '⏳ 다가오는 주요 일정'·'📅 다음 거래일 일정'에 이미 쓰는
    일정은 빼고, 남는 게 없으면 [] → 섹션째 생략 [실제: 12/28 16:00 마감 이 섹션에 일정 없이 본문 요약 3줄]."""
    shown = {re.sub(r"\s", "", str(e)) for e in (snap.get("upcoming_key") or []) + (snap.get("tomorrow_events") or [])}
    rows = [x if isinstance(x, str) else str((x or {}).get("text") or "") for x in snap.get("week_rest_events") or []]
    return [r for r in rows if r and not HOLIDAY_ONLY.search(r) and re.sub(r"\s", "", r) not in shown]


class TemplateWriter:
    """숫자 줄은 모두 여기서 씀. slots 없으면 AI 없이 숫자만으로 만드는 비상용 초안, 있으면 AI 문장 칸(slots.resolve)을 끼워 넣음."""

    def write(self, snap: dict, mood: str, slots_: dict | None = None) -> str:
        kind = snap["kind"]
        text = self._us(snap, mood, slots_) if kind in US_MAX_CHARS else self._kr(snap, mood, slots_)
        text = finalize(text if slots_ is None else slots.arrange(text, kind), snap)
        text, notes = tidy.run(text, snap)                 # 2027-01-01 [C]: 정보 없는 체크포인트·일정 아닌 줄·세 번째 반복은 지움
        if re.search(re.escape(remarks.MARK) + r"\s*(?:\n|$)", text) and (slots_ or {}).get("remark") != remarks.MARK:
            r = remarks.pick(mood, path=remarks.file_for(kind), market="us" if kind in US_MAX_CHARS else "kr")
            text = text.replace(remarks.MARK, f"{remarks.MARK} {r}", 1)
            set_fact(snap, None, r, [], by_code=True)
        snap["tidy_notes"] = ((slots_ or {}).get("dropped") or []) + notes
        return text

    @staticmethod
    def _greeting(slots_, fallback: str) -> str:
        return (slots_ or {}).get("headline") or fallback

    @staticmethod
    def _remark(slots_, snap: dict, mood: str, body: str) -> str:
        """AI 문장이 있으면 그대로, 없으면 사실 후보의 코드 문장, 후보도 없으면 문장 모음 (숫자 없는 관점)."""
        if (slots_ or {}).get("remark"):
            return slots_["remark"]                     # 기록은 ClaudeWriter.write 가
        kind = snap["kind"]
        path, market = remarks.file_for(kind), "us" if kind in US_MAX_CHARS else "kr"
        r = ""
        if slots_ is None:
            cands, cut = facts.select(snap, body)
            r = cands[0].text if cands else ""
            set_fact(snap, cands[0] if cands else None, r, cut, by_code=True)
        r = r or remarks.pick(mood, path=path, market=market)
        if slots_ is None:
            remarks.add(r, path)
        return r

    @staticmethod
    def _section(lines: list[str], title: str, rows) -> None:
        rows = [r["line"] if isinstance(r, dict) else r for r in rows or []]
        if rows:
            lines += [f"\n{title}"] + [f"• {r}" for r in rows]

    def _kr_slots(self, snap: dict, s: dict) -> list[str]:
        """국내 종류의 AI 섹션과, 비상용엔 없던 대형주 흐름 (숫자는 코드)."""
        out: list[str] = []
        kind = snap["kind"]
        self._section(out, "📰 오전장을 움직인 재료", s.get("drivers"))
        self._section(out, "🔥 오늘의 특징주" if kind == "closing" else "🔥 특징주", s.get("features"))
        self._section(out, "🔥 오전 강세 종목", s.get("strong"))
        self._section(out, "🧊 오전 약세 종목", s.get("weak"))
        self._section(out, "🎙 전문가 시각", s.get("experts"))
        used = {r["name"] for r in s.get("features") or []}
        caps = [c for c in (snap.get("bigcap") or {}).get("candidates") or [] if c["name"] not in used][:4]
        if kind == "closing" and caps:
            self._section(out, "🏢 대형주 흐름", [" · ".join(f"{c['name']} {_fmt_pct(c['change_pct'])}" for c in caps)])
        title = {"morning": "🇰🇷 오늘 국장 체크포인트", "midday": "👀 오후장 체크포인트", "weekly": "👀 다음 주 경분이가 주목하는 포인트",
                 "closing": f"👀 {snap.get('checkpoint_title') or '내일 체크포인트'}"}.get(kind, "")
        if kind == "closing" and SCHEDULE_HEAD.search(title):
            self._section(out, title, week_rest_lines(snap))   # 12/28 [I]5: 일정 섹션은 코드가 일정 줄만 (없으면 섹션째 생략)
        elif kind == "closing":                                # 12/29 [J]7: 내일 일정·내일 확인할 데이터가 있는 줄만, 없으면 섹션째 생략
            self._section(out, title, [x for x in s.get("checkpoints") or [] if tomorrow_point(x, snap)])
        else:
            self._section(out, title, s.get("checkpoints"))
        return out

    def _kr(self, snap: dict, mood: str, slots_: dict | None = None) -> str:
        m = MOODS[mood]
        title = {"morning": "☀️ {d} 경분이 아침 브리핑", "early": "⏰ {d} 경분이 오전 장 시황 (10:00 기준)",
                 "midday": "🕧 {d} 경분이 오전장 브리핑 (12:30 기준)",
                 "closing": "🔔 {d} 경분이 마감시황",
                 "weekly": "🗓 {d} 경분이 주간 브리핑"}[snap["kind"]].format(
            d=_date_str(snap) + (f"({snap['weekday']})" if snap.get("weekday") else ""))
        greeting = WEEKLY_LINES[mood] if snap["kind"] == "weekly" else m["line"]
        us = snap.get("us_session") or {}
        if snap.get("week_start") and us.get("intraday"):
            greeting = "새로운 한 주가 시작됐습니다. 미국 증시는 지금 장이 열려 있습니다."
        elif snap.get("week_start"):
            greeting = f"새로운 한 주가 시작됐습니다. {us.get('label', '지난주')} 미국 증시는 {MONDAY_WORD[mood]} 마감했습니다."
        long_turn = next((t for t in snap.get("flow_turns") or [] if (t.get("days") or 0) >= 10), None)
        kospi = next((r for r in snap.get("kr_indexes") or [] if r.get("name") == "코스피"
                      and r.get("change_pct") is not None), None)
        if snap["kind"] in ("early", "midday", "closing") and long_turn and kospi:    # 12/23 [12]
            when = "장중 " if snap["kind"] != "closing" else ""
            greeting = f"코스피 {_fmt_pct(kospi['change_pct'])} 속에 {turn_sentence(long_turn, when)}"
        lines = [title, f"{m['emoji']} {self._greeting(slots_, greeting)}", ""]
        basis = snap.get("basis") or {}
        kr_prev = snap.get("kr_previous_session") or {}
        fallback = (snap.get("after_break") or {}).get("prev_day") or basis_mod.PREV      # 12/21 [5]
        prev_title = (f"🇰🇷 {kr_prev['label']} 국내 지수" if kr_prev else f"🇰🇷 {fallback} 국내 지수") + (
            f" ({basis['kr_previous']})" if basis.get("kr_previous") else "")
        prev_done = False
        if snap.get("global_markets"):
            closes = [r for r in snap["global_markets"] if r.get("basis") != "실시간" and r.get("section") != "kr_open"]
            lives = [r for r in snap["global_markets"] if r.get("basis") == "실시간" and r.get("section") != "kr_open"]
            kr_open = [r for r in snap["global_markets"] if r.get("section") == "kr_open"]
            title = ("🇺🇸 미국 장중" if us.get("intraday") else f"🇺🇸 {us['label']} 미국장") if us else "🌎 해외 시장"
            lines.append(title + (f" ({basis['us_close']})" if basis.get("us_close") else ""))
            lines += [f"• {r['name']} {_fmt_row(r)}" for r in closes]
            lines += [f"• {t}" for t in (slots_ or {}).get("issues") or []]
            if snap.get("kr_previous_close"):       # 12/22 [3]: 전일 국내 지수는 미국장 바로 뒤
                lines.append("\n" + prev_title)
                lines += [f"• {r['name']} {_fmt_row(r)}" for r in snap["kr_previous_close"]]
                prev_done = True
            if lives:
                has_cmd = any(r.get("symbol") in {"CL=F", "BZ=F", "GC=F", "SI=F", "HG=F", "NG=F"} for r in lives)
                lines.append(("\n💱 환율·원자재" if has_cmd else "\n💱 환율") + (f" ({basis['live']})" if basis.get("live") else ""))
                lines += [f"• {r['name']} {_fmt_row(r)}" for r in lives]
            if kr_open:
                kb = basis.get("kr_open") or basis.get("us_close")
                lines.append("\n🇰🇷 국장 출발 신호" + (f" ({kb})" if kb else ""))
                lines += [f"• {r['name']} {_fmt_row(r) if r.get('price') is not None else no_price(r)}"
                          for r in kr_open if r.get("symbol") not in FUTURES_ORDER]
                if futures_line(kr_open):
                    lines.append(f"• {futures_line(kr_open)}")
            lines.append("")
        now_basis = basis.get("kr_close") or basis.get("live")
        now_title = "📊 국내 지수" + (f" ({now_basis})" if now_basis else "")
        for key, label in (("kr_previous_close", prev_title), ("kr_indexes", now_title)):
            if snap.get(key) and not (key == "kr_previous_close" and prev_done):
                lines.append(label)
                lines += [f"• {r['name']} {_fmt_row(r)}" for r in snap[key]]
                if key == "kr_indexes":
                    lines += [f"• {h['text']}" for h in snap.get("market_halts") or []]
                lines.append("")
        # 발표 결과는 지수·환율 블록 뒤에: 앞에 두면 환율 줄이 '📢 발표 결과' 아래로 들어가 거짓 ❌ [실제: 2027-01-01 preview early·midday]
        rel_lines = []
        if snap.get("releases"):
            from . import releases as _rel
            rel_lines = ["📢 발표 결과"] + _rel.section_lines(snap["releases"]) + [""]
        if snap["kind"] not in ("early", "midday"):
            lines += rel_lines
        if snap.get("fx") and snap["kind"] in ("early", "midday"):
            # 10:00·12:30: 환율은 지수 블록 안에 한 줄 (💱 매크로 블록은 아침 몫)
            if lines and lines[-1] == "":
                lines.pop()
            lines += [f"• {r['name']} {_fmt_row(r)}" for r in snap["fx"]] + [""]
        elif snap.get("fx"):
            when = f" ({basis['live']})" if basis.get("live") else ""
            lines += [f"💱 {r['name']} {_fmt_row(r)}{when}" for r in snap["fx"]] + [""]
        mf = snap.get("morning_followup") or {}
        watch = {r["name"]: r for r in snap.get("watch_stocks") or []}
        if (mf.get("semis") or {}).get("stocks") and watch:
            # 10:00 핵심 테마: 간밤 필라델피아 반도체 ±2% → 반도체 대형주 한 줄 (지수 블록 안)
            if lines and lines[-1] == "":
                lines.pop()
            got = [f"{n} {_fmt_pct(watch[n]['change_pct'])}" for n in mf["semis"]["stocks"] if n in watch]
            lines += [f"• {' · '.join(got)} {semis_note(mf['semis'])}", ""]
        if snap["kind"] in ("early", "midday"):
            lines += rel_lines
        if (snap.get("since_morning") or {}).get("fx"):
            lines += ["🔄 아침 이후 달라진 점", f"• {snap['since_morning']['fx']['text']}"]
            if snap["since_morning"].get("signal"):
                lines.append(f"• {snap['since_morning']['signal']['text']}")
            for c in snap["since_morning"].get("flow_changes") or []:       # 12/23 [16]
                lines.append(f"• {c['text']}")
            lines.append("")
        # 12/21 [16]: 시장별 수급 블록 (주체마다 한 줄, 연속 흐름은 줄 끝 괄호, 일별 내역은 관리자 메시지에만)
        from .closingctx import flow_block_text
        if snap.get("flow_blocks"):
            if lines and lines[-1] != "":
                lines.append("")
            lines += flow_block_text(snap["flow_blocks"])
        lines += [f"🏛 {n}" for n in snap.get("flow_notes") or []]
        # P1-4 마감시황: 시세로 확인되는 사실이라 출처 없음
        paths = [v["text"] for v in (snap.get("intraday_path") or {}).values()]
        if paths:
            lines += ["\n📈 장중 흐름"] + [f"• {t}" for t in paths]
        theme = (snap.get("theme_outcome") or {}).get("lines") or []
        if theme:
            lines += ["\n🧩 오늘 테마의 결말"] + [f"• {t}" for t in theme[:3]]
        if snap.get("morning_vs_close"):
            lines.append(f"\n🌅 {snap['morning_vs_close']['text']}")
        lines += [f"🚨 {a['text']}" for a in snap.get("alert_outcome") or []]
        for name, rows in (snap.get("rankings") or {}).items():
            if "시가총액" in name or slots_ is not None:       # 순위 목록은 비상용에만 (AI 는 이유 있는 종목만)
                continue
            lines.append(f"\n{name}")
            lines += [f"• {r['name']} {_fmt_pct(r['change_pct'])}" for r in rows[:5]]
        if futures_line(snap.get("us_futures")) or snap.get("tonight_us"):
            lines.append("\n🌙 오늘 밤 미국장 미리보기" + (f" ({basis['tonight']})" if basis.get("tonight") else ""))
            if futures_line(snap.get("us_futures")):
                lines.append(f"• {futures_line(snap['us_futures'])}")
            if snap.get("tonight_us"):
                lines.append("• " + " · ".join(snap["tonight_us"]))
        if snap.get("disclosures"):
            lines.append("\n📌 주요 공시")
            lines += [f"• {d['company']} - {d['title']}" for d in snap["disclosures"][:5]]
        if slots_ is not None:
            lines += self._kr_slots(snap, slots_)
        elif snap.get("expert_views"):
            lines.append("\n🎙 전문가 시각 (관련 기사)")
            lines += [expert_line(x) for x in snap["expert_views"][:4]]
        if snap.get("week_start"):
            kr = [r for r in snap.get("last_week_kr") or [] if r.get("price") is not None]
            if kr:
                lines.append("\n" + last_week_line(kr))
            if snap.get("this_week_events"):
                lines.append("\n📅 이번 주 주요 일정")
                for day in snap["this_week_events"]:
                    _, mm, dd = day["date"].split("-")
                    lines += [f"• {int(mm)}/{int(dd)}({day['weekday']}) {item}" for item in day["items"]]
        if snap.get("calendar_failed"):
            lines += ["\n📅 일정", "• 일정을 불러오지 못했습니다"]         # 0건과 구분 (12/14 요청)
        if not snap.get("week_start"):
            if snap.get("today_events"):
                lines.append("\n📅 오늘 일정")
                lines += [f"• {e}" for e in snap["today_events"]]
            if snap.get("tomorrow_events"):
                lines.append("\n📅 " + (snap.get("tomorrow_title")
                                         or f"내일 일정 ({snap.get('tomorrow_label', '')})".replace(" ()", "")))
                lines += [f"• {e}" for e in snap["tomorrow_events"]]
            if snap.get("upcoming_key"):
                lines.append("\n⏳ 다가오는 주요 일정")
                lines += [f"• {e}" for e in snap["upcoming_key"]]
        if snap.get("missing_values") and (snap.get("reproduction") or snap.get("replay_of")):
            lines.append("\n⚠️ 재현에 쓸 그날 값이 없는 항목")
            lines += [f"• {m}: [실제 값 없음]" for m in snap["missing_values"]]
        if snap["kind"] == "weekly":
            lines += self._weekly(snap, slots_)
        lines.append(f"\n🐱 {remarks.MARK} {self._remark(slots_, snap, mood, "\n".join(lines))}")
        return "\n".join(lines)

    @staticmethod
    def _weekly(snap: dict, slots_: dict | None = None) -> list[str]:
        lines = []
        us = snap.get("us_last_session") or {}
        basis = snap.get("basis") or {}
        if us.get("indexes"):
            lines.append(f"🇺🇸 {basis_mod.us_title(us.get('session_date'))}" + (f" ({basis['us_close']})" if basis.get("us_close") else ""))
            lines += [f"• {r['name']} {_fmt_row(r)}" for r in us["indexes"]]
        fg = us.get("fear_greed")
        if fg:
            prev = [f"{label} {fg[k]}" for k, label in (("previous_close", basis_mod.PREV), ("previous_1_week", "1주 전"))
                    if fg.get(k) is not None]
            lines.append(f"• 공포·탐욕 지수 {fg['score']} ({fg['rating_kr']})" + (f" · {' · '.join(prev)}" if prev else ""))
        lines += [f"• {t}" for t in (slots_ or {}).get("issues") or [] if us.get("indexes")]
        sectors = us.get("sectors") or []
        if sectors:
            fmt = lambda r: f"• {r['name']}({r['symbol']}) {_fmt_pct(r['change_pct'])}"  # noqa: E731
            for title, rows in sector_groups(sectors, 3):
                lines.append(f"\n{'🔥' if title in ('오른 업종', '덜 내린 업종') else '🧊'} {title}")
                lines += [fmt(r) for r in rows]
        if us.get("bigtech"):
            lines.append("\n🏢 빅테크")
            items = [f"{r['name']} {_fmt_pct(r['change_pct'])}" for r in us["bigtech"]]
            lines += ["• " + " · ".join(items[i:i + 4]) for i in range(0, len(items), 4)]
        if snap.get("last_week"):
            lines.append("\n📊 지난주 성적표" + (f" ({basis['last_week']})" if basis.get("last_week") else ""))
            us = [r for r in snap["last_week"] if r.get("symbol") in US_WEEK_SYMBOLS]
            lines += [f"• {r['name']} {_fmt_row(r)}{_week_range(r)}" for r in snap["last_week"] if r not in us]
            if us:
                lines.append("• 미국: " + " · ".join(f"{r['name']} {_fmt_row(r)}" for r in us))
        if snap.get("last_week_live"):
            lines.append("\n💱 주간 환율·비트코인" + (f" ({basis['last_week_live']})" if basis.get("last_week_live") else ""))
            lines += [f"• {r['name']} {_fmt_row(r)}" for r in snap["last_week_live"]]
        wr = snap.get("week_review") or {}
        if wr:
            from .releases import body_line
            lines.append("\n🔁 지난주 돌아보기")
            lines += [f"• {body_line(t)}" for t in wr.get("releases") or []]
            lines += [f"• {h['text']}" for h in wr.get("halts") or []]
            lines += [f"• {f['text']}" for f in wr.get("flows") or []]
        lines.append("\n📅 다음 주 주요 일정")
        if snap.get("next_week_events_failed"):
            lines.append("• 일정을 불러오지 못했습니다")
        lines += [f"• {span} 경제지표: 일정을 불러오지 못했습니다" for span in snap.get("next_week_failed_days") or []]
        if snap.get("next_week_events"):
            for day in snap["next_week_events"]:
                _, mm, dd = day["date"].split("-")
                lines += [f"• {int(mm)}/{int(dd)}({day['weekday']}) {item}" for item in day["items"]]
        elif not snap.get("next_week_events_failed") and not snap.get("next_week_failed_days"):
            lines.append("• 확인된 주요 일정이 없습니다")              # 실제로 0건일 때만
        if snap.get("news"):
            lines.append("\n📰 읽어볼 기사")
            lines += [f"• {t}" for t in (slots_ or {}).get("reads") or [f"{n['title']} ({n['source']})" for n in snap["news"][:3]]]
        return lines

    @staticmethod
    def _us(snap: dict, mood: str, slots_: dict | None = None) -> str:
        """미국 채널 비상용(숫자만) 초안. 값은 모두 스냅샷 그대로, 없는 섹션은 생략."""
        kind, basis = snap["kind"], snap.get("basis") or {}
        d = _date_str(snap) + (f"({snap['weekday']})" if snap.get("weekday") else "")
        us, op = snap.get("us_session") or {}, snap.get("us_open") or {}
        idx = {r.get("symbol"): r for r in snap.get("us_indexes") or []}
        lines = []
        if kind == "us_weekly":
            return TemplateWriter._us_weekly(snap, mood, d, slots_)
        if kind == "us_close":
            lines.append(f"☀️ {d} 경분이 미국장 마감 브리핑")
            moves = [f"{idx[s]['name']} {_fmt_pct(idx[s].get('change_pct'))}" for s in ("^GSPC", "^IXIC")
                     if s in idx and idx[s].get("change_pct") is not None]
            who = f"{basis_mod.OVERNIGHT} 뉴욕증시는" if us.get("label") == basis_mod.OVERNIGHT else f"미국 {us.get('date', '')} 장은"
            greet = f"{who} {', '.join(moves)}로 마감했습니다." if moves else "미국 증시 마감 숫자를 정리했습니다."
            lines += [f"{MOODS[mood]['emoji']} {TemplateWriter._greeting(slots_, greet)}", ""]
            if idx:
                lines.append(f"🇺🇸 미국 {us.get('date', '')} 장 마감" + (f" ({basis['us_close']})" if basis.get("us_close") else ""))
                lines += [f"• {r['name']} {_fmt_row(r)}" for r in snap["us_indexes"]]
            watch = {r["name"]: r for r in snap.get("us_watch") or []}
            top = [watch[n] for n in snap.get("us_watch_top") or [] if n in watch]
            if top:
                lines.append("\n💎 빅테크·관심주" + (f" ({basis['us_close']})" if basis.get("us_close") else ""))
                why = {x["name"]: x["line"] for x in (slots_ or {}).get("watch_reasons") or []}
                lines += [f"• {why.get(r['name']) or r['name'] + ' ' + _fmt_usd(r)}" for r in top]
            sec = snap.get("us_sectors") or []
            if len(sec) >= 4:
                lines.append("\n🏢 업종" + (f" ({basis['us_close']})" if basis.get("us_close") else ""))
                lines += sector_lines(sec)
            macro = [r for r in snap.get("us_macro") or [] if r.get("price") is not None]
            if macro:
                lines.append("\n💵 금리·달러·원자재" + (f" ({basis['live']})" if basis.get("live") else ""))
                lines += [f"• {r['name']} {_fmt_row(r)}" for r in macro]
        else:
            closed = bool(op.get("closed"))
            lines.append(f"🌙 {d} 경분이 미국장 프리뷰 " + ("(미국 휴장)" if closed or not op.get("open_kst")
                                                          else f"(개장 {op['open_kst']})"))
            fl = futures_line(snap.get("us_futures"))
            fut = {r.get("symbol"): r for r in snap.get("us_futures") or [] if r.get("change_pct") is not None}
            parts = [f"{fut[s]['name']} {_fmt_pct(fut[s]['change_pct'])}" for s in FUTURES_ORDER if s in fut]
            greet = f"개장 전 지수 선물은 {', '.join(parts)}입니다." if parts else "개장 전 숫자를 정리했습니다."
            lines += [f"{MOODS[mood]['emoji']} {TemplateWriter._greeting(slots_, greet)}", ""]
            if fl:
                lines += ["📈 지수 선물" + (f" ({basis['live']})" if basis.get("live") else ""), f"• {fl}"]
            since = snap.get("futures_since_closing") or []        # 12/23 [3]
            if since:
                lines += ["\n🔄 국내 마감 때 대비"] + [f"• {x['text']}" for x in since]
        if snap.get("releases"):
            from . import releases as _rel
            lines += ["\n📢 " + ("발표 결과" if kind == "us_close" else "오늘 발표")] + _rel.section_lines(snap["releases"])
        if kind == "us_pre":
            pre = {r["name"]: r for r in snap.get("us_premarket") or []}
            top = [pre[n] for n in snap.get("us_premarket_top") or [] if n in pre]
            if top:
                lines.append("\n🌅 프리마켓" + (f" ({basis['premarket']})" if basis.get("premarket") else ""))
                lines += [f"• {r['name']} {_fmt_usd(r)}" for r in top]
            movers = snap.get("us_premarket_movers") or []        # 12/23 [1]
            if movers:
                lines.append("\n📰 프리마켓 재료")
                lines += [f"• {m['name']} {_fmt_pct(m['change_pct'])}"
                          + (f" - {m['reason']} ({m['source']})" if m.get("reason") and m.get("source") else "")
                          for m in movers]
            macro = [r for r in snap.get("us_macro") or [] if r.get("price") is not None]     # 12/23 [2]
            if macro:
                lines.append("\n💵 금리·달러" + (f" ({basis['live']})" if basis.get("live") else ""))
                lines += [f"• {r['name']} {_fmt_row(r)}" for r in macro]
            link = snap.get("kr_link")                              # 12/23 [4]
            if link and link.get("text"):
                lines += [f"\n🇰🇷 오늘 국내 장과 연결 ({link.get('basis', '')})".replace(" ()", ""), f"• {link['text']}"]
        TemplateWriter._section(lines, "🔥 특징주", [r for r in (slots_ or {}).get("features") or []
                                               if r["name"] not in {x["name"] for x in slots_.get("watch_reasons") or []}])
        events = list(snap.get("tonight_events") or [])
        # 12/21 [U2]: us_pre 는 제목에 개장 시각 → 일정이 있을 때만 섹션(첫 줄 개장). 수집 실패면 '📅 일정 / 일정을 불러오지 못했습니다'
        show_open = kind == "us_close" or bool(events)
        open_text = re.sub(r"^(\d{1,2}:\d{2}) 개장", r"\1 미국 정규장 개장", op.get("text") or "")     # 옛 스냅샷 '23:30 개장'
        items = ([open_text] if open_text and show_open else []) + events
        # 시각순: 'HH:MM …' 은 시각대로, 날짜가 붙은 다음 날 일정·'미국 휴장'은 뒤 (원래 순서 유지)
        items.sort(key=lambda t: (0, t[:5]) if re.match(r"\d\d:\d\d", t) else (1, ""))
        cal = [f"• {e}" for e in items]
        if snap.get("calendar_failed"):
            cal.append(f"• {CAL_FAILED}")
        if cal and kind == "us_pre" and not events:
            lines += ["\n📅 일정"] + cal
        elif cal:
            lines += ["\n📅 오늘 밤 일정" + (" (한국 시간)" if kind == "us_close" else " (한국 시간, 발표 전인 것만)")] + cal
        if kind == "us_pre" and snap.get("next_night_events"):     # 12/23 [5]
            lines += ["\n📅 내일 밤 일정 (한국 시간)"] + [f"• {e}" for e in snap["next_night_events"]]
        remark = TemplateWriter._remark(slots_, snap, mood, "\n".join(lines))
        lines.append(f"\n🐱 {remarks.MARK} {remark}")
        return "\n".join(lines)

    @staticmethod
    def _us_weekly(snap: dict, mood: str, d: str, slots_: dict | None = None) -> str:
        """미국 주간 비상용(숫자만) 초안: 주간 등락만, 없는 섹션은 생략."""
        basis = (snap.get("basis") or {}).get("us_week", "")
        wk = snap.get("us_week") or {}
        idx = {r.get("symbol"): r for r in snap.get("us_week_indexes") or []}
        tail = f" ({basis})" if basis else ""
        moves = [f"{idx[s]['name']} {_fmt_pct(idx[s].get('change_pct'))}" for s in ("^GSPC", "^IXIC")
                 if s in idx and idx[s].get("change_pct") is not None]
        greet = (f"지난주({wk.get('period', '')}) 미국 증시는 {', '.join(moves)}로 한 주를 마쳤습니다." if moves
                 else "지난주 미국 증시 숫자를 정리했습니다.")
        lines = [f"📅 {d} 경분이 미국 주간 브리핑", f"{MOODS[mood]['emoji']} {TemplateWriter._greeting(slots_, greet)}", ""]
        if idx:
            lines.append(f"🇺🇸 {wk.get('label', '')} 지수{tail}")
            lines += [f"• {r['name']} {_fmt_row(r)}" for r in snap["us_week_indexes"]]
        watch = snap.get("us_week_watch") or []
        if watch:
            lines.append(f"\n💎 빅테크·관심주 주간{tail}")
            lines += [f"• {r['name']} {_fmt_usd(r)}" for r in watch]
        sec = snap.get("us_week_sectors") or []
        if len(sec) >= 4:
            lines.append(f"\n🏢 업종 주간{tail}")
            lines += sector_lines(sec)
        macro = [r for r in snap.get("us_week_macro") or [] if r.get("price") is not None]
        if macro:
            lines.append(f"\n💵 금리·달러·원자재 주간{tail}")
            lines += [f"• {r['name']} {_fmt_row(r)}" for r in macro]
        TemplateWriter._section(lines, "📰 이번 주 이슈", (slots_ or {}).get("issues"))
        lines.append("\n📅 다음 주 미국 일정 (한국 시간)")
        if snap.get("next_week_events_failed"):
            lines.append("• 일정을 불러오지 못했습니다")
        elif snap.get("next_week_events"):
            for day in snap["next_week_events"]:
                dd = date.fromisoformat(day["date"])
                for it in day["items"]:
                    lines.append(f"• {dd.month}/{dd.day}({day['weekday']}) {it}")
        else:
            lines.append("• 확인된 주요 일정이 없습니다")
        remark = TemplateWriter._remark(slots_, snap, mood, "\n".join(lines))
        lines.append(f"\n🐱 {remarks.MARK} {remark}")
        return "\n".join(lines)

    def revise(self, draft: str, instruction: str, snap: dict | None = None) -> str:
        raise RuntimeError("AI 수정은 Claude API 키가 있어야 합니다. 직접 고친 전체 문장을 답장으로 보내주세요.")


def make_writer(settings):
    if settings.anthropic_api_key:
        return ClaudeWriter(settings.anthropic_api_key, settings.claude_model, settings.claude_effort,
                            getattr(settings, "claude_judge_model", None))
    log.warning("ANTHROPIC_API_KEY 가 없어 숫자만 들어간 비상용 초안으로 작성합니다.")
    return TemplateWriter()
