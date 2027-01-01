"""사용법
  python -m kyungbun run                       봇 실행 (서버에서 계속 켜두는 명령)
  python -m kyungbun check                     키 설정·데이터 출처 점검
  python -m kyungbun preview morning           실제 데이터로 초안만 만들어 화면에 출력 (발송 안 함)
  python -m kyungbun preview us_close --no-ai  🇺🇸 미국장 마감 브리핑 초안 (us_pre: 미국장 프리뷰)
  python -m kyungbun preview closing --offline 인터넷 없이 예시 데이터로 출력 (AI 키 있으면 AI 사용)
  python -m kyungbun regen 2026-12-07          그날 4개 브리핑을 새 코드로 다시 만들어 수정 전/후 비교 (관리자 DM)
  python -m kyungbun replaycheck 2026-12-07    스냅샷 원본 값 vs 재현 값 나란히 (AI·외부 요청 없음)
  python -m kyungbun flashreplay "2026-12-10 04:00"  그 시각 발표 지표의 자동 속보 ①② 를 실제 데이터로 재현 (발송 안 함)
  python -m kyungbun releasecheck "2026-12-18 07:40"  그 시각 브리핑의 '📢 발표 결과'를 실제 데이터로 재현 (AI 없음, 발송 안 함)
  python -m kyungbun daylog 2026-12-20 --kind weekly  그날 스냅샷·초안 상태·봇 로그 (읽기만)
  python -m kyungbun recheck --days 7             최근 7일 발송본을 지금 검증 규칙으로 재검사, 새로 실패한 것만 (읽기만, AI 없음)
  python -m kyungbun audit                        12/07 이후 저장본 전체를 오류 종류별로 검사 (읽기만, AI·외부 요청 없음)
  python -m kyungbun flashlog 2026-12-15          그날 지표 자동 속보 처리 기록 (발송·검수 요청·대상 아님, 게이트 통과 시각; 읽기만)
  python -m kyungbun remarks 2026-12-07 2026-12-13   그 기간 채널 발송본의 '경분이 한마디' 목록 (읽기만, AI·외부 요청 없음)
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date, datetime

from .config import ALL_KINDS, KINDS, ROOT, load_settings


def _nasdaq_once():
    """나스닥 1회 요청 결과 (빈 응답·오류를 그대로 보여 줌). 12/20·12/21·12/23 '응답 없음' 원인 확인용."""
    import time as _t
    from .sources import econcal
    t0 = _t.time()
    try:
        rows = econcal._get_once(econcal.ECON_URL, date.today())
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"{type(e).__name__}: {str(e)[:150]} ({_t.time() - t0:.1f}초)") from e
    return {"rows": len(rows), "seconds": round(_t.time() - t0, 1), "first": (rows or [{}])[0].get("eventName")}


def _krx_check():
    from .basis import is_trading_day
    from .sources import naver
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo
    now = _dt.now(ZoneInfo("Asia/Seoul"))
    d = now.date()
    if not is_trading_day(d) or now.strftime("%H:%M") < "15:45":
        return {"skip": f"{now:%m/%d %H:%M} 오늘 정규장 종가 전이거나 휴장 → 대조 건너뜀 (15:45 이후 다시)"}
    q, note = naver.krx_close("005930", d)
    if not q:
        raise RuntimeError(note or "KRX 종가 없음")
    return {"date": d.isoformat(), "price": q["price"], "change_pct": round(q["change_pct"], 2), "note": note[:80]}


def _bea_check():
    import re as _re
    import requests
    from . import flash
    feed = requests.get(flash.BEA_RSS, headers={"User-Agent": "Mozilla/5.0"}, timeout=15).text
    titles = _re.findall(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", feed)[:4]
    if not titles:
        raise RuntimeError("RSS 제목 없음: " + feed[:80])
    return titles


def cmd_preview(settings, kind: str, offline: bool, no_ai: bool):
    from .collect import build_snapshot
    from .mood import pick_mood
    from .writer import TemplateWriter, make_writer

    import os
    if no_ai:
        os.environ["KYUNGBUN_NO_AI"] = "1"                    # 12/16 [F]: 작성뿐 아니라 수집 중 판정도 Claude 호출 금지
    from . import aiguard
    if offline:
        snap = json.loads((ROOT / "tests" / "fixtures" / f"snapshot_{kind}.json").read_text(encoding="utf-8"))
    else:
        import os
        os.environ["KYUNGBUN_STAGES"] = "1"                   # 단계별 시작·끝 시각을 바로 출력 (시간 초과 원인 찾기)
        snap = build_snapshot(kind, settings)
    mood = pick_mood(snap, settings.mood_threshold_pct)
    writer = TemplateWriter() if (no_ai or aiguard.no_ai()) else make_writer(settings)
    if snap.get("errors"):
        print("※ 수집 실패:", *snap["errors"], sep="\n  ", file=sys.stderr)
    text = writer.write(snap, mood)
    print(text)
    from . import remarks, validate
    rem = remarks.extract(text)
    if rem:                                               # 12/14 [C]: 미리보기에서도 한마디 출처·검사 결과를 보이게
        print(f"\n[한마디] {'템플릿 문장 (--no-ai, AI 없음)' if no_ai else 'AI 작성'}: {rem}")
    text2, expert_notes, _ = validate.drop_failed_experts(text, snap)     # 12/21 [K6]: 대조 실패 전문가 줄만 빼기
    if expert_notes:
        print("\n".join(f"[✂️] {n}" for n in expert_notes))
        text = text2
    fails = validate.check(text, snap)                    # AI 판정(judge) 없이 규칙 검사만 (비용 없음)
    print("[검증] " + ("통과" if not fails else f"실패 {len(fails)}건"))
    for f in fails:
        print(f"  ❌ {f}")
    for w in validate.warnings(text, snap):
        print(f"  ⚠️ {w}")
    if snap.get("timings"):
        print("\n[단계별 소요 시간]")
        for t in snap["timings"]:
            print(f"  {t['start']} {t['stage']}: {t['sec']}초 ({t['status']})")
    for w in snap.get("calendar_warnings") or []:
        print(f"[검수 경고] {w}")
    if snap.get("ewy_price_check"):
        print(f"[{snap['ewy_price_check']}]")
    print(aiguard.summary())


def cmd_check(settings):
    from .sources import dart, experts, naver, news, yahoo

    ok = True

    def line(label, good, detail=""):
        nonlocal ok
        ok &= bool(good)
        print(f"{'✅' if good else '❌'} {label}" + (f"  — {detail}" if detail else ""))

    print("[설정]")
    line("TELEGRAM_BOT_TOKEN", settings.telegram_token)
    line("ADMIN_CHAT_ID", settings.admin_chat_id, "비었으면 봇 실행 후 /start 로 확인")
    line("CHANNEL_KR", settings.channel_kr)
    from . import channels
    us_ch = channels.channel_us(settings)
    print(f"{'✅' if us_ch else '➖'} 🇺🇸 미국 채널 (선택): " + (f"{us_ch} ({channels.source_of_us(settings)})" if us_ch
                                                       else "미설정 → 텔레그램에서 /setchannel us @아이디 (미국 초안은 승인 버튼 없이 초안까지만)"))
    line("ANTHROPIC_API_KEY", settings.anthropic_api_key)
    print(f"{'✅' if settings.dart_api_key else '➖'} DART_API_KEY (선택)")
    print(f"{'✅' if settings.naver_client_id and settings.naver_client_secret else '➖'} NAVER_CLIENT_ID/SECRET (선택, 전문가 시각)")

    print("\n[데이터 출처]")
    checks = [
        ("야후: S&P500", lambda: yahoo.quote("^GSPC")),
        ("야후: 원/달러", lambda: yahoo.quote("KRW=X")),
        ("네이버: 코스피 지수", lambda: naver.index_basic("KOSPI")),
        ("네이버: 코스피 수급", lambda: naver.index_trend("KOSPI")),
        ("네이버: 코스피 상승률 순위", lambda: naver.ranking("up", "KOSPI", 3)),
        ("네이버: 코스피 시총 순위", lambda: naver.ranking("marketValue", "KOSPI", 3)),
        ("구글뉴스: '코스피'", lambda: news.search("코스피")[:3]),
        # 12/23 저녁: 나스닥 응답 없음 원인(예외 종류·메시지), KRX 종가 대조, BEA 보도자료 목록 확인용
        ("나스닥: 경제지표 일정(오늘, 1회)", lambda: _nasdaq_once()),
        ("네이버+야후: 삼성전자 KRX 종가 대조", lambda: _krx_check()),
        ("BEA: 보도자료 RSS", lambda: _bea_check()),
    ]
    if settings.dart_api_key:
        checks.append(("DART 공시", lambda: dart.disclosures(settings.dart_api_key, date.today(), date.today(),
                                                             ["Y"], [], 3)))
    if settings.naver_client_id and settings.naver_client_secret:
        checks.append(("네이버 검색: 전문가 발언 기사", lambda: [
            f"{r['firm']} {r['name']}: {r['headline']}" for r in experts.parse_items(
                experts.search("증시 전망 연구원", settings.naver_client_id, settings.naver_client_secret))[:3]]))
    for label, fn in checks:
        try:
            result = fn()
            empty = not result or (isinstance(result, dict) and all(v is None for k, v in result.items()
                                                                    if k not in ("code", "name")))
            line(label, not empty, json.dumps(result, ensure_ascii=False, default=str)[:200])
        except Exception as e:  # noqa: BLE001
            line(label, False, f"{type(e).__name__}: {e}")

    print("\n[연결]")
    from . import aiguard
    if aiguard.no_ai():
        line("Claude API", True, "확인 건너뜀 (AI 호출 금지 모드 - 배포 뒤 점검·/run)")
    elif settings.anthropic_api_key:
        try:
            import anthropic
            m = anthropic.Anthropic(api_key=settings.anthropic_api_key).models.retrieve(settings.claude_model)
            line("Claude API", True, m.id)
        except Exception as e:  # noqa: BLE001
            line("Claude API", False, f"{type(e).__name__}: {e}")
    if settings.telegram_token:
        import asyncio

        from telegram import Bot

        async def tg():
            async with Bot(settings.telegram_token) as bot:
                me = await bot.get_me()
                line("텔레그램 봇", True, f"@{me.username}")
                if settings.channel_kr:
                    try:
                        chat = await bot.get_chat(settings.channel_kr)
                        member = await bot.get_chat_member(chat.id, me.id)
                        line("채널 관리자 권한", member.status == "administrator",
                             f"{chat.title} / 봇 상태: {member.status}")
                    except Exception as e:  # noqa: BLE001
                        line("채널 연결", False, f"{e} (봇을 채널 관리자로 추가했는지 확인)")
                if us_ch:                       # 미국 채널: 관리자·게시 권한 (미설정이면 확인 안 함, 실패로 치지 않음)
                    try:
                        chat = await bot.get_chat(us_ch)
                        member = await bot.get_chat_member(chat.id, me.id)
                        line("🇺🇸 미국 채널 관리자·게시 권한",
                             member.status == "administrator" and getattr(member, "can_post_messages", None) is True,
                             f"{chat.title} / 봇 상태: {member.status} / 게시 권한: {getattr(member, 'can_post_messages', None)}")
                    except Exception as e:  # noqa: BLE001
                        line("🇺🇸 미국 채널 연결", False, f"{e} (봇을 미국 채널 관리자로 추가했는지 확인)")
        try:
            asyncio.run(tg())
        except Exception as e:  # noqa: BLE001
            line("텔레그램 봇", False, f"{type(e).__name__}: {e}")

    print("\n" + ("모두 정상이다옹! 🐱" if ok else "❌ 표시된 항목을 확인하세요."))
    return 0 if ok else 1


def main(argv=None):
    p = argparse.ArgumentParser(prog="kyungbun", description="경분이네 국내주식 브리핑 봇")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="봇 실행")
    sub.add_parser("check", help="설정·데이터 출처 점검")
    sub.add_parser("setkey", help=".env 의 키 바꾸기 (nano 없이)")
    pv = sub.add_parser("preview", help="초안 미리보기 (발송 안 함)")
    pv.add_argument("kind", choices=ALL_KINDS)
    pv.add_argument("--offline", action="store_true", help="예시 데이터 사용")
    pv.add_argument("--no-ai", action="store_true", help="AI 없이 숫자만")
    rg = sub.add_parser("regen", help="그날 브리핑 4개를 새 코드로 다시 만들어 수정 전/후 비교")
    rg.add_argument("day", type=date.fromisoformat, help="예: 2026-12-07")
    rg.add_argument("--no-ai", action="store_true", help="AI 없이 숫자만 (비용 없음)")
    rg.add_argument("--no-dm", action="store_true", help="관리자 DM 없이 화면에만")
    rg.add_argument("--no-refetch", action="store_true", help="일정·주간 성적표를 다시 받지 않음")
    rg.add_argument("--market", choices=("kr", "us"), default="kr", help="us: 미국 채널 브리핑(us_close·us_pre)만 다시 만들기")
    rc = sub.add_parser("replaycheck", help="스냅샷 원본 값과 재현 값을 나란히 비교 (AI·외부 요청 없음)")
    rc.add_argument("day", type=date.fromisoformat, help="예: 2026-12-07")
    rc.add_argument("--kind", default="morning", choices=ALL_KINDS)
    fr = sub.add_parser("flashreplay", help="지표 자동 속보 ①② 를 실제 데이터로 재현 (발송 안 함)")
    fr.add_argument("when", help="발표 시각(KST), 예: '2026-12-10 04:00'")
    rc2 = sub.add_parser("recheck", help="최근 N일 채널 발송본을 지금 검증 규칙으로 다시 검사 (새로 실패한 것만 표시, 읽기만)")
    rc2.add_argument("--days", type=int, default=7)
    sub.add_parser("replaykinds", help="브리핑 종류별 최신 실제 스냅샷 1개씩 새 코드로 재현 (읽기만, AI·외부 요청 없음)")
    af = sub.add_parser("autofixcheck", help="초안 원본·내 수정·발송본을 비교해 자동 수정이 고침/보류/놓침 중 무엇이었을지 셈 (읽기만, AI 없음)")
    af.add_argument("--days", type=int, default=14)
    sub.add_parser("weekstats", help="지난주 검증 실패·경고·수동 수정 유형별 집계 (읽기만, AI 없음)")
    au = sub.add_parser("audit", help="저장된 스냅샷·초안·발송본 전체를 불변 조건으로 검사해 오류 종류별로 셈 (읽기만, AI·외부 요청 없음)")
    au.add_argument("--since", type=date.fromisoformat, default=None, help="기본 2026-12-07")
    au.add_argument("--json", default="", help="자동 배포 비교용 결과 파일")
    rk = sub.add_parser("releasecheck", help="그 시각 브리핑의 발표 결과 섹션 재현 (AI 없음, 발송 안 함)")
    rk.add_argument("when", help="수집 시각(KST), 예: '2026-12-18 07:40'")
    fl = sub.add_parser("flashlog", help="그날 지표 자동 속보 처리 기록 (읽기만, AI·외부 요청 없음)")
    fl.add_argument("day", type=date.fromisoformat, help="예: 2026-12-15")
    rm = sub.add_parser("remarks", help="기간 안 채널 발송본의 '경분이 한마디' 목록 (톤 분석용, 읽기만)")
    rm.add_argument("start", type=date.fromisoformat)
    rm.add_argument("end", type=date.fromisoformat)
    rm.add_argument("--check", action="store_true", help="한마디 구조 검사(감정 짐작·권유 어미·같은 끝맺음)를 발송본에 적용 (AI 없음)")
    dl = sub.add_parser("daylog", help="그날 스냅샷·초안 상태·봇 로그로 브리핑이 어디까지 갔는지 (읽기만)")
    dl.add_argument("day", type=date.fromisoformat, help="예: 2026-12-20")
    dl.add_argument("--kind", default=None, choices=KINDS)
    cs = sub.add_parser("cost", help="AI 비용 기록: 추정 잔액, 용도별 하루 평균, 판정 모델 바꾸기 전후 비교 (AI 호출 없음)")
    cs.add_argument("--days", type=int, default=7)
    sub.add_parser("usearn", help="미국 빅테크 실적 속보 문구를 최근 실제 발표분으로 재현 (AI 없음, 발송 안 함)")
    bl = sub.add_parser("blog", help="네이버 블로그 초안 + 교차검증을 화면에 출력 (저장·발송 안 함)")
    bl.add_argument("kind")
    bl.add_argument("day")
    bl.add_argument("--no-ai", action="store_true", help="AI 없이 숫자와 고정 문장만")
    args = p.parse_args(argv)

    if args.cmd == "setkey":
        from .setkey import main as setkey_main
        setkey_main()
        return

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = load_settings()

    if args.cmd == "run":
        from .bot import run
        from .botlog import setup_file_log
        setup_file_log()                    # /log 명령이 읽는 파일 (data/logs/bot.log)
        run(settings)
    elif args.cmd == "check":
        sys.exit(cmd_check(settings))
    elif args.cmd == "preview":
        cmd_preview(settings, args.kind, args.offline, args.no_ai)
    elif args.cmd == "regen":
        if args.no_ai:
            import os
            os.environ["KYUNGBUN_NO_AI"] = "1"
        from .regen import run as regen_run
        from .writer import TemplateWriter, make_writer
        from .config import US_KINDS
        from .regen import KINDS4
        regen_run(settings, args.day, TemplateWriter() if args.no_ai else make_writer(settings),
                  dm=not args.no_dm, refetch=not args.no_refetch, kinds=US_KINDS if args.market == "us" else KINDS4)
    elif args.cmd == "usearn":
        from .us_earnings import replay_text
        print(replay_text(settings))
    elif args.cmd == "replaycheck":
        from .replaycheck import report
        print(report(settings, args.day, args.kind))
    elif args.cmd == "flashreplay":
        from .flash import replay
        print(replay(settings, args.when))
    elif args.cmd == "daylog":
        from .daylog import run as daylog_run
        print(daylog_run(args.day, args.kind))
    elif args.cmd == "recheck":
        from .recheck import run as recheck_run
        print(recheck_run(args.days))
    elif args.cmd == "replaykinds":
        from .replaykinds import run as kinds_run
        print(kinds_run(settings))
    elif args.cmd == "autofixcheck":
        from .autofixcheck import run as autofix_run
        print(autofix_run(args.days, datetime.now(settings.tz).date()))
    elif args.cmd == "weekstats":
        from .weekstats import report as stats_report
        print(stats_report(datetime.now(settings.tz).date()))
    elif args.cmd == "audit":
        from .audit import main as audit_main
        print(audit_main(settings, args.since, args.json))
    elif args.cmd == "releasecheck":
        from .releases import replay_text
        print(replay_text(settings, args.when))
    elif args.cmd == "flashlog":
        from .flash import flashlog_report
        print(flashlog_report(settings, args.day))
    elif args.cmd == "remarks":
        from . import remarks
        rows = remarks.sent_between(args.start, args.end)
        print(f"채널 발송본 한마디 {len(rows)}개 ({args.start} ~ {args.end}, data/drafts.json 최근 200개 안에서)")
        if args.check:
            print(remarks.check_report(rows))
        else:
            for r in rows:
                print(f"{r['date']} {r['kind']:<8} [{r['mood']}] {r['remark']}")
    elif args.cmd == "cost":
        from . import usage
        print(usage.report(settings.raw.get("budget") or {}, args.days, settings.claude_judge_model))
        from . import blog
        print("\n" + blog.cost_report())
    elif args.cmd == "blog":
        from . import blog
        from .writer import make_writer
        try:
            r = blog.generate(args.kind, date.fromisoformat(args.day), settings, None if args.no_ai else make_writer(settings), keep=False)
        except blog.NoMaterial as e:
            print(e)
            return
        print(f"{blog.report_text(r)}\n\n{blog.SEP}\n{r['text']}")


if __name__ == "__main__":
    main()
