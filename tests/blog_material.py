"""블로그 시험용 발송본 만들기.

저장소에는 12/21·12/22·12/24 마감 발송본 원문이 없다(서버 data/drafts.json 에만 있음). 그래서 실제 시세·수급 값
[실제: tests/fixtures/blog_market_202612.json = 네이버·야후 2026-12-27 조회]을 운영 코드(TemplateWriter)에 넣어 발송본 '형식'의 글을 만든다.
수급은 네이버 확정치라 실제 발송본(16:00 집계)의 금액과 다르다. 특징주·체크포인트·일정 문장은 [임의].
"""
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from kyungbun import closingctx, state, streaks
from kyungbun.basis import WEEKDAYS
from kyungbun.writer import TemplateWriter

KST = ZoneInfo("Asia/Seoul")
M = json.loads((Path(__file__).parent / "fixtures" / "blog_market_202612.json").read_text(encoding="utf-8"))
HOL = ["2026-12-25"]
US_NAMES = (("^GSPC", "S&P500"), ("^IXIC", "나스닥"), ("^DJI", "다우"), ("^SOX", "필라델피아 반도체"))


def load(d):
    f = M["flows"].get(d.isoformat())
    return f and {c: {k: v for k, v in x.items() if k != "date"} for c, x in f.items()}


def save_states():
    for d in M["flows"]:
        state.update(date.fromisoformat(d), closing_flows=load(date.fromisoformat(d)))


def closing(day, **slot):
    iso = day.isoformat()
    flows = load(day)
    turns = closingctx.flow_turns(day, flows, HOL, load, live=False)
    snap = {"kind": "closing", "as_of": f"{iso}T16:01:00+09:00", "date": iso, "weekday": WEEKDAYS[day.weekday()],
            "basis": {"kr_close": f"{day.month}/{day.day} 15:30 마감", "live": "15:30 서울 종가"},
            "kr_indexes": [{"name": n, "code": c, "price": M["index"][iso][c][0], "change_pct": M["index"][iso][c][2]}
                           for n, c in (("코스피", "KOSPI"), ("코스닥", "KOSDAQ"))],
            "fx": [{"name": "원/달러 환율", "symbol": "KRW=X", "price": M["fx_yahoo_1530"][iso], "change_pct": -0.28}] if iso in M["fx_yahoo_1530"] else [],  # 등락률 [임의]
            "flow_blocks": closingctx.flow_blocks(flows, streaks=closingctx.flow_streaks(day, flows, HOL, load),
                                                  other=closingctx.other_streak(day, flows, None, HOL, load), turns=turns),
            "flow_turns": turns}
    # 특징주·이유·체크포인트·일정 [임의]
    slot = {"headline": "", "remark": "오늘도 수고하셨습니다.", "features": [{"name": "가나전자", "line": "가나전자 🔺+7.10% - 신제품 공개 (임의일보)"}],
            # 12/29 [J]7: 마감 내일 체크포인트는 내일 일정·데이터가 있는 줄만 남음 → 그런 줄로 [임의]
            "checkpoints": ["22:30 미국 실업수당 발표 뒤 외국인 수급", "다음 거래일 장 시작 원/달러 1,330원선", "FOMC 의사록 공개 뒤 반도체 대형주"], **slot}
    return TemplateWriter().write(snap, "up", slot)


def us_rows(session):
    days = sorted(M["yahoo"]["^GSPC"])
    prev, iso = days[days.index(session.isoformat()) - 1], session.isoformat()
    return [f"• {n} {M['yahoo'][s][iso]:,.2f} {'🔺' if M['yahoo'][s][iso] > M['yahoo'][s][prev] else '🔽'}"
            f"{(M['yahoo'][s][iso] / M['yahoo'][s][prev] - 1) * 100:+.2f}%" for s, n in US_NAMES]


def morning(day):
    return "\n".join([f"☀️ {day.month}/{day.day}({WEEKDAYS[day.weekday()]}) 경분이 아침 브리핑", "🙂 좋은 아침입니다.", "", "🇺🇸 간밤 미국장",
                      *us_rows(day - timedelta(days=1)), "", "🇰🇷 국장 출발 신호", "• 한국 ETF(EWY) 127.34달러 🔺+2.19%",   # [실제: 야후 EWY 12/23]
                      "", "⏳ 다가오는 주요 일정", "• 1/8(금) 22:30 🇺🇸 미국 비농업 고용"])                                       # [임의]


def draft(kind, day, text, hm="16:05", **kw):
    at = datetime.fromisoformat(f"{day}T{hm}:00+09:00")
    return {"id": f"{kind}{day}{hm}", "kind": kind, "text": text, "created_at": at.isoformat(), "status": "published", **kw}


def write_drafts(path, rows):
    path.write_text(json.dumps({r["id"]: r for r in rows}, ensure_ascii=False), encoding="utf-8")


def deps(**kw):
    """교차검증 조회를 실제 값 파일로 대신함."""
    names = {"KOSPI": 0, "KOSDAQ": 1}
    return {"naver_index_rows": lambda code, d: {x: {"close": v[code][0], "pct": v[code][2]} for x, v in M["index"].items() if code in names},
            "naver_fx": lambda d: M["fx_naver"].get(d.isoformat()), "yahoo_fx": lambda d: M["fx_yahoo_1530"].get(d.isoformat()),
            "yahoo_closes": lambda s, tz: {date.fromisoformat(x): v for x, v in M["yahoo"][s].items()},
            "naver_flows": lambda code, d: {a: load(d)[code][k] for a, k in streaks.INVESTORS3} if load(d) else None,
            "saved_flows": lambda d: state.load(d).get("closing_flows"), **kw}
