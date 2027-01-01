"""텔레그램 봇: 정해진 시각에 브리핑 초안을 만들어 운영자에게 검수 요청 → 승인 시 채널 발송."""
from __future__ import annotations

import asyncio
import contextlib
import os
import time
import json
import logging
import re
import subprocess
from datetime import date, datetime, timedelta, time as dtime

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, Update
from telegram.ext import (Application, ApplicationBuilder, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, filters)

from . import alerts, autofix, autosend, channels, citations, events, flash, regen, repeat, sentlog, stockflow, usage, validate, quickedit
from . import daystate, invariants, ledger, us_earnings
from . import blog, us_calendar
from .blog_bot import OFF as BLOG_OFF, TICK_SECONDS as BLOG_TICK, BlogMixin
from .collect import build_snapshot, save_snapshot
from .config import ALL_KINDS, ASSETS_DIR, DATA_DIR, KIND_LABEL, KINDS, MARKET_FLAG, ROOT, US_KINDS, Settings, market_of
from .basis import is_trading_day
from .mood import MOODS, pick_mood
from .review import CANCELLED, EXPIRED, PENDING, PUBLISHED, SUPERSEDED, Draft, DraftStore
from .sources import naver, yahoo
from .writer import TemplateWriter, finalize, make_writer

log = logging.getLogger(__name__)
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)

HELP = """🐱 경분이 비서 사용법

/run morning  — 아침 브리핑 지금 만들기
/run early    — 오전 장 시황 브리핑(10:00) 지금 만들기
/run midday   — 오전장 브리핑(12:30) 지금 만들기
/run closing  — 마감시황 지금 만들기
/run weekly   — 일요일 주간 브리핑(지난주 마지막 미국장 + 다음 주 일정) 지금 만들기
/run us_close — 🇺🇸 미국장 마감 브리핑 지금 만들기 (미국 채널)
/run us_pre   — 🇺🇸 미국장 프리뷰 지금 만들기 (미국 채널)
/run us_weekly — 🇺🇸 미국 주간 브리핑 지금 만들기 (토요일 10:00 정기)
/setchannel us @아이디 — 🇺🇸 미국 채널 설정 (봇이 그 채널 관리자·게시 권한이어야 함, 재시작 없이 바로 적용)
/status       — 봇 상태, 현재 커밋·마지막 배포, 오늘 일정, 검수 대기 초안
/deploy       — GitHub 최신 코드 지금 배포 (원래는 2분마다 자동)
/regen [날짜] [us] — 그날 브리핑을 새 코드로 다시 만들어 비교 보고서 받기 (날짜 생략 시 오늘, 예: /regen 2026-12-07 · 미국: /regen 12/18 us)
/replaycheck [날짜] [종류] — 스냅샷 원본 값과 재현 값 나란히 (AI·외부 요청 없음, 기본 아침. 예: /replaycheck 2026-12-07)
/log [분] — 최근 N분(기본 30분) 봇 로그 중 시작·중지·수정·오류 줄 (키·토큰은 가림)
/alertlog [날짜] [시작] [끝] — 장중 속보 점검 기록 (시각·지수 등락률·점검 간격·속보 감지 시간. 예: /alertlog 12/9 15:00 15:25)
/autosend on|off|status — 브리핑 초안 마감 자동 발송 켜기·끄기·상태 (재시작 뒤에도 유지. 한 건만 멈추려면 초안의 '이번 건 자동 발송 중지' 버튼)
/autopause    — 주요 지표 자동 속보 즉시 끄기 (/autoresume 으로 다시 켜기)
/sourcecheck  — 지표 속보 출처(연준·BLS·노동부·한국은행·나스닥) 응답 여부와 응답 시간
/flashlog [날짜] — 그날 지표 속보 기록 (게이트별 통과 시각, 출처가 잡힌 시각, 발송·무음 여부)
/sources [날짜] [종류] — 브리핑 줄마다 쓴 기사 (언론사·제목·발행·수집 시각·링크, 24시간 넘은 기사 ⚠️). 생략하면 가장 최근 발송본. 예: /sources 12/9 closing
/blog <종류> [날짜] — 네이버 블로그 초안 만들기 + 교차검증 (예: /blog kr_close 2026-12-24)
/blogcheck <종류> [날짜] — 저장된 블로그 초안을 지금 다시 검증만
/blogon <종류> · /blogoff <종류> — 블로그 자동 초안 켜기·끄기 (kr_close weekly calendar release us_close kr_corp bigtech outlook)
/pause        — 자동 일정 잠시 멈춤 (휴가 등)
/resume       — 자동 일정 다시 시작
/id           — 내 텔레그램 ID 확인

📅 일정 관리 (아침·주간 브리핑에 들어갑니다)
/event 12-10 22:30 미국 CPI 발표  — 일정 추가
/events       — 앞으로 2주 일정 보기
/delevent 12-10 1  — 12/10의 1번 일정 삭제

초안 수정 방법 (초안 메시지에 '답장'으로 보내기)
• 고친 전체 문장을 보내면 → 그 내용으로 교체
• 느낌표(!)로 시작하면 → AI에게 수정 요청
  예) !더 짧게 줄여줘
  예) !삼성전자 내용은 빼줘
• AI 없이 고치기 (한 줄에 하나, 여러 줄 가능 · 못 찾으면 아무것도 안 바꿈):
  = 바꿀 문구 → 새 문구     (문자 그대로 바꾸기)
  + 기준 문구 >> 추가할 문구 (그 줄 끝에 덧붙이기)
  - 지울 문구               (그 문구가 있는 줄 삭제)"""


def parse_day(arg: str, today: date) -> date | None:
    """'' → 오늘, '2026-12-07' 또는 '12-07' / '12/7' → 그 날짜."""
    arg = (arg or "").strip()
    if not arg or arg in ("오늘", "today"):
        return today
    m = re.fullmatch(r"(?:(\d{4})[-/.])?(\d{1,2})[-/.](\d{1,2})", arg)
    if not m:
        return None
    try:
        return date(int(m[1] or today.year), int(m[2]), int(m[3]))
    except ValueError:
        return None


BUSY_FILE = DATA_DIR / "producing"
NO_US_CHANNEL = "미국 채널 미설정: /setchannel us @아이디"
ET = us_calendar.ET


@contextlib.contextmanager
def producing(kind: str):
    """작성 중 표시 (자동 배포가 보고 재시작을 미룸). 여러 작업이 겹쳐도 마지막 것이 끝날 때 지움."""
    _busy.append(kind)
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        BUSY_FILE.write_text(json.dumps({"kind": kind, "started_ts": time.time(), "pid": os.getpid()}), encoding="utf-8")
    except OSError:
        log.warning("작성 중 표시 파일을 쓰지 못함")
    try:
        yield
    finally:
        _busy.remove(kind)
        if not _busy:
            BUSY_FILE.unlink(missing_ok=True)


_busy: list[str] = []


@contextlib.asynccontextmanager
async def _async_producing(kind: str):
    with producing(kind):
        yield


def _chunks(text: str, limit: int = 3900) -> list[str]:
    """텔레그램 한 메시지 한도(4096자) 안으로 줄 단위로 나눔."""
    out, cur = [], ""
    for line in text.splitlines():
        if cur and len(cur) + len(line) + 1 > limit:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n{line}" if cur else line[:limit]
    return out + ([cur] if cur else [])


def replay_label(snap: dict | None) -> str:
    """'🧪 스냅샷 재현: 12/7 07:45 데이터' (재현 초안이 아니면 빈 문자열)."""
    if not snap or not snap.get("replay_of"):
        return ""
    m = re.match(r"\d{4}-(\d{2})-(\d{2}) (\d{2}:\d{2})", str(snap.get("as_of", "")))
    when = f"{int(m[1])}/{int(m[2])} {m[3]}" if m else snap.get("as_of", "?")
    return f"🧪 스냅샷 재현: {when} 데이터"


def deploy_info() -> dict:
    """현재 커밋, 마지막 배포 기록(data/deploy_state.json), 자동 배포 타이머 상태. 정해진 명령만 실행."""
    def run(*args):
        try:
            r = subprocess.run(list(args), cwd=ROOT, capture_output=True, text=True, timeout=10)
            return r.stdout.strip()
        except Exception:  # noqa: BLE001
            return ""
    try:
        st = json.loads((DATA_DIR / "deploy_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    timer = run("systemctl", "is-active", "kyungbun-deploy.timer")
    return {"commit": run("git", "log", "-1", "--format=%h %s (%cd)", "--date=format:%m/%d %H:%M") or "알 수 없음",
            "last_deploy": (st.get("last_deploy") or "기록 없음")[:16].replace("T", " "),
            "last_result": st.get("last_result") or "-",
            "timer": "켜짐" if timer == "active" else f"꺼짐({timer or '미설치'})"}


class BriefingBot(BlogMixin):
    def __init__(self, settings: Settings):
        self.s = settings
        self.store = DraftStore()
        self.writer = make_writer(settings)
        self.paused = False
        self.started_at = datetime.now(settings.tz)
        self._regen_lock = asyncio.Lock()
        self._sending: set[str] = set()             # 지금 채널로 보내는 중인 초안 (승인 버튼과 마감 예약이 겹쳐도 한 번만)
        self.snap_dir = DATA_DIR / "snapshots"      # 테스트 모드 재현용 원본 스냅샷 위치

    # ---------- 공통 ----------
    def _is_admin(self, update: Update) -> bool:
        """관리자(ADMIN_CHAT_ID)가 자기 1:1 대화에서 보낸 것만 허용. 나머지는 무시하고 로그만 남김."""
        user, chat = update.effective_user, getattr(update, "effective_chat", None)
        ok = bool(user and self.s.admin_chat_id and user.id == self.s.admin_chat_id
                  and (chat is None or chat.id == self.s.admin_chat_id))
        if not ok:
            text = getattr(getattr(update, "message", None), "text", None) or getattr(
                getattr(update, "callback_query", None), "data", "")
            log.warning("관리자 아닌 요청 무시: user=%s chat=%s %r", getattr(user, "id", None),
                        getattr(chat, "id", None), str(text)[:40])
        return ok

    def _now(self) -> datetime:
        return datetime.now(self.s.tz)

    async def _tell_admin(self, bot, text: str, **kw):
        if self.s.admin_chat_id:
            return await bot.send_message(self.s.admin_chat_id, text, link_preview_options=NO_PREVIEW, **kw)

    def channel_for(self, kind: str) -> str:
        """kind 의 발송 채널 (국내: CHANNEL_KR, 미국: data/channels.json → CHANNEL_US). 비었으면 ''."""
        return channels.channel_for(self.s, kind)

    NO_DEADLINE = "마감 없음 (다음 초안이 올 때까지 수정·승인 가능)"

    def auto_publish(self, kind: str) -> bool:
        sc = self.s.briefings.get(kind)
        return bool(sc and sc.auto_publish_on_timeout)

    def blockers(self, d: Draft, now: datetime | None = None, firing: bool = False) -> list[str]:
        """마감에 자동 발송하지 않을 이유들 (비면 발송). 검사를 통과한 지금 버전만 나감 (autosend.blockers)."""
        return autosend.blockers(d, scheduled=self.auto_publish(d.kind), channel=self.channel_for(d.kind), paused=self.paused, now=now or self._now(), firing=firing)

    def deadline_text(self, d: Draft, now: datetime | None = None) -> str:
        """12/24 [1]: 승인 마감으로 자동 취소하지 않음. 검사를 통과한 자동 발송 종류만 마감 시각에 발송."""
        if not self.blockers(d, now):
            return f"{self._kst(d.deadline)} 자동 발송 예정 (그 전에 승인·수정·중지 가능)"
        return self.NO_DEADLINE

    def _kst(self, iso: str) -> str:
        """마감 시각을 한국 시각으로 (미국 프리뷰 마감은 뉴욕 시각으로 저장돼 있음)."""
        at, now = datetime.fromisoformat(iso).astimezone(self.s.tz), self._now()
        return f"{at:%H:%M}" if at.date() == now.date() else f"{at:%m/%d %H:%M}"

    def arm_deadline(self, job_queue, d: Draft) -> None:
        """자동 발송 종류의 이 기능이 만든 초안만 마감 job. 통과 여부는 마감 때 그때의 글로 다시 봄 (그 사이 고칠 수 있음)."""
        if job_queue is None or not self.auto_publish(d.kind) or d.test or d.off_window or not autosend.get(d.id).get("v"):
            return
        when = datetime.fromisoformat(d.deadline)
        if when > self._now():
            # 예약 라이브러리 기본값은 1초만 늦어도 건너뜀 → autosend.GRACE 안이면 실행 (그보다 늦으면 on_deadline 이 보내지 않고 알림)
            job_queue.run_once(self.on_deadline, when=when, data=d.id, name=f"deadline-{d.id}",
                               job_kwargs={"misfire_grace_time": int(autosend.GRACE.total_seconds())})

    async def supersede(self, bot, d: Draft) -> list[str]:
        """12/24 [1]: 같은 종류(국내·미국 브리핑)의 새 초안이 오면 이전 검수 대기 초안을 '다음 초안으로 대체됨'으로 정리하고 한 줄 알림.
        지표 속보·실적 속보는 사건마다 따로라 대체하지 않음."""
        if d.kind not in ALL_KINDS:
            return []
        gone = []
        for old in self.store.pending():
            if old.id == d.id or old.kind != d.kind:
                continue
            old.status = SUPERSEDED
            self.store.update(old)
            gone.append(old.id)
            if old.preview_message_id and self.s.admin_chat_id:
                with contextlib.suppress(Exception):
                    await bot.edit_message_reply_markup(chat_id=self.s.admin_chat_id, message_id=old.preview_message_id,
                                                        reply_markup=None)
        if gone:
            await self._tell_admin(bot, f"♻️ 이전 {KIND_LABEL[d.kind]} 초안 " + ", ".join(f"#{g}" for g in gone)
                                   + f" → 다음 초안(#{d.id})으로 대체됨")
        return gone

    def late_note(self, d: Draft, now: datetime | None = None) -> str:
        """원래 마감이 지났거나 시간대 밖 /run 초안이면 승인 전 확인 문구, 아니면 ''."""
        now = now or self._now()
        late = datetime.fromisoformat(d.deadline) <= now
        if not (late or d.off_window):
            return ""
        snap = self._load_snapshot(d) or {}
        asof = str(snap.get("as_of") or "")
        try:                                 # 데이터 시점 = 스냅샷 as_of ('2026-12-24 10:00 KST'), 없으면 작성 시각
            at = datetime.strptime(asof[:16], "%Y-%m-%d %H:%M").replace(tzinfo=self.s.tz)
        except ValueError:
            at = datetime.fromisoformat(d.created_at)
        hm = f"{at:%H:%M}" if at.date() == now.date() else f"{at:%m/%d %H:%M}"
        mins = max(0, int((now - at).total_seconds() // 60))
        why = "정해진 시간대 밖 /run 초안" if d.off_window and not late else "원래 승인 마감이 지난 초안"
        return f"⚠️ 작성 {mins}분 전 데이터({hm} 기준)입니다 ({why}). 한 번 더 누르면 채널로 발송합니다."

    def _kb(self, d: Draft) -> InlineKeyboardMarkup:
        return self._keyboard(d, bool(self.channel_for(d.kind)), stop=not self.blockers(d))

    @staticmethod
    def _keyboard(d: Draft, can_send: bool = True, stop: bool = False) -> InlineKeyboardMarkup:
        """버튼에 초안 버전을 넣음: 승인·다시 쓰기는 가장 최근 미리보기 버튼만 유효.
        can_send=False(미국 채널 미설정): 승인 버튼 대신 설정 안내 버튼."""
        first = (InlineKeyboardButton("🧪 테스트(발송 불가)", callback_data=f"test:{d.id}") if d.test
                 else InlineKeyboardButton("✅ 승인·발송", callback_data=f"ok:{d.id}:{d.version}") if can_send
                 else InlineKeyboardButton(NO_US_CHANNEL, callback_data=f"nochan:{d.id}"))
        return InlineKeyboardMarkup([[
            first,
            InlineKeyboardButton("🔄 다시 쓰기", callback_data=f"re:{d.id}:{d.version}"),
            InlineKeyboardButton("❌ 취소", callback_data=f"no:{d.id}"),
        ], [InlineKeyboardButton("📎 출처 보기", callback_data=f"src:{d.id}")],
            *([[InlineKeyboardButton("🛑 이번 건 자동 발송 중지", callback_data=f"stop:{d.id}:{d.version}")]] if stop else [])])

    @staticmethod
    def _revise_failed_keyboard(d: Draft) -> InlineKeyboardMarkup:
        row = [] if d.test else [InlineKeyboardButton("✅ 원본으로 승인", callback_data=f"ok:{d.id}:{d.version}")]
        row += [InlineKeyboardButton("✏️ 같은 요청으로 다시 수정", callback_data=f"rv:{d.id}"),
                InlineKeyboardButton("❌ 취소", callback_data=f"no:{d.id}")]
        return InlineKeyboardMarkup([row])

    async def _send_preview(self, bot, d: Draft, errors: list[str] | None = None, meter: usage.Meter | None = None,
                            human: bool = False):
        """meter: 이 초안을 만들 때 쓴 Claude 호출 합계 (검증용 판정 호출도 여기에 더해짐).
        human: 관리자가 답장으로 직접 고친 글 → 다시 검사만 하고 코드가 손대지 않음."""
        if d.kind == "flash":
            await self._send_flash_preview(bot, d)
            return
        if d.kind == "us_earn":
            await self._send_us_earn_preview(bot, d)
            return
        meter = meter or usage.Meter()
        snap0 = self._load_snapshot(d)
        # 근거 없는 종목 수급·순위 주장('외국인 순매수 1위' 등)은 지우고 내역을 남김 (네이버 종목별 투자자 데이터 대조)
        d.text, d.flow_notes = stockflow.fix(d.text, snap0)
        with usage.metering(meter):    # 새 초안·재작성·수정 때마다 다시 검증
            # 12/21 [K6]: 전문가 대조 실패는 초안 전체를 막지 않고 그 사람 줄만 빼고 다시 검증
            d.text, notes, judge = validate.drop_failed_experts(d.text, snap0, getattr(self.writer, "judge_experts", None))
            d.expert_notes = notes
            # 2027-01-01: 검사 → 코드 자동 수정 → 재검사 (최대 3회). AI 판정은 첫 검사에서 한 번만 묻고 다시 씀
            snap = self._load_snapshot(d)
            fixed = await asyncio.to_thread(autofix.run, d.text, snap, d.mood, judge,
                                            getattr(self.writer, "judge_attribution", None), d.kind in ALL_KINDS and not (human or d.test))      # 지표·실적 속보는 예전처럼 검사만
            d.text, d.checks = fixed.text, fixed.fails
            if fixed.snap_changed:                              # 한마디를 코드 문장으로 바꿈 → 근거(remark_fact)도 저장
                with open(d.snapshot_path, "w", encoding="utf-8") as f:
                    json.dump(snap, f, ensure_ascii=False, indent=1)
            d.sources = citations.match(d.text, snap)           # 줄별 기사 출처 (/sources · 📎 출처 보기)
            d.warnings = validate.warnings(d.text, snap)
        d.seen_checks = list(dict.fromkeys([*(d.seen_checks or []), *fixed.first, *d.checks]))
        d.seen_warnings = list(dict.fromkeys([*(d.seen_warnings or []), *d.warnings]))
        try:                           # 크레딧 추정 잔액이 $1 아래면 하루 한 번 알림
            b = usage.balance(self.s.raw.get("budget") or {}, self._now())
            if usage.should_alert(b, self._now().date()):
                await self._tell_admin(bot, "⚠️ API 크레딧 추정 잔액이 부족하다옹\n" + usage.balance_line(b)
                                       + "\n(기록 기준 추정치. 실제 잔액은 Anthropic Console 에서 확인)")
        except Exception as e:  # noqa: BLE001
            log.warning("budget check: %s", e)
        try:                           # 12/24 [11]: 네이버 검색 API 하루 4,000건(한도 5,000) 넘으면 하루 한 번 알림
            from . import naver_usage
            if naver_usage.should_alert():
                await self._tell_admin(bot, "⚠️ 네이버 검색 API 오늘 호출이 "
                                       f"{naver_usage.count():,}건으로 알림 기준 {naver_usage.ALERT_AT:,}건을 넘었다옹 "
                                       f"(하루 한도 {naver_usage.DAILY_LIMIT:,}건)")
        except Exception as e:  # noqa: BLE001
            log.warning("naver usage check: %s", e)
        info = [f"{MARKET_FLAG[market_of(d.kind)]} 📝 [검수 요청] {KIND_LABEL[d.kind]} 초안 (#{d.id})"]
        fix_info, fixes = self._fix_lines(d, snap0)
        d.version += 1                    # 새 미리보기 = 새 버전 (이전 버전 버튼은 무효)
        auto = self._judge_auto(d, fixed, human)
        info += self._auto_lines(d, fixed)
        info += fix_info                                   # 맨 위: ❌ 목록 + 바로 붙여넣을 답장 명령 (안정화 3단계)
        replay = replay_label(self._load_snapshot(d))
        if replay:
            info.insert(0, replay)
        if d.off_window:
            sc = self.s.briefings[d.kind]
            snap = self._load_snapshot(d) or {}
            src = (f"{snap['replay_of']} 스냅샷(그 시각 데이터)" if snap.get("replay_of") else "실시간 데이터")
            info.append(f"• 🕘 정해진 시간대({sc.collect:%H:%M}~{sc.deadline:%H:%M}) 밖 /run 초안: 발송 가능 "
                        f"(승인 때 '작성 N분 전 데이터' 경고 뒤 한 번 더 누르면 발송). 데이터: {src}, 시점 {snap.get('as_of', '?')}.")
            info.append(f"• 데이터 고르기: 지금 실시간 데이터로 새로 → /run {d.kind} live · 오늘 그 시각 스냅샷으로 → /run {d.kind}")
            if validate.REPRO_MARK in d.text or "[실제 값 없음]" in d.text:
                info.append(f"• 🚫 이 초안엔 스냅샷에 없던 값('[실제 값 없음]')이 있어 그대로는 발송 불가 → 답장으로 그 줄을 지우거나 /run {d.kind} live")
        if d.test:
            sc = self.s.briefings[d.kind]
            snap = self._load_snapshot(d) or {}
            src = (f"{snap['replay_of']} 스냅샷 재현" if snap.get("replay_of")
                   else "실시간 데이터(/run … live)")
            zone = " 뉴욕 시간" if sc.tz is not None and str(sc.tz) != str(self.s.tz) else ""
            info.append(f"• 🧪 테스트 모드: 정해진 시간대({sc.collect:%H:%M}~{sc.deadline:%H:%M}{zone}"
                        f"{', 일요일' if d.kind == 'weekly' else ', 토요일' if d.kind == 'us_weekly' else ', 미국 개장일' if d.kind in US_KINDS else ', 개장일'}) 밖 실행 → 채널 발송 버튼을 껐습니다. "
                        f"데이터: {src}, 시점 {snap.get('as_of', '?')}.")
        info += [
                f"• 경분이 표정: {MOODS[d.mood]['label']}",
                f"• 승인 마감: {self.deadline_text(d)}"]
        if d.note:
            info.append(f"• ⚠️ {d.note}")
        if not d.test and not self.channel_for(d.kind):
            info.append(f"• 🚫 {NO_US_CHANNEL} (설정 전에는 초안까지만, 승인 버튼 없음)" if market_of(d.kind) == "us"
                        else "• 🚫 CHANNEL_KR 이 .env 에 없어 발송할 수 없습니다")
        if not d.checks:
            info.append("• ✅ 발송 전 검증 통과")
        if d.expert_notes:
            info += [f"• ✂️ {n}" for n in d.expert_notes[:6]]
        if d.flow_notes:
            info.append("• ✂️ 근거 없는 수급·순위 주장을 지웠습니다 (네이버 종목별 투자자 데이터 대조):")
            info += [f"   - {n}" for n in d.flow_notes[:6]]
        dedup = (self._load_snapshot(d) or {}).get("sent_filter_notes") or []
        if dedup:
            info.append("• 🧹 오늘 발송 이력 반영:")
            info += [f"   - {n}" for n in dedup[:6]]
        audit = (self._load_snapshot(d) or {}).get("expert_audit") or []
        if audit:
            info.append("• 🎙 전문가 점검:")
            info += [f"   - {a}" for a in audit[:6]]
        try:
            for n in daystate.notices(datetime.fromisoformat(d.created_at).date(), d.kind)[:8]:
                info.append(f"• ✏️ {n}" if not n.startswith("  ") else f"   -{n[1:]}")
        except Exception:  # noqa: BLE001
            log.exception("daystate notices failed")
        snap_notes = (self._load_snapshot(d) or {}).get("review_notes") or []
        if snap_notes:
            info.append("• 👀 확인 필요 (발송은 막지 않음):")
            info += [f"   - {n}" for n in snap_notes[:6]]
        daily = [x for blk in ((self._load_snapshot(d) or {}).get("flow_blocks") or {}).values() for x in blk.get("daily") or []]
        if daily:                       # 12/21 [16]: 연속 흐름 일별 내역은 채널 본문에서 빼고 검수 메시지에만
            info.append("• 📒 수급 연속 흐름 일별 내역 (채널 본문엔 안 씀):")
            info += [f"   - {x}" for x in daily[:8]]
        if errors:
            info.append(f"• 데이터 수집 실패 {len(errors)}건 (해당 정보는 빠짐): " + "; ".join(errors)[:600])
        info.append("• 고치려면 아래 초안에 답장하세요 (! 로 시작하면 AI 수정 · AI 없이: '= 바꿀 → 새', '+ 기준 >> 추가', '- 지울 문구')")
        info.append(meter.line())
        old_preview = d.preview_message_id
        *front, last = _chunks("\n".join(info))            # 텔레그램 한 메시지 4,096자 제한
        heads = [await self._tell_admin(bot, x) for x in [*front, last]]
        m0 = await self._tell_admin(bot, fixes) if fixes else None      # 명령만 담은 메시지: 길게 눌러 복사 → 초안에 답장
        m2 = await self._tell_admin(bot, d.text, reply_markup=self._kb(d))
        d.admin_message_ids += [m.message_id for m in (*heads, m0, m2) if m]
        if m2:
            d.preview_message_id = m2.message_id
        self.store.update(d)
        if auto and not m2:                                  # 미리보기를 못 보낸 글은 자동 발송하지 않음
            autosend.put(d.id, **{"pass": None, "held": ["검수용 미리보기를 보내지 못함"]})
        if old_preview and old_preview != d.preview_message_id and self.s.admin_chat_id:
            with contextlib.suppress(Exception):            # 이전 버전 버튼 지우기 (실패해도 버전 검사로 막힘)
                await bot.edit_message_reply_markup(chat_id=self.s.admin_chat_id, message_id=old_preview, reply_markup=None)

    def _judge_auto(self, d: Draft, fixed: autofix.Result, human: bool) -> dict | None:
        """이 버전의 자동 발송 판정을 기록. 기능 배포 전 초안(기록 없음)은 그대로 둠. 반환: 통과 표시."""
        if not autosend.get(d.id).get("v"):
            return None
        held = list(fixed.held)
        if "비상 초안" in d.note and not human:
            held.append("AI 작성 실패로 숫자만 넣은 비상 초안")
        ok = None if held else {"sha": autosend.sha(d.text), "version": d.version}
        kw = {"held": held, "wait": "", "pass": ok}
        if not human and "text" not in autosend.get(d.id):    # 자동 수정까지 끝난 첫 글 (내 수정과 나누어 세려고)
            kw["text"] = d.text
        autosend.put(d.id, **kw)
        return ok

    def _auto_lines(self, d: Draft, fixed: autofix.Result) -> list[str]:
        """검수 요청 맨 위: 자동 발송 통과/보류와 예정 시각, 자동 수정 전 → 후."""
        out = []
        if self.auto_publish(d.kind) and not d.test:
            why = self.blockers(d)
            held = autosend.get(d.id).get("held") or []
            if not why:
                out.append(f"• 🤖 자동 발송: ✅ 통과 → {self._kst(d.deadline)} 발송 예정")
            else:
                rest = [w for w in why if w not in held and not w.startswith("검증 실패")]
                out.append(f"• 🤖 자동 발송: ⏸ 보류 (직접 승인은 가능) - {' / '.join(rest) or f'이유 {len(held)}건'}")
                more = [h for h in held if not h.startswith("❌")]          # ❌ 는 바로 아래 '검증 실패' 목록에 그대로 있음
                out += [f"   - {h[:160]}" for h in more[:8]] + ([f"   - 외 {len(more) - 8}건"] if len(more) > 8 else [])
        if fixed.steps:
            out.append(f"• 🔧 코드 자동 수정 {len(fixed.steps)}건 (전 → 후, AI 호출 없음):")
            for x in fixed.steps[:8]:
                out.append(f"   - {x.old[:90] or '(없던 줄)'} → {x.new[:90] or '삭제'}\n     까닭: {x.why[:90]}")
            if len(fixed.steps) > 8:
                out.append(f"   - 외 {len(fixed.steps) - 8}건")
        return out

    @staticmethod
    def _fix_lines(d: Draft, snap: dict | None) -> tuple[list[str], str]:
        """검수 요청 맨 위 줄: 실패 ❌·경고 ⚠️ 목록, 그리고 확실히 고칠 수 있는 것만 모은 답장 명령."""
        try:
            fixes = invariants.commands(d.text, validate.find(d.text, snap or {}))
        except Exception:  # noqa: BLE001 - 명령을 못 만들어도 검수 요청은 나가야 함
            log.exception("fix commands failed")
            fixes = ""
        out = []
        if d.checks:
            out.append(f"• 🚫 발송 전 검증 실패 {len(d.checks)}건 (자동 발송 안 함, 확인 후 직접 승인):")
            out += [f"   ❌ {c}" for c in d.checks[:12]]
        if d.warnings:
            out.append(f"• ⚠️ 경고 {len(d.warnings)}건 (발송은 막지 않음, 참고용):")
            out += [f"   - {w}" for w in d.warnings[:8]]
        if fixes:
            out.append(f"• 📋 고칠 값이 확실한 {len(fixes.splitlines())}건은 바로 아래 메시지를 복사해 초안에 답장하면 고쳐집니다")
        return out, fixes

    async def _send_flash_preview(self, bot, d: Draft):
        """지표 속보 검수 요청: 게이트 결과(G1~G5)와 본문. 수정·답장 뒤에도 G4·G5 를 다시 봄."""
        snap = self._load_snapshot(d) or {}
        if d.version == 0:          # 처음: 자동 발송을 막은 게이트 실패 항목
            d.checks = [f"{g}: {why}" for g, ok, why in snap.get("gates") or [] if not ok]
        else:                       # 답장·AI 수정본: 금지 표현(G4)·숫자 대조(G5) 다시
            d.checks = [f"{g}: {why}" for g, ok, why in flash.reaction_gates(d.text, snap.get("nums") or []) if not ok]
        d.warnings = []
        info = [f"{MARKET_FLAG['kr']} 📝 [검수 요청] {KIND_LABEL['flash']} (#{d.id})",
                f"• 자동 발송 대신 검수 요청으로 전환한 이유: {snap.get('reason', '게이트 실패')}",
                f"• 승인 마감: {self.deadline_text(d)}"]
        info += [f"   {'✅' if ok else '🚫'} {g}: {why}" for g, ok, why in (snap.get("gates") or [])]
        if d.checks and d.version:
            info.append("• 🚫 수정본 검증 실패: " + "; ".join(d.checks))
        info.append("• 고치려면 아래 초안에 답장하세요 (! 로 시작하면 AI 수정 · AI 없이: '= 바꿀 → 새', '+ 기준 >> 추가', '- 지울 문구')")
        old_preview = d.preview_message_id
        d.version += 1
        m1 = await self._tell_admin(bot, "\n".join(info))
        m2 = await self._tell_admin(bot, d.text, reply_markup=self._kb(d))
        d.admin_message_ids += [m.message_id for m in (m1, m2) if m]
        if m2:
            d.preview_message_id = m2.message_id
        self.store.update(d)
        if old_preview and old_preview != d.preview_message_id and self.s.admin_chat_id:
            with contextlib.suppress(Exception):
                await bot.edit_message_reply_markup(chat_id=self.s.admin_chat_id, message_id=old_preview, reply_markup=None)

    async def _send_us_earn_preview(self, bot, d: Draft):
        """미국 빅테크 실적 속보 검수 요청 (규칙 문구, AI 없음). 수정본은 원래 숫자 밖 숫자·면책 빠짐을 검사."""
        snap = self._load_snapshot(d) or {}
        d.checks = us_earnings.check(d.text, snap.get("nums") or [])
        d.warnings = []
        info = [f"{MARKET_FLAG['us']} 📝 [검수 요청] {KIND_LABEL['us_earn']} (#{d.id})",
                f"• EPS 출처: {snap.get('source', '?')}"
                + (" (기사 기준이라 꼭 확인)" if not str(snap.get("source", "")).startswith("나스닥") else ""),
                "• 시간외 주가: " + ("야후 시간외 시세" if snap.get("post") else "값 없음 → 줄 생략"),
                f"• 승인 마감: {self.deadline_text(d)}"]
        if not self.channel_for(d.kind):
            info.append(f"• 🚫 {NO_US_CHANNEL} (설정 전에는 초안까지만, 승인 버튼 없음)")
        info.append(f"• 🚫 검증 실패: {'; '.join(d.checks)}" if d.checks else "• ✅ 숫자 대조 통과")
        info.append("• 고치려면 아래 초안에 답장하세요 (AI 수정 없음 · '= 바꿀 → 새', '- 지울 문구')")
        old_preview = d.preview_message_id
        d.version += 1
        m1 = await self._tell_admin(bot, "\n".join(info))
        m2 = await self._tell_admin(bot, d.text, reply_markup=self._kb(d))
        d.admin_message_ids += [m.message_id for m in (m1, m2) if m]
        if m2:
            d.preview_message_id = m2.message_id
        self.store.update(d)
        if old_preview and old_preview != d.preview_message_id and self.s.admin_chat_id:
            with contextlib.suppress(Exception):
                await bot.edit_message_reply_markup(chat_id=self.s.admin_chat_id, message_id=old_preview, reply_markup=None)

    def _load_snapshot(self, d: Draft) -> dict | None:
        try:
            with open(d.snapshot_path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError, TypeError):
            return None

    # ---------- 브리핑 만들기 ----------
    def in_window(self, kind: str, now: datetime) -> bool:
        """정해진 발송 시간대인가: 수집 15분 전 ~ 승인 마감, 개장일(주간은 일요일)."""
        sc = self.s.briefings[kind]
        if kind in US_KINDS:                   # 미국: 예약 시간대(us_pre 는 뉴욕 시간)에서 판단, 미국 휴장일만 건너뜀
            tz = sc.tz or self.s.tz
            local = now.astimezone(tz)
            start = (datetime.combine(local.date(), sc.collect, tz) - timedelta(minutes=15)).time()
            return self.us_day_ok(now, kind) and start <= local.time().replace(tzinfo=None) <= sc.deadline
        day_ok = now.weekday() == 6 if kind == "weekly" else is_trading_day(now.date(), self.s.extra_holidays)
        start = (datetime.combine(now.date(), sc.collect, self.s.tz) - timedelta(minutes=15)).time()
        return day_ok and start <= now.time().replace(tzinfo=None) <= sc.deadline

    def us_day_ok(self, now: datetime, kind: str = "") -> bool:
        """미국 브리핑 실행일: 지금의 뉴욕 날짜가 미국 개장일 (us_close 06:30 KST = 뉴욕 전날 16:30 → 방금 마감한 세션).
        한국 공휴일과 무관. 미국 주간(us_weekly)은 한국 토요일 + 그 주(월~금)에 미국 세션이 하루라도 있었을 때."""
        if kind == "us_weekly":
            if now.astimezone(self.s.tz).weekday() != 5:
                return False
            us = self.s.us or {}
            last = us_calendar.last_closed_session(now, us.get("extra_holidays") or [], us.get("early_close") or [])
            return (now.astimezone(self.s.tz).date() - last).days <= 5
        return us_calendar.is_us_trading_day(now.astimezone(ET).date(), (self.s.us or {}).get("extra_holidays") or [])

    def next_run_kst(self, kind: str, now: datetime) -> datetime | None:
        """미국 일정 다음 실행 시각(한국 시간). 미국 휴장일은 건너뜀."""
        sc = self.s.briefings.get(kind)
        if not sc:
            return None
        tz = sc.tz or self.s.tz
        day = now.astimezone(tz).date()
        for i in range(10):
            at = datetime.combine(day + timedelta(days=i), sc.collect, tz)
            if at > now and self.us_day_ok(at, kind):
                return at.astimezone(self.s.tz)
        return None

    async def produce(self, kind: str, bot, job_queue, manual: bool = False, source: str = ""):
        """브리핑 만들기. 만드는 동안 data/producing 을 두어 자동 배포가 재시작을 미루게 함."""
        with producing(kind):
            return await self._produce(kind, bot, job_queue, manual, source)

    async def _produce(self, kind: str, bot, job_queue, manual: bool = False, source: str = ""):
        """source: '' = 시간대 안이면 실시간, 밖이면 오늘 그 시간대 스냅샷 재현 / 'live' = 실시간 강제(테스트)
        / 'YYYY-MM-DD' = 그날 스냅샷 재현(테스트)."""
        now = self._now()
        if not manual:
            if self.paused:
                log.info("paused: skip %s", kind)
                return
            if kind == "weekly":
                if now.weekday() != 6:  # 주간 브리핑은 일요일에만
                    return
            elif kind in US_KINDS:
                if not self.us_day_ok(now, kind):
                    log.info("미국 휴장일: skip %s", kind)
                    return
            elif not is_trading_day(now.date(), self.s.extra_holidays):
                log.info("휴장일: skip %s", kind)
                return
        off_window = manual and not self.in_window(kind, now)
        # 12/24 [2]: 시간대 밖 /run(오늘 스냅샷·live)도 발송 가능. 다른 날짜 재현만 테스트(발송 불가)
        test = manual and source not in ("", "live") and source != now.date().isoformat()
        if (test or off_window) and source != "live":
            day = date.fromisoformat(source) if source else now.date()
            got = await asyncio.to_thread(regen.replay, self.s, day, kind, self.snap_dir)
            if not got:
                await self._tell_admin(
                    bot, f"📭 {day.month}/{day.day} {KIND_LABEL[kind]} 스냅샷이 없습니다 (data/snapshots/{day.isoformat()}*_{kind}.json).\n"
                         f"정해진 시간대 밖이라 실시간 데이터로 만들지 않았습니다. "
                         f"다른 날짜: /run {kind} 12/4 · 지금 데이터로 테스트: /run {kind} live")
                return
            snap, src = got
            if test:
                await self._tell_admin(bot, f"🧪 테스트 모드: {src.name} 스냅샷({snap.get('as_of', '?')})으로 재현합니다…")
            else:                                   # 안정화 사례 16: 오늘 스냅샷 → 발송 가능한 초안
                gone = snap.pop("missing_values", None) or []         # 본문 '[실제 값 없음]' 블록 대신 관리자 메모로
                snap.pop("reproduction", None)
                if gone:
                    snap["review_notes"] = (snap.get("review_notes") or []) + [f"그날 기록에 없는 값 (본문에 쓰지 않음): {m}" for m in gone]
                await self._tell_admin(bot, f"🕘 시간대 밖: 오늘 {str(snap.get('as_of') or '?')[11:16] or '?'} 스냅샷으로 만듭니다 (발송 가능)")
        else:
            await self._tell_admin(bot, f"⏳ {KIND_LABEL[kind]} 데이터 수집·작성 중이다옹… (1~3분)")
            snap = await asyncio.to_thread(build_snapshot, kind, self.s, now)
        if not snap.get("previous_sent"):           # 직전 발송본의 첫 문장·한마디 (같은 표현 반복 막기)
            snap["previous_sent"] = repeat.previous_sent(kind, now.date(), self.store.path)
        if not snap.get("previous_sent_today"):     # 오늘 바로 앞에 나간 발송본 (예: 10:00 이면 07:45 아침)
            snap["previous_sent_today"] = repeat.previous_sent_today(kind, now, self.store.path)
        if "ledger" not in snap:                    # 오늘 앞서 나간 브리핑의 문장·사실 (안정화 F)
            snap["ledger"] = ledger.load(now.date(), kind)
        if "sent_today_points" not in snap:         # 12/22 [9]: 오늘 앞선 발송본 체크포인트·한마디 (되풀이 금지)
            snap["sent_today_points"] = repeat.sent_today_points(kind, now, self.store.path)
        path = await asyncio.to_thread(save_snapshot, snap, test)
        mood = pick_mood(snap, self.s.mood_threshold_pct)
        note = ""
        meter = usage.Meter()
        try:
            with usage.metering(meter):
                text = await asyncio.to_thread(self.writer.write, snap, mood)
        except Exception as e:  # noqa: BLE001
            log.exception("writer failed")
            for k in ("slot_notes", "slot_uses", "remark_fact", "tidy_notes"):
                snap.pop(k, None)
            text = TemplateWriter().write(snap, mood)
            note = f"AI 작성 실패로 숫자만 넣은 비상 초안입니다 ({type(e).__name__}: {str(e)[:150]})"
        if any(snap.get(k) for k in ("slot_notes", "slot_uses", "remark_fact", "tidy_notes")):                  # 안정화 2-1: AI 문장이 규칙을 어긴 칸 → 경고로 (저장된 스냅샷에도)
            path.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
        # 12/23 [14]: 같은 날 이미 보낸 브리핑에 있던 문장(이번 주 남은 거래일 수 등)은 발송 전에 뺌
        text, dropped = repeat.drop_sent_today_repeats(text, snap)
        if dropped:
            note = (note + "\n" if note else "") + "✂️ 오늘 앞선 발송본과 같은 문장 자동 제외: " + " / ".join(d[:30] for d in dropped[:3])

        sc = self.s.briefings[kind]
        dtz = sc.tz or self.s.tz                 # 미국 프리뷰는 뉴욕 시간 마감 (국내는 지금과 같음)
        deadline = datetime.combine(now.astimezone(dtz).date(), sc.deadline, dtz)
        late = deadline <= now + timedelta(minutes=5)          # 정해진 마감이 지났거나 거의 다 됨 → 승인은 받되 자동 발송은 안 함
        if late or off_window:
            deadline = now + timedelta(minutes=40)
        elif manual:                                             # 시간대 안 /run: 정해진 마감을 넘기지 않음
            deadline = min(deadline, now + timedelta(minutes=40))
        if snap.get("replay_of") and test:  # 테스트 재현 초안은 본문 첫 줄에도 표시 (채널 발송 불가 초안)
            text = f"{replay_label(snap)}\n{text}"
        d = self.store.new(kind, text, mood, now.isoformat(), deadline.isoformat(), str(path), note)
        if test or off_window:
            d.test, d.off_window = test, off_window and not test
            self.store.update(d)
        autosend.put(d.id, v=1, **({"late": True} if late else {}))      # 이 기능이 만든 초안 표시 (없으면 자동 발송 안 함)
        if not test:                       # 뒤 브리핑이 읽을 계산값 (안정화 B)
            try:
                daystate.save(now.date(), snap)
            except Exception:  # noqa: BLE001
                log.exception("daystate save failed")
        await self.supersede(bot, d)
        await self._send_preview(bot, d, snap.get("errors"), meter)
        self.arm_deadline(job_queue, d)
        if kind == "weekly" and not manual:        # 2027-01-01 [J]3: 일요일 주간 브리핑 때 지난주 오류 통계
            from . import weekstats
            try:
                await self._tell_admin(bot, await asyncio.to_thread(weekstats.report, now.date(), self.store.path))
            except Exception as e:  # noqa: BLE001 - 통계 실패가 브리핑을 막지 않게
                log.exception("weekstats failed")
                await self._tell_admin(bot, f"⚠️ 주간 오류 통계를 만들지 못했습니다: {type(e).__name__}")

    async def job_briefing(self, context: ContextTypes.DEFAULT_TYPE):
        kind = context.job.data
        log.info("briefing job start: %s", kind)
        try:
            await self.produce(kind, context.bot, context.job_queue)
        except Exception as e:  # noqa: BLE001
            log.exception("briefing job failed")
            await self._tell_admin(context.bot, f"🚨 {KIND_LABEL[kind]} 만들기 실패: {type(e).__name__}: {e}\n"
                                                f"/run {kind} 로 다시 시도해보세요.")

    # ---------- 발송 ----------
    async def publish(self, bot, d: Draft):
        if d.test:
            raise RuntimeError("테스트 모드 초안은 채널로 보낼 수 없습니다")
        BriefingBot._check_publish(self.s, d)
        if d.id in self._sending or d.status == PUBLISHED:
            raise RuntimeError("이미 발송 중이거나 발송한 초안입니다")
        self._sending.add(d.id)
        try:
            await self._publish(bot, d)
        finally:
            self._sending.discard(d.id)

    @staticmethod
    def _check_publish(settings, d: Draft) -> None:
        kind = getattr(d, "kind", "")
        if not channels.channel_for(settings, kind):
            raise RuntimeError(NO_US_CHANNEL if market_of(kind) == "us" else "CHANNEL_KR 이 .env 에 없습니다")
        if validate.REPRO_MARK in d.text or "[실제 값 없음]" in d.text:
            raise RuntimeError("재현 전용 블록('[실제 값 없음]')이 든 초안은 채널로 보낼 수 없습니다")

    async def _publish(self, bot, d: Draft):
        kind = getattr(d, "kind", "")
        channel = channels.channel_for(self.s, kind)
        if kind in ALL_KINDS:               # 보내기 전에 남김: 도중에 꺼져도 다시 자동 발송하지 않음
            autosend.put(d.id, **{"try": self._now().isoformat(timespec="seconds")})
        for ext in (("png", "jpg", "jpeg", "webp") if d.kind not in ("flash", "us_earn") else ()):     # 지표 속보는 표정 이미지 없이
            img = ASSETS_DIR / f"mood_{d.mood}.{ext}"
            if img.exists():
                with open(img, "rb") as f:
                    await bot.send_photo(channel, photo=f)
                break
        msg = await bot.send_message(channel, d.text, link_preview_options=NO_PREVIEW)
        d.status, d.channel_message_id = PUBLISHED, msg.message_id
        self.store.update(d)
        if d.kind == "flash":
            await self._after_flash_approved(bot, d)
        try:                                # 발송된 값 고정 + 초안과 달라진 줄 기록 → 다음 브리핑 검수 요청에 알림
            daystate.published(datetime.fromisoformat(d.created_at).date(), d.kind, autosend.get(d.id).get("text") or d.original, d.text,
                               self._now().isoformat(timespec="minutes"))
        except Exception:  # noqa: BLE001
            log.exception("daystate publish failed")
        try:                                # 하루 문장 장부 (국내·미국)
            ledger.record(datetime.fromisoformat(d.created_at).date(), d.kind, d.text, self._now().isoformat())
        except Exception:  # noqa: BLE001
            log.exception("ledger record failed")
        if market_of(kind) == "us":         # 미국 채널은 국내 하루 발송 이력(중복 방지)에 넣지 않음
            return
        try:                                # 하루 발송 이력 (다음 브리핑의 중복 방지)
            sentlog.record(datetime.fromisoformat(d.created_at).date(), d.kind, d.text, self._load_snapshot(d) or {})
        except Exception:  # noqa: BLE001 - 기록 실패가 발송을 되돌리지 않게
            log.exception("sentlog record failed")

    async def _after_flash_approved(self, bot, d: Draft):
        """① 숫자 속보 검수 초안이 승인되면: 이후 ② 는 자동 발송 대상, 이미 보류된 ② 가 있으면 바로 함께 발송."""
        snap = self._load_snapshot(d) or {}
        if snap.get("stage") != "①" or not snap.get("event"):
            return
        try:
            k = datetime.fromisoformat(snap["event"])
            st = flash.load_state()
            ev = flash.day_state(st, k.date())["events"].setdefault(k.isoformat(), {})
            ev["first_approved"] = True
            rx = ev.get("reaction") or {}
            if rx.get("held") and rx.get("text") and not rx.get("sent"):
                await bot.send_message(self.channel_for("flash"), rx["text"], link_preview_options=NO_PREVIEW)
                rx.update(sent=True, held=False, sent_at=self._now().isoformat())
                flash.day_state(st, self._now().date())["count"] += 1
                await self._tell_admin(bot, "📣 ① 승인에 맞춰 보류해 둔 ② 시장 반응도 채널에 보냈다옹:\n\n" + rx["text"])
            flash.save_state(st)
        except Exception as e:  # noqa: BLE001 - ① 발송은 이미 끝남
            log.warning("flash after approve: %s", e)

    def link_of(self, d: Draft) -> str:
        return autosend.post_link(self.channel_for(d.kind), d.channel_message_id)

    async def on_deadline(self, context: ContextTypes.DEFAULT_TYPE):
        """승인 마감: 검사를 통과한 지금 버전만 발송. 아니면 이유를 알리고 검수 대기 그대로 (자동 취소 없음)."""
        d = self.store.get(context.job.data)
        if not d or d.status != PENDING or d.id in self._sending or autosend.get(d.id).get("told"):
            return
        name = KIND_LABEL.get(d.kind, d.kind)
        why = self.blockers(d, firing=True)
        autosend.put(d.id, told=True)
        if why:
            await self._tell_admin(context.bot, f"⏰ #{d.id} {name}: 마감 시각이지만 자동 발송하지 않았다옹.\n"
                                   + "\n".join(f"• {w[:160]}" for w in why[:8]) + "\n다음 초안이 올 때까지 수정·승인 가능해요.")
            return
        try:
            await self.publish(context.bot, d)
        except Exception as e:  # noqa: BLE001 - 보냈는지 확실하지 않을 수 있음 → 다시 보내지 않고 알림
            log.exception("auto publish failed")
            await self._tell_admin(context.bot, f"🚨 #{d.id} {name} 자동 발송 실패: {type(e).__name__}: {str(e)[:200]}\n"
                                   "중복을 막으려고 다시 보내지 않았다옹. 채널에 올라갔는지 확인하고, 없으면 승인 버튼으로 보내 주세요.",
                                   reply_markup=self._kb(d))
            return
        await self._tell_admin(context.bot, f"⏰ 승인 마감이 되어 #{d.id} {name}을(를) 자동 발송했다옹.\n{self.link_of(d)}".strip())

    # ---------- 버튼 / 답장 ----------
    async def on_button(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        if not self._is_admin(update):
            await q.answer("권한이 없습니다.")
            return
        parts = (q.data or "").split(":")
        action, draft_id = parts[0], (parts[1] if len(parts) > 1 else "")
        if action == "blog":                  # 블로그 초안 버튼 (관리자 DM 전용, 채널 발송 없음)
            await q.answer()
            await self.blog_button(context.bot, parts)
            return
        if action == "regen":
            await q.answer()
            await self._regen(context.bot, (q.data or "").partition(":")[2])
            return
        if action == "nochan":                # 미국 채널 미설정 안내 버튼
            await q.answer(NO_US_CHANNEL + " 로 설정한 뒤, 초안에 아무 답장(수정)을 보내면 승인 버튼이 생깁니다.", show_alert=True)
            return
        if action == "src":                   # 📎 출처 보기: 초안 상태와 상관없이 (발송 뒤에도)
            await q.answer()
            d = self.store.get(draft_id)
            if not d:
                await q.message.reply_text("초안 기록을 못 찾았다옹.")
                return
            for chunk in _chunks(self.sources_text(d)):
                await q.message.reply_text(chunk, parse_mode="HTML", link_preview_options=NO_PREVIEW)
            return
        ver = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None
        d = self.store.get(draft_id)
        if action == "stop":                  # 🛑 이번 건 자동 발송 중지 (수정 중이거나 이전 버전 버튼이어도 멈춤)
            if not d or d.status != PENDING or d.id in self._sending:
                await q.answer("이미 처리됐거나 발송 중인 초안입니다.", show_alert=True)
                return
            autosend.put(d.id, stop=True)
            await q.answer("이번 건은 자동 발송하지 않습니다.")
            with contextlib.suppress(Exception):
                await q.edit_message_reply_markup(self._kb(d) if ver == d.version else None)
            await q.message.reply_text(f"🛑 #{d.id} 자동 발송을 멈췄다옹. 보내려면 승인 버튼을 눌러 주세요 (고쳐도 자동 발송은 다시 켜지지 않아요).")
            return
        if d and d.status == PENDING and d.revising and action in ("ok", "ok2", "okl", "re", "rv"):
            await q.answer("✏️ 수정 중이라 승인할 수 없다옹. 수정본이 오면 그걸로 승인해 주세요", show_alert=True)
            return
        if d and d.status == PENDING and action in ("ok", "ok2", "okl", "re") and ver != d.version and (ver is not None or d.version > 1):
            await q.answer("이전 버전 초안이다옹. 가장 최근 수정본의 버튼으로 승인해 주세요.", show_alert=True)
            with contextlib.suppress(Exception):
                await q.edit_message_reply_markup(None)
            return
        if d and d.test and action in ("ok", "ok2", "okl", "test"):
            await q.answer("다른 날짜 재현 초안은 채널로 보낼 수 없습니다. 오늘 데이터로는 /run 종류 또는 /run 종류 live", show_alert=True)
            return
        if d and d.status == SUPERSEDED and action in ("ok", "ok2", "okl", "re", "rv"):
            await q.answer("다음 초안으로 대체된 초안이다옹. 가장 최근 초안으로 승인해 주세요.", show_alert=True)
            return
        if not d or d.status != PENDING:
            await q.answer("이미 처리된 초안입니다.")
            await q.edit_message_reply_markup(None)
            return
        await q.answer()
        await q.edit_message_reply_markup(None)
        late = self.late_note(d) if action == "ok" else ""
        if late:                            # 12/24 [1][2]: 마감 지난·시간대 밖 초안은 한 번 더 확인
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("⚠️ 그래도 발송", callback_data=f"okl:{d.id}:{d.version}"),
                                        InlineKeyboardButton("❌ 취소", callback_data=f"no:{d.id}")]])
            await q.message.reply_text(f"#{d.id} {late}", reply_markup=kb)
            return
        if action == "okl":
            action = "ok"
        if action == "ok" and d.kind == "flash" and flash.g1_failed((self._load_snapshot(d) or {}).get("gates")):
            # 12/18 [H2]2: G1(출처 2곳) 실패 속보는 승인 때 한 번 더 확인
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("⚠️ 그래도 발송", callback_data=f"ok2:{d.id}:{d.version}"),
                                        InlineKeyboardButton("❌ 취소", callback_data=f"no:{d.id}")]])
            await q.message.reply_text(f"#{d.id} {flash.G1_CONFIRM}", reply_markup=kb)
            return
        if action in ("ok", "ok2"):
            try:
                await self.publish(context.bot, d)
                await q.message.reply_text(f"✅ #{d.id} 채널에 발송 완료다옹!\n{self.link_of(d)}".strip(), link_preview_options=NO_PREVIEW)
            except Exception as e:  # noqa: BLE001
                log.exception("publish failed")
                await q.message.reply_text(f"🚨 발송 실패: {type(e).__name__}: {e}", reply_markup=self._kb(d))
        elif action == "no":
            d.status = CANCELLED
            self.store.update(d)
            await q.message.reply_text(f"❌ #{d.id} 취소했다옹.")
        elif action == "re" and d.kind == "us_earn":
            await q.message.reply_text("실적 속보는 템플릿이라 다시 쓰기가 없다옹. 초안에 답장으로 고쳐 주세요.",
                                       reply_markup=self._kb(d))
        elif action == "re" and d.kind == "flash":
            await q.message.reply_text("지표 속보는 템플릿이라 다시 쓰기가 없다옹. 초안에 답장으로 고쳐 주세요.",
                                       reply_markup=self._kb(d))
        elif action == "re":
            await q.message.reply_text("🔄 다시 쓰는 중이다옹…")
            snap = self._load_snapshot(d)
            if not snap:
                await q.message.reply_text("저장된 데이터가 없어 다시 쓸 수 없습니다. /run 으로 새로 만들어주세요.")
                return
            meter = usage.Meter()
            self._wait(d, "다시 쓰기가 끝나지 않음")       # 쓰는 동안 마감이 와도 이전 글을 보내지 않음
            try:
                with usage.metering(meter):
                    d.text = await asyncio.to_thread(self.writer.write, snap, d.mood)
            except Exception as e:  # noqa: BLE001
                await q.message.reply_text(f"다시 쓰기 실패: {e}", reply_markup=self._kb(d))
                return
            await self._send_preview(context.bot, d, meter=meter)
        elif action == "rv":
            if not d.failed_revise:
                await q.message.reply_text("다시 할 수정 요청이 없다옹. 초안에 '!'로 답장해 주세요.")
                return
            await self._start_revise(context, d, d.failed_revise, q.message.reply_text)

    async def on_reply(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        msg = update.message
        d = self.store.by_admin_message(msg.reply_to_message.message_id)
        if not d:
            if (msg.text or "").strip().startswith("!"):
                await self._bang_without_draft(update, context)
                return
            await msg.reply_text("어떤 초안인지 못 찾았다옹. 초안 메시지에 '답장'으로 보내주세요.")
            return
        if d.status != PENDING:
            await msg.reply_text(f"#{d.id} 는 이미 처리됐습니다 ({d.status}).")
            return
        text = msg.text.strip()
        meter = usage.Meter()
        if d.revising:
            await msg.reply_text("✏️ 아직 AI 수정 중이다옹. 수정본이 온 뒤에 다시 보내 주세요.")
            return
        if text.startswith("!"):
            await self._start_revise(context, d, text[1:].strip(), msg.reply_text)
            return
        if quickedit.is_command(text):                # '= 바꿀 → 새', '+ 기준 >> 추가', '- 문구' (AI 없음)
            new, done, errs = quickedit.apply(d.text, text)
            if new is None:
                await msg.reply_text("✋ 아무것도 바꾸지 않았다옹.\n" + "\n".join(f"• {e}" for e in errs))
                return
            d.text = new if d.kind in ("flash", "us_earn") else finalize(new, self._load_snapshot(d))
            await msg.reply_text("✂️ AI 없이 고쳤다옹 (검증 다시 돌림):\n" + "\n".join(f"• {x}" for x in done))
            await self._send_preview(context.bot, d, meter=meter, human=True)
            return
        d.text = text if d.kind == "us_earn" else finalize(text, self._load_snapshot(d))
        await self._send_preview(context.bot, d, meter=meter, human=True)

    BANG_GUIDE = "✏️ 수정하려면 고칠 초안 메시지를 길게 눌러 '답장'으로 보내 주세요"

    async def on_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """답장이 아닌 일반 메시지. '!'로 시작하면 무시하지 않고 안내하거나, 검수 대기 초안이 하나뿐이면 거기에 적용."""
        if not self._is_admin(update):
            return
        if (update.message.text or "").strip().startswith("!"):
            await self._bang_without_draft(update, context)

    async def _bang_without_draft(self, update, context):
        msg = update.message
        pend = [d for d in self.store.pending() if d.status == PENDING]
        if len(pend) != 1:
            extra = f" (검수 대기 초안 {len(pend)}개)" if pend else " (지금 검수 대기 초안이 없어요)"
            await msg.reply_text(self.BANG_GUIDE + extra)
            return
        d = pend[0]
        if d.revising:
            await msg.reply_text("✏️ 아직 AI 수정 중이다옹. 수정본이 온 뒤에 다시 보내 주세요.")
            return
        await msg.reply_text(f"#{d.id} 초안에 적용했다옹")
        await self._start_revise(context, d, msg.text.strip()[1:].strip(), msg.reply_text)

    async def _start_revise(self, context, d: Draft, instruction: str, reply):
        """AI 수정 시작: 요청을 먼저 저장(revising) → 수정 중에는 승인 버튼이 막힘.
        봇 프로그램에서는 백그라운드로 돌려, 수정 중 누른 버튼에 바로 '수정 중' 답을 줌."""
        if d.revising:
            await reply("✏️ 이미 수정 중이다옹. 끝나면 다시 요청해 주세요.")
            return
        if d.kind == "us_earn":
            await reply("실적 속보는 AI 수정이 없다옹 (숫자 그대로 템플릿). 고친 전체 문장을 답장으로 보내 주세요.")
            return
        d.revising, d.failed_revise = instruction, ""
        self.store.update(d)
        await reply("✏️ AI가 고치는 중이다옹… (끝날 때까지 승인 버튼은 막혀요)")
        log.info("revise start #%s v%s", d.id, d.version)
        app = getattr(context, "application", None)
        if app is not None and hasattr(app, "create_task"):
            app.create_task(self._revise(context.bot, d, instruction, reply))
        else:
            await self._revise(context.bot, d, instruction, reply)

    @staticmethod
    def _wait(d: Draft, why: str) -> None:
        """고치려던 글이 그대로 나가지 않게 자동 발송을 미룸 (다음 미리보기에서 풀림)."""
        if autosend.get(d.id).get("v"):
            autosend.put(d.id, wait=why)

    async def _revise(self, bot, d: Draft, instruction: str, reply):
        meter = usage.Meter()
        try:
            async with _async_producing("revise"):    # 수정 중에는 자동 배포가 재시작을 미룸
                with usage.metering(meter):
                    new_text = await asyncio.to_thread(self.writer.revise, d.text, instruction, self._load_snapshot(d))
        except Exception as e:  # noqa: BLE001
            log.warning("revise failed #%s: %s", d.id, e)
            d.revising, d.failed_revise = "", instruction
            self.store.update(d)
            self._wait(d, "AI 수정 실패 뒤 아직 고르지 않음")
            await self._tell_admin(bot, f"⚠️ #{d.id} AI 수정 실패: {type(e).__name__}: {str(e)[:200]}\n"
                                        f"초안은 수정 전 그대로예요. 원본으로 승인할지, 같은 요청으로 다시 수정할지 골라 주세요.",
                                   reply_markup=self._revise_failed_keyboard(d))
            return
        d.text, d.revising = new_text, ""
        log.info("revise done #%s", d.id)
        await self._send_preview(bot, d, meter=meter)

    # ---------- 실시간 속보 ----------
    async def job_alerts(self, context: ContextTypes.DEFAULT_TYPE):
        now = self._now()
        if self.paused or not is_trading_day(now.date(), self.s.extra_holidays):
            return
        if not (dtime(9, 5) <= now.time() <= dtime(15, 30)):
            return
        st = alerts.load_state(now.date().isoformat())
        capped = st["count"] >= int(self.s.alerts.get("max_per_day", 3))   # 한도여도 점검 기록은 남김
        indexes = []
        for code in alerts.INDEX_NAME:
            try:
                indexes.append(await asyncio.to_thread(naver.index_basic, code))
            except Exception as e:  # noqa: BLE001
                log.warning("alert index %s: %s", code, e)
        fx = None
        try:
            fx = await asyncio.to_thread(yahoo.quote, yahoo.FX_SYMBOL[0])
        except Exception as e:  # noqa: BLE001
            log.warning("alert fx: %s", e)
        hhmm = now.strftime("%H:%M")
        # 매 점검 기록 (시각·등락률) + 점검 간격 감시
        chk = alerts.record_check(now.date(), hhmm, now.timestamp(), indexes, fx)
        log.info("alert check %s %s", hhmm, " ".join(f"{r.get('code')} {r.get('change_pct')}" for r in indexes))
        if chk["gap_min"] and chk["gap_min"] > alerts.GAP_ALERT_MIN:
            log.warning("alert check gap %.1f min (%s → %s)", chk["gap_min"], chk["prev"]["time"], hhmm)
            await self._tell_admin(context.bot, f"⚠️ 속보 점검 간격이 {chk['gap_min']:g}분 벌어졌다옹 "
                                                f"({chk['prev']['time']} → {hhmm}, 기준 {alerts.GAP_ALERT_MIN}분). "
                                                f"그 사이 급변은 늦게 감지됐을 수 있어요.")
        alerts.observe(st, indexes, hhmm)            # 장중 최저·최고와 그 시각 (반전 기준점)
        if capped:
            alerts.save_state(st)
            return
        events = alerts.decide(st, indexes, fx, self.s.alerts)
        alerts.save_state(st)
        for ev in events:
            ctx, errs = {}, []
            if ev["type"] == "index":       # 맥락 줄은 보낼 때만 수집 (실패한 줄은 생략)
                ctx = await asyncio.to_thread(alerts.fetch_context, ev, indexes, now.date().isoformat(), errs)
                ctx["observed"] = (st.get("extremes") or {}).get(ev["code"], {})
            text = alerts.render(ev, alerts.history(now.date()), ctx, hhmm)
            await context.bot.send_message(self.channel_for("alert"), text)
            det = alerts.detection(ev, chk["prev"], hhmm, now.timestamp())
            log.info("alert sent %s %s: %s", hhmm, ev["code"], det["text"])
            alerts.record(now.date(), {**ev, "time": hhmm, "detect": det["text"],     # 다음 속보의 반전·확대 판단용 발송 이력
                                       "lag_max_min": det["lag_max_min"]})
            note = f"\n\n⏱ {det['text']}" + (f"\n(맥락 수집 실패: {'; '.join(errs)})" if errs else "")
            await self._tell_admin(context.bot, "📣 속보를 채널에 보냈다옹:\n\n" + text + note)

    # ---------- 미국 정규장 지수 속보 (미국 채널) ----------
    async def job_us_alerts(self, context: ContextTypes.DEFAULT_TYPE):
        """미국 정규장(us_calendar.session_kst) 중 5분마다 S&P500·나스닥·VIX → 기준 첫 돌파 때 미국 채널로 바로 (검수 없음)."""
        cfg = (self.s.us or {}).get("alerts") or {}
        now = self._now()
        channel = self.channel_for("us_alert")
        if self.paused or not cfg.get("enabled") or not channel:
            return
        us = self.s.us or {}
        et_day = now.astimezone(ET).date()
        if not us_calendar.is_us_trading_day(et_day, us.get("extra_holidays") or []):
            return
        o, c = us_calendar.session_kst(et_day, us.get("early_close") or [])
        if not (o <= now <= c):
            return
        st = alerts.load_state(et_day.isoformat(), alerts.US_STATE_FILE)
        if st["count"] >= int(cfg.get("max_per_day", 3)):
            return
        rows = []
        for sym in alerts.US_INDEX:
            try:
                q = await asyncio.to_thread(yahoo.quote, sym)
            except Exception as e:  # noqa: BLE001
                log.warning("us alert %s: %s", sym, e)
                continue
            ts = q.get("market_time")
            if ts and datetime.fromtimestamp(ts, ET).date() == et_day:     # 오늘 세션 시세만 (지난 값으로 속보 안 냄)
                rows.append({"symbol": sym, **q})
        events = alerts.us_decide(st, rows, cfg)
        alerts.save_state(st, alerts.US_STATE_FILE)
        silent = alerts.us_silent(now, cfg)
        hhmm = now.strftime("%H:%M")
        for ev in events:
            text = alerts.us_render(ev, hhmm)
            await context.bot.send_message(channel, text, disable_notification=silent)
            log.info("us alert sent %s %s", hhmm, ev["code"])
            await self._tell_admin(context.bot, f"🇺🇸 📣 미국 속보를 채널에 보냈다옹{' (무음)' if silent else ''}:\n\n" + text,
                                   disable_notification=silent)

    async def job_us_earnings(self, context: ContextTypes.DEFAULT_TYPE):
        """뉴욕 16:00~20:00 5분마다: 대상 빅테크의 장 마감 뒤 실적 EPS 가 나오면 검수 요청 (승인 시 미국 채널)."""
        c = us_earnings.cfg(self.s)
        now = self._now()
        if self.paused or not c["enabled"]:
            return
        us = self.s.us or {}
        et_day = now.astimezone(ET).date().isoformat()
        st = us_earnings.load_state(et_day)
        if not us_earnings.in_window(now, us.get("extra_holidays") or []):
            end = us_earnings.window_end_kst(now)
            if end < now <= end + timedelta(minutes=15) and not st.get("missed_told"):   # 창 끝: 못 구한 종목 알림 한 번
                names = await asyncio.to_thread(us_earnings.pending_names, self.s, now, st)
                st["missed_told"] = True
                us_earnings.save_state(st)
                if names:
                    await self._tell_admin(context.bot, "🇺🇸 실적 속보: 뉴욕 20:00 까지 EPS 실제치를 못 구해 초안을 만들지 않았다옹 → "
                                           + ", ".join(names) + " (다음 날 06:30 마감 브리핑 '발표 결과'에서 다시 확인)")
            return
        found, errs = await asyncio.to_thread(us_earnings.scan, self.s, now, st)
        for e in errs:
            log.warning("us earnings: %s", e)
        for r in found:
            path = DATA_DIR / "snapshots" / f"us_earn_{now:%Y%m%d_%H%M%S}_{r['symbol']}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            snap = {"kind": "us_earn", "as_of": now.strftime("%Y-%m-%d %H:%M KST"), **{k: r[k] for k in ("symbol", "nums", "source", "post", "actual")},
                    "earnings": {k: v for k, v in r["earnings"].items() if k != "release_kst"}}
            path.write_text(json.dumps(snap, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
            deadline = now + timedelta(minutes=c["review_minutes"])
            d = self.store.new("us_earn", r["text"], "flat", now.isoformat(), deadline.isoformat(), str(path))
            self.arm_deadline(getattr(context, "job_queue", None), d)      # 12/24 [1]: 자동 발송 종류가 아니라 job 없음
            st["done"][r["symbol"]] = d.id
            us_earnings.save_state(st)
            log.info("us earnings draft #%s %s", d.id, r["symbol"])
            await self._send_preview(context.bot, d)

    SETCHANNEL_USAGE = "사용법: /setchannel us @아이디 (비공개 채널이면 -100 으로 시작하는 숫자)"

    async def cmd_setchannel(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """관리자만: /setchannel us @아이디 → ① 채널 확인 ② 봇이 관리자·게시 권한인지 ③ data/channels.json 저장(바로 적용)."""
        if not self._is_admin(update):
            return
        args = list(context.args or [])
        if len(args) != 2 or args[0].lower() != "us":
            await update.message.reply_text(self.SETCHANNEL_USAGE)
            return
        target = args[1].strip()
        if not re.fullmatch(r"@[A-Za-z0-9_]{4,64}|-100\d{5,20}", target):
            await update.message.reply_text("채널 주소 형식이 아니다옹. " + self.SETCHANNEL_USAGE)
            return
        bot = context.bot
        try:
            chat = await bot.get_chat(target)
        except Exception as e:  # noqa: BLE001
            await update.message.reply_text(f"🚫 설정 안 함: 채널을 찾지 못했다옹 ({target}). 주소가 맞는지, 봇을 그 채널에 "
                                            f"추가했는지 확인해 주세요. ({type(e).__name__}: {str(e)[:120]})")
            return
        if getattr(chat, "type", "") != "channel":
            await update.message.reply_text(f"🚫 설정 안 함: {target} 는 채널이 아니다옹 (종류: {getattr(chat, 'type', '?')}).")
            return
        try:
            me = await bot.get_me()
            member = await bot.get_chat_member(chat.id, me.id)
        except Exception as e:  # noqa: BLE001
            await update.message.reply_text(f"🚫 설정 안 함: 봇이 '{chat.title}' 채널 관리자가 아니다옹 (권한 확인 실패: "
                                            f"{type(e).__name__}). 채널 설정 > 관리자에 봇을 추가해 주세요.")
            return
        if getattr(member, "status", "") != "administrator":
            await update.message.reply_text(f"🚫 설정 안 함: 봇이 '{chat.title}' 채널 관리자가 아니다옹 (지금 상태: "
                                            f"{getattr(member, 'status', '?')}). 채널 설정 > 관리자에 봇을 추가해 주세요.")
            return
        if getattr(member, "can_post_messages", None) is not True:
            await update.message.reply_text(f"🚫 설정 안 함: 봇이 '{chat.title}' 채널 관리자지만 게시 권한(메시지 게시)이 없다옹. "
                                            f"채널 관리자 권한에서 '메시지 게시'를 켜 주세요.")
            return
        value = f"@{chat.username}" if getattr(chat, "username", None) else str(chat.id)
        channels.save("us", value, chat.title or "")
        await update.message.reply_text(f"✅ 🇺🇸 미국 채널을 '{chat.title}' ({value}) 로 설정했다옹. 재시작 없이 바로 적용돼요.\n"
                                        f"다음 미국 초안부터 승인 버튼이 생깁니다. 확인: /run us_close live")

    # ---------- 주요 지표 자동 속보 ----------
    def _flash_status(self, now: datetime) -> str:
        c, st = flash.cfg(self.s), flash.load_state()
        if not c["enabled"]:
            return "• 지표 자동 속보: 꺼짐 (config)"
        day = flash.day_state(st, now.date())
        return (f"• 지표 자동 속보: {'⏸ 멈춤(/autoresume)' if st['paused'] else '▶️ 켜짐(/autopause)'} · "
                f"{flash.start_text(c)} · 오늘 {day['count']}/{c['max_per_day']}건 · ③ 과거 사례 "
                + {"review": "검수 요청(CPI 전년비)", "auto": "자동(CPI 전년비)"}.get(str(c.get("history_mode")), "꺼짐"))

    async def job_flash(self, context: ContextTypes.DEFAULT_TYPE):
        c, now = flash.cfg(self.s), self._now()
        if not c["enabled"] or now < flash.first_start(c):
            return
        st = flash.load_state()
        if st["paused"]:
            return
        cached = getattr(self, "_flash_sched", None)
        if not cached or time.time() - cached[0] > 1800:
            try:
                self._flash_sched = (time.time(), await asyncio.to_thread(flash.schedule, now))
            except Exception as e:  # noqa: BLE001
                log.warning("flash schedule: %s", e)
                return
        pre_keys = flash.pre_due(self._flash_sched[1], now, c, st)
        if pre_keys:                               # 발표 1분 전: ② 기준값(발표 직전 시세)만 내부 저장
            try:
                for k in pre_keys:
                    group = [it for it in self._flash_sched[1] if it["kst"] == k]
                    prices = await asyncio.to_thread(flash.pre_prices, group, now, lambda s: yahoo._bars(s, "5d"))
                    flash.day_state(st, k.date())["events"].setdefault(k.isoformat(), {})["pre"] = {
                        "at": now.isoformat(), "prices": prices}
                flash.save_state(st)
            except Exception as e:  # noqa: BLE001
                log.warning("flash pre prices: %s", e)
        if not flash.due_groups(self._flash_sched[1], now, c, st):
            return
        try:                                       # 발표 시간대: 매분 새로 받아 발표치 확인
            fresh = await asyncio.to_thread(flash.schedule, now)
        except Exception as e:  # noqa: BLE001
            log.warning("flash schedule fresh: %s", e)
            return
        for group in flash.due_groups(fresh, now, c, st):
            try:
                await self._flash_group(context, group, now, c, st)
            except Exception as e:  # noqa: BLE001
                log.exception("flash group failed")
                await self._tell_admin(context.bot, f"⚠️ 지표 속보 처리 오류: {type(e).__name__}: {str(e)[:200]}")
            flash.save_state(st)

    async def _flash_review(self, context, text: str, snap: dict, now: datetime):
        """자동 발송 대신 검수 요청 초안."""
        path = DATA_DIR / "snapshots" / f"flash_{now:%Y%m%d_%H%M%S}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(snap, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        deadline = now + timedelta(minutes=30)
        d = self.store.new("flash", text, "flat", now.isoformat(), deadline.isoformat(), str(path))
        self.arm_deadline(getattr(context, "job_queue", None), d)          # 12/24 [1]: 자동 발송 종류가 아니라 job 없음
        await self._send_preview(context.bot, d)
        return d

    async def _flash_group(self, context, group: list[dict], now: datetime, c: dict, st: dict):
        from .sources import ffcal
        k = group[0]["kst"]
        day = flash.day_state(st, now.date())
        ev = flash.day_state(st, k.date())["events"].setdefault(k.isoformat(), {})
        tier1 = any(flash.tier(i["name"], c) == 1 for i in group)
        try:
            ff_rows = await asyncio.to_thread(ffcal.fetch) or []
        except Exception:  # noqa: BLE001
            ff_rows = []
        title = " · ".join(dict.fromkeys(flash.name_with_period(flash.INDICATORS[i["name"]][0], k) for i in group))
        silent = flash.quiet(now, c)                              # 00:00~07:00 무음
        if "first" not in ev:                                     # ① 숫자 속보 (점도표·회견은 아침 브리핑에서)
            articles = await asyncio.to_thread(flash.articles_for, group, self.s)
            res = flash.evaluate(group, now, c, ff_rows, articles)
            flash.log_check(ev, k, now, res, articles)
            if res["pending"]:
                return                                            # 출처가 아직: 다음 분에 다시
            report = (flash.gate_report(f"🧾 {title} 검증 게이트", res["gates"]) + "\n" + res.get("consensus", "")
                      + "\n" + flash.timeline_text(ev, k))
            sent_rows = [{"name": g["item"]["name"], "kst": k.isoformat(), "rows": g["rows"]} for g in res["group"]]
            if res["ok"] and day["count"] < int(c["max_per_day"]):
                await context.bot.send_message(self.channel_for("flash"), res["text"], link_preview_options=NO_PREVIEW,
                                               disable_notification=silent)
                day["count"] += 1
                ev.update(first="sent", sent_rows=sent_rows, text=res["text"], sent_at=now.isoformat(), silent=silent)
                await self._tell_admin(context.bot, f"📣 지표 속보를 채널에 보냈다옹{' (새벽 무음)' if silent else ''}:\n\n"
                                       + res["text"] + "\n\n" + report, disable_notification=silent)
            else:
                reason = ("게이트 실패: " + ", ".join(g for g, ok, _ in res["gates"] if not ok)) if not res["ok"] \
                    else f"하루 최대 {c['max_per_day']}건 도달"
                ev.update(first="review", sent_rows=sent_rows, reason=reason)
                if silent:                                        # 새벽: 검수 요청 대신 07:45 아침 브리핑으로
                    ev["first"] = "morning"
                    await self._tell_admin(context.bot, f"🌙 {title}: 자동 발송 안 함 ({reason}) → 07:45 아침 브리핑에서 다룬다옹.\n\n"
                                           + report, disable_notification=True)
                elif res["text"]:
                    d1 = await self._flash_review(context, res["text"], {"kind": "flash", "stage": "①", "reason": reason,
                                                                         "gates": res["gates"], "rows": sent_rows,
                                                                         "nums": [res["text"]], "event": k.isoformat(),
                                                                         "consensus": res.get("consensus", "")}, now)
                    ev["review_draft"] = d1.id
                else:
                    await self._tell_admin(context.bot, f"⚠️ {title} 발표치를 확인하지 못해 속보를 만들지 않았다옹.\n" + report)
            if not tier1 and ev["first"] != "sent":
                ev["done"] = True
            return
        mode = str(c.get("history_mode") or "off")
        if mode in ("review", "auto") and "history" not in ev and ev.get("first") in ("sent", "review"):
            text, res3 = flash.history_for(ev.get("sent_rows") or [])     # ③ 과거 사례: 미국 CPI 전년비 상회·하회만
            ev["history"] = {"result": res3, "mode": mode, "at": now.isoformat(), "text": text}
            if text and mode == "auto" and ev.get("first") == "sent" and day["count"] < int(c["max_per_day"]):
                await context.bot.send_message(self.channel_for("flash"), text, link_preview_options=NO_PREVIEW,
                                               disable_notification=silent)
                day["count"] += 1
                ev["history"]["sent"] = True
            elif text:
                await self._flash_review(context, text, {"reason": f"③ 과거 사례 (CPI 전년비 {res3}, 처음 2주는 검수 요청)",
                                                         "gates": [], "nums": [text]}, now)
        if now < k + timedelta(minutes=int(c["reaction_minutes"])):
            return
        # 정정 점검: 보낸 값 vs 지금 나스닥 값
        if ev.get("first") == "sent":
            fix = flash.correction(ev.get("sent_rows") or [], group, ff_rows)
            ev["correction"] = fix
            if fix:
                await self._flash_review(context, fix, {"kind": "flash", "stage": "정정", "reason": "보낸 발표치와 지금 나스닥 값이 다름",
                                                        "gates": [], "nums": [fix]}, now)
        if tier1:                                                 # ② 시장 반응 (1등급만)
            first_out = ev.get("first") == "sent" or ev.get("first_approved")
            text, missing = await asyncio.to_thread(flash.reaction_text, group, now, lambda s: yahoo._bars(s, "5d"),
                                                    (ev.get("pre") or {}).get("prices"))
            if not text:
                await self._tell_admin(context.bot, f"⚠️ {title} 시장 반응 값을 못 받아 보내지 않았다옹 ({', '.join(missing)})",
                                       disable_notification=silent)
            else:
                g2 = flash.reaction_gates(text, [text])
                ok = all(o for _, o, _ in g2) and first_out and day["count"] < int(c["max_per_day"])
                note = (f"\n(못 구한 항목: {', '.join(missing)})" if missing else "")
                ev["reaction"] = {"text": text, "ok": ok, "at": now.isoformat(), "silent": silent}
                if ok:
                    await context.bot.send_message(self.channel_for("flash"), text, link_preview_options=NO_PREVIEW,
                                                   disable_notification=silent)
                    day["count"] += 1
                    await self._tell_admin(context.bot, f"📣 시장 반응을 채널에 보냈다옹{' (새벽 무음)' if silent else ''}:\n\n"
                                           + text + note + "\n\n" + flash.gate_report("🧾 검증 게이트", g2),
                                           disable_notification=silent)
                elif silent:
                    await self._tell_admin(context.bot, f"🌙 {title} 시장 반응: 자동 발송 안 함 → 아침 브리핑에서 다룬다옹.\n\n{text}",
                                           disable_notification=True)
                elif not first_out:
                    # 12/11 요청: ① 숫자 없이 ② 만 검수 요청하지 않음. ① 검수 초안이 승인되면 그때 함께 발송,
                    # 끝내 안 나가면 아침 브리핑 자료(stored_reaction)로만 남김
                    ev["reaction"]["held"] = True
                else:
                    reason = (f"하루 최대 {c['max_per_day']}건 도달" if day["count"] >= int(c["max_per_day"]) else "게이트 실패")
                    await self._flash_review(context, text, {"kind": "flash", "stage": "②", "reason": reason,
                                                             "gates": g2, "nums": [text]}, now)
        ev["done"] = True

    # ---------- 명령어 ----------
    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        uid = update.effective_user.id
        if not self.s.admin_chat_id:
            await update.message.reply_text(
                f"안녕하세요! 당신의 텔레그램 ID는 {uid} 입니다.\n"
                f"서버의 .env 파일에 ADMIN_CHAT_ID={uid} 를 적고 봇을 재시작하세요.")
            return
        if not self._is_admin(update):
            return
        await update.message.reply_text(HELP)

    async def cmd_id(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        # 처음 설정할 때(ADMIN_CHAT_ID 비어 있음)만 누구에게나 알려주고, 그 뒤로는 관리자에게만
        if self.s.admin_chat_id and not self._is_admin(update):
            return
        await update.message.reply_text(f"텔레그램 ID: {update.effective_user.id}")

    async def cmd_run(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        args = list(context.args or [])
        kind = args[0] if args else ""
        from . import postcheck
        if kind == "blog" and not blog.enabled(self.s):     # /run blog 로도 초안을 보내지 않음
            await self._tell_admin(context.bot, BLOG_OFF)
            return
        if kind in postcheck.WHITELIST:          # 읽기 전용 점검 명령 (배포 뒤 점검과 같은 화이트리스트)
            await self._run_readonly(update, args)
            return
        source = ""
        if len(args) > 1:
            if args[1].lower() == "live":
                source = "live"
            else:
                day = parse_day(args[1], self._now().date())
                source = day.isoformat() if day else "?"
        if kind in US_KINDS and kind not in self.s.briefings:
            await update.message.reply_text(f"config.yaml 에 us.briefings.{kind} 설정이 없어 만들 수 없습니다.")
            return
        if kind not in ALL_KINDS or source == "?":
            await update.message.reply_text(
                "사용법: /run morning | early | midday | closing | weekly | us_close | us_pre | us_weekly [날짜|live]\n"
                "• 시간대 안: 실시간 데이터로 정식 초안\n"
                "• 시간대 밖: 오늘 그 시간대 스냅샷으로 초안(발송 가능, 데이터가 오래됐으면 한 번 더 확인)\n"
                "• 날짜(예: 12/4): 그날 스냅샷 재현 · live: 지금 데이터로 테스트\n"
                "읽기 전용 점검: /run remarks 2026-12-07 2026-12-13 | preview weekly --no-ai | replaycheck 날짜 [--kind k] | "
                "flashreplay 2026-12-10 22:30 | daylog 날짜 [--kind k] | cost [--days N] | audit [--since 날짜] | blog 종류 날짜 --no-ai | check")
            return
        await update.message.reply_text(f"🐱 {KIND_LABEL[kind]} 만드는 중이다옹… (1~2분)")
        try:
            await self.produce(kind, context.bot, context.job_queue, manual=True, source=source)
        except Exception as e:  # noqa: BLE001
            log.exception("manual run failed")
            await update.message.reply_text(f"🚨 실패: {type(e).__name__}: {e}")

    async def _run_readonly(self, update: Update, args: list[str]):
        import asyncio

        from . import postcheck
        parsed, why = postcheck.parse(args)
        if parsed is None:
            await update.message.reply_text(f"🚫 실행 안 함: {why}")
            return
        await update.message.reply_text(f"🐱 kyungbun {' '.join(parsed)} 실행 중이다옹… (최대 3분, 읽기 전용)")
        code, out = await asyncio.to_thread(postcheck.run, parsed)
        for msg in postcheck.report("/run", "", parsed, code, out, postcheck.current_commit()):
            await update.message.reply_text(msg)

    async def cmd_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        now = self._now()
        open_today = is_trading_day(now.date(), self.s.extra_holidays)
        dep = deploy_info()
        lines = [f"📋 경분이 상태 ({now:%m/%d %H:%M})",
                 f"• 봇: 실행 중 ({self.started_at:%m/%d %H:%M} 시작)",
                 f"• 현재 코드: {dep['commit']}",
                 f"• 마지막 배포: {dep['last_deploy']} / 최근 결과: {dep['last_result']}",
                 f"• 자동 배포(2분마다): {dep['timer']}",
                 f"• 자동 일정: {'⏸ 멈춤' if self.paused else '▶️ 작동 중'}",
                 self._flash_status(now),
                 f"• 브리핑 마감 자동 발송: {self._autosend_state()}",
                 f"• 오늘은 {'개장일' if open_today else '휴장일 (자동 브리핑 없음)'}",
                 f"• AI 작성: {'Claude ' + self.s.claude_model + ' · 판정 ' + self.s.claude_judge_model if self.s.anthropic_api_key else '❌ 키 없음 (숫자만 초안)'}",
                 f"• 발송 채널: {self.channel_for('morning') or '❌ 미설정'}",
                 "• 🇺🇸 미국 채널: " + (f"{self.channel_for('us_close')} ({channels.source_of_us(self.s)})"
                                       if self.channel_for("us_close") else "❌ 미설정 (/setchannel us @아이디)"),
                 "• 🇺🇸 빅테크 실적 속보: " + ("켜짐 (뉴욕 16:00~20:00, EPS 나오면 검수 요청 · "
                                              + ", ".join(us_earnings.cfg(self.s)["symbols"]) + ")"
                                              if self.s.us and us_earnings.cfg(self.s)["enabled"] else "꺼짐")]
        t = usage.totals(now.date())
        ys = yahoo.stats(now.date())
        lines.append(f"• 야후 요청 제한(429): 오늘 {ys.get('429', 0)}회 → 재시도로 받음 {ys.get('recovered', 0)}회, "
                     f"끝내 실패 {ys.get('failed', 0)}회" if ys.get("429") else "• 야후 요청 제한(429): 오늘 없음")
        lines += [f"• 💰 AI 비용(예상): 오늘 {usage.money(t['day'][0])} ({t['day'][1]}회, 토큰 {t['day'][2]:,}개) · "
                  f"이번 달 {usage.money(t['month'][0])} ({t['month'][1]}회)",
                  usage.balance_line(usage.balance(self.s.raw.get("budget") or {}, now))]
        pj = usage.judge_projection(now=now, judge_model=getattr(self.s, "claude_judge_model", "claude-haiku-5-5"))
        if pj["days"]:
            lines.append(f"• 🔎 판정 모델 {getattr(self.s, 'claude_judge_model', '')}: 최근 {pj['days']}일 하루 평균 "
                         f"작성 {usage.money(pj['write'])} + 판정 {usage.money(pj['judge'])} "
                         f"(판정을 이 모델 단가로 다시 계산하면 {usage.money(pj['judge_as'])})")
        from . import naver_usage
        lines.append(naver_usage.status_line())                  # 12/24 [11]
        lines.append(self.blog_status(now))                      # 12/27 블로그 초안
        lines += ["", "⏰ 일정"]
        for k in KINDS:
            b = self.s.briefings[k]
            when = "일요일 " if k == "weekly" else ""
            lines.append(f"• {KIND_LABEL[k]}: {when}{b.collect:%H:%M} 작성 → "
                         + (f"{b.deadline:%H:%M} 자동 발송(통과한 초안만)" if b.auto_publish_on_timeout else self.NO_DEADLINE))
        for k in US_KINDS:
            b = self.s.briefings.get(k)
            if not b:
                continue
            nxt = self.next_run_kst(k, now)
            zone = "뉴욕 " if b.tz is not None and str(b.tz) != str(self.s.tz) else ""
            zone = ("토요일 " if k == "us_weekly" else "") + zone
            lines.append(f"• 🇺🇸 {KIND_LABEL[k]}: {zone}{b.collect:%H:%M} 작성 → "
                         + (f"{zone}{b.deadline:%H:%M} 자동 발송(통과한 초안만)" if b.auto_publish_on_timeout else self.NO_DEADLINE) + " · 다음 실행 "
                         + (f"{nxt:%m/%d}({'월화수목금토일'[nxt.weekday()]}) {nxt:%H:%M} 한국 시간" if nxt else "알 수 없음"))
        pend = self.store.pending()
        lines += ["", f"📝 검수 대기: {len(pend)}건"] + [f"• #{d.id} {KIND_LABEL[d.kind]}" for d in pend]
        await update.message.reply_text("\n".join(lines))

    async def cmd_regen(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        args = list(context.args or [])
        us = "us" in [a.lower() for a in args]                 # /regen 12/18 us → 미국 채널 브리핑만
        rest = [a for a in args if a.lower() != "us"]
        await self._regen(context.bot, rest[0] if rest else "", US_KINDS if us else None)

    async def _regen(self, bot, arg: str, kinds=None):
        day = parse_day(arg, self._now().date())
        if not day:
            await self._tell_admin(bot, "사용법: /regen 또는 /regen 2026-12-07 (날짜 생략 시 오늘) · 미국 채널: /regen 2026-12-18 us")
            return
        if self._regen_lock.locked():
            await self._tell_admin(bot, "이미 regen 중입니다. 끝나면 다시 시도해주세요.")
            return
        async with self._regen_lock, _async_producing("regen"):
            await self._tell_admin(bot, f"🔁 {day.isoformat()} 브리핑 재생성 중… (몇 분 걸림, 끝나면 보고서 파일을 보냅니다)")
            try:
                from . import regen
                args = (self.s, day, self.writer, True, True, log.info) + ((kinds,) if kinds else ())   # 국내는 예전 호출 그대로
                results = await asyncio.to_thread(regen.run, *args)
                if not results:
                    await self._tell_admin(bot, f"{day.isoformat()} 에 저장된 초안·데이터가 없어 비교할 것이 없습니다.")
            except Exception as e:  # noqa: BLE001
                log.exception("regen failed")
                await self._tell_admin(bot, f"🚨 regen 실패: {type(e).__name__}: {str(e)[:300]}")

    async def cmd_replaycheck(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """관리자만: 그날 스냅샷 원본 값 vs 재현 값 비교표 (AI 호출·외부 요청 없음, 발송 없음)."""
        if not self._is_admin(update):
            return
        args = list(context.args or [])
        kind = next((a for a in args if a in KIND_LABEL), "morning")
        rest = [a for a in args if a not in KIND_LABEL]
        day = parse_day(rest[0] if rest else "", self._now().date())
        if not day or len(rest) > 1:
            await self._tell_admin(context.bot, "사용법: /replaycheck [날짜] [종류]  예: /replaycheck 2026-12-07 · "
                                                "/replaycheck 12/7 closing (날짜 생략 시 오늘, 종류 생략 시 아침)")
            return
        from . import replaycheck
        try:
            r = await asyncio.to_thread(replaycheck.build, self.s, day, kind, self.snap_dir)
        except Exception as e:  # noqa: BLE001
            log.exception("replaycheck failed")
            await self._tell_admin(context.bot, f"🚨 replaycheck 실패: {type(e).__name__}: {str(e)[:300]}")
            return
        for chunk in _chunks(r["summary"]):
            await self._tell_admin(context.bot, chunk)
        if r["draft"]:
            for chunk in _chunks("📄 재현 초안 (숫자만 템플릿, AI 미사용, 발송 안 함)\n\n" + r["draft"]):
                await self._tell_admin(context.bot, chunk)

    async def cmd_log(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """관리자만: 최근 N분(기본 30분) 봇 로그 중 시작·중지·수정·오류 줄. 키·토큰은 가림. 임의 명령 실행 없음."""
        if not self._is_admin(update):
            return
        args = list(context.args or [])
        if len(args) > 1 or (args and not args[0].isdigit()):
            await self._tell_admin(context.bot, "사용법: /log [분]  예: /log 60 (기본 30분, 최대 1440분)")
            return
        from . import botlog
        minutes = max(1, min(int(args[0]) if args else 30, botlog.MAX_MINUTES))
        lines = botlog.recent(minutes, datetime.now())
        head = f"🧾 최근 {minutes}분 봇 로그 (시작·중지·수정·오류만, {len(lines)}줄)"
        if not lines:
            await self._tell_admin(context.bot, head + "\n해당 줄 없음 (로그 파일은 이 기능 배포 뒤부터 쌓입니다)")
            return
        for chunk in _chunks(head + "\n" + "\n".join(lines[-150:])):
            await self._tell_admin(context.bot, chunk)

    async def cmd_alertlog(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """관리자만: 그날 속보 점검 기록 (시각·코스피·코스닥 등락률·환율, 간격 벌어짐, 속보 감지 시간)."""
        if not self._is_admin(update):
            return
        args = list(context.args or [])
        times = [a for a in args if re.fullmatch(r"\d{1,2}:\d{2}", a)]
        rest = [a for a in args if a not in times]
        day = parse_day(rest[0] if rest else "", self._now().date())
        if not day or len(rest) > 1 or len(times) > 2:
            await self._tell_admin(context.bot, "사용법: /alertlog [날짜] [시작 HH:MM] [끝 HH:MM]  "
                                                "예: /alertlog 12/9 15:00 15:25 (날짜 생략 시 오늘)")
            return
        start = times[0].zfill(5) if times else "00:00"
        end = times[1].zfill(5) if len(times) > 1 else "23:59"
        for chunk in _chunks(alerts.format_checks(day, start, end)):
            await self._tell_admin(context.bot, chunk)

    async def cmd_deploy(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """정해진 배포 서비스만 시작합니다 (임의 명령 실행 없음). 배포는 봇과 별도 서비스라 재시작돼도 끊기지 않음."""
        if not self._is_admin(update):
            return
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        (DATA_DIR / "deploy_request").touch()
        try:
            await asyncio.to_thread(subprocess.run, ["systemctl", "start", "--no-block", "kyungbun-deploy.service"],
                                    check=True, capture_output=True, timeout=30)
            await update.message.reply_text("🚀 배포 확인을 시작했습니다. 결과는 곧 알림으로 옵니다 (새 코드면 봇이 잠깐 재시작됩니다).")
        except Exception as e:  # noqa: BLE001
            await update.message.reply_text(f"🚨 배포 서비스를 시작하지 못했습니다: {type(e).__name__}. "
                                            "서버에서 install_autodeploy.sh 를 실행했는지 확인해주세요.")

    async def cmd_sourcecheck(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        await update.message.reply_text("🔌 출처 점검 중이다옹… (최대 1분)")
        rows = await asyncio.to_thread(flash.source_check, None, self.s.bls_api_key)
        await update.message.reply_text(flash.source_check_text(rows, self._now(), bool(self.s.bls_api_key)))

    def sources_text(self, d: Draft) -> str:
        created = datetime.fromisoformat(d.created_at)
        rows, note = d.sources, ""
        if not rows:                       # 출처 기록 전에 만든 초안: 저장된 스냅샷으로 다시 맞춤
            rows = citations.match(d.text, self._load_snapshot(d))
            note = " · 저장된 출처 기록 없음 → 스냅샷으로 다시 맞춤" if rows else " · 출처 기록·스냅샷 없음"
        status = {PUBLISHED: "발송본", PENDING: "검수 대기", CANCELLED: "취소", EXPIRED: "마감 취소", SUPERSEDED: "다음 초안으로 대체"}.get(d.status, d.status)
        head = f"📎 {created:%m/%d %H:%M} {KIND_LABEL.get(d.kind, d.kind)} #{d.id} ({status}) 출처{note}"
        return citations.render(rows, created, self.s.tz, head)

    def find_for_sources(self, day: date | None, kind: str | None) -> list[Draft]:
        """발송본 우선. 날짜·종류 생략 → 가장 최근 발송본 1개. 날짜만 → 그날 발송본 전부."""
        items = sorted(self.store._drafts.values(), key=lambda x: x.created_at)
        def ok(x):
            return ((day is None or datetime.fromisoformat(x.created_at).date() == day)
                    and (kind is None or x.kind == kind))
        sent = [x for x in items if ok(x) and x.status == PUBLISHED]
        if not sent:
            sent = [x for x in items if ok(x)][-1:]       # 발송본이 없으면 가장 최근 초안
        return sent[-1:] if (day is None or kind) else sent

    async def cmd_sources(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        args = list(context.args or [])
        kind = None
        for a in list(args):
            k = {v: k for k, v in KIND_LABEL.items()}.get(a, a)
            if k in ALL_KINDS or k == "flash":
                kind = k
                args.remove(a)
        day = None
        if args:
            day = parse_day(args[0], self._now().date())
            if not day:
                await update.message.reply_text("사용법: /sources [날짜] [종류]  예) /sources 12/9 closing")
                return
        found = self.find_for_sources(day, kind)
        if not found:
            await update.message.reply_text("해당 브리핑 기록이 없다옹 (drafts 에 최근 200개만 보관).")
            return
        for d in found:
            for chunk in _chunks(self.sources_text(d)):
                await update.message.reply_text(chunk, parse_mode="HTML", link_preview_options=NO_PREVIEW)

    async def cmd_flashlog(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        day = parse_day((context.args or [""])[0], self._now().date()) or self._now().date()
        await update.message.reply_text(flash.flashlog_text(flash.load_state(), day))

    @staticmethod
    def _autosend_state() -> str:
        st = autosend.load()
        if st.get("broken"):
            return "⛔ 기록 파일(data/autosend.json)을 못 읽어 멈춤 (/autosend on 으로 새로 시작)"
        return ("🟢 켜짐" if st["on"] else "⛔ 꺼짐") + (f" ({st['at']} 바꿈)" if st.get("at") else "")

    async def cmd_autosend(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """/autosend on | off | status: 브리핑 초안의 마감 자동 발송 (지표 속보는 /autopause)."""
        if not self._is_admin(update):
            return
        want = (context.args[0].lower() if context.args else "status")
        if want not in ("on", "off", "status"):
            await update.message.reply_text("사용법: /autosend on | off | status")
            return
        if want != "status":
            autosend.switch(want == "on", f"{self._now():%m/%d %H:%M}")
        lines = [f"🤖 브리핑 마감 자동 발송: {self._autosend_state()}"]
        for d in self.store.pending():
            if d.kind in ALL_KINDS:
                why = self.blockers(d)
                lines.append(f"• #{d.id} {KIND_LABEL[d.kind]}: " + (f"{self._kst(d.deadline)} 발송 예정" if not why else "보류 - " + " / ".join(w[:60] for w in why[:3])))
        if len(lines) == 1:
            lines.append("• 검수 대기 초안 없음")
        await update.message.reply_text("\n".join(lines))

    async def cmd_autopause(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if self._is_admin(update):
            st = flash.load_state()
            st["paused"] = True
            flash.save_state(st)
            await update.message.reply_text("⏸ 주요 지표 자동 속보를 껐다옹. /autoresume 으로 다시 켜요.")

    async def cmd_autoresume(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if self._is_admin(update):
            st = flash.load_state()
            st["paused"] = False
            flash.save_state(st)
            c = flash.cfg(self.s)
            await update.message.reply_text(f"▶️ 주요 지표 자동 속보를 켰다옹. ({flash.start_text(c)}, "
                                            f"하루 최대 {c['max_per_day']}건)")

    async def cmd_pause(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if self._is_admin(update):
            self.paused = True
            await update.message.reply_text("⏸ 자동 일정을 멈췄다옹 (마감 자동 발송도 쉼). /resume 으로 다시 시작해요.")

    async def cmd_resume(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if self._is_admin(update):
            self.paused = False
            await update.message.reply_text("▶️ 자동 일정을 다시 시작했다옹!")

    async def cmd_event(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        args = context.args or []
        if len(args) < 2:
            await update.message.reply_text("사용법: /event 12-10 22:30 미국 CPI 발표\n(날짜는 12-10, 12/10, 2026-12-10 모두 됩니다)")
            return
        try:
            day = events.parse_date(args[0], self._now().date())
        except ValueError as e:
            await update.message.reply_text(str(e))
            return
        text = " ".join(args[1:])
        events.add(day, text)
        await update.message.reply_text(f"📅 {day.month}/{day.day}({events.WEEKDAYS[day.weekday()]}) 일정 추가했다옹:\n• {text}")

    async def cmd_events(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        today = self._now().date()
        days = events.between(today, today + timedelta(days=14))
        if not days:
            await update.message.reply_text("앞으로 2주 동안 등록된 일정이 없다옹. /event 로 추가해요.")
            return
        lines = ["📅 앞으로 2주 일정 (삭제: /delevent 날짜 번호)"]
        for d in days:
            _, mm, dd = d["date"].split("-")
            lines.append(f"\n{int(mm)}/{int(dd)}({d['weekday']})")
            lines += [f"  {i}. {item}" for i, item in enumerate(d["items"], 1)]
        await update.message.reply_text("\n".join(lines))

    async def cmd_delevent(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        args = context.args or []
        try:
            day = events.parse_date(args[0], self._now().date())
            removed = events.remove(day, int(args[1]))
        except (IndexError, ValueError) as e:
            await update.message.reply_text(f"사용법: /delevent 12-10 1  ({e})")
            return
        await update.message.reply_text(f"🗑 삭제했다옹: {removed}")

    async def on_error(self, update: object, context: ContextTypes.DEFAULT_TYPE):
        log.error("telegram error", exc_info=context.error)

    # ---------- 시작 ----------
    async def _post_init(self, app: Application):
        log.info("bot start (pid %s)", os.getpid())
        now, missed = self._now(), []
        for d in self.store.pending():  # 재시작 전 대기 중이던 초안의 마감 다시 걸기
            if d.kind not in ALL_KINDS and d.kind != "flash":  # 없어진 브리핑 종류(예: 예전 opening)의 초안은 정리
                d.status = EXPIRED
                self.store.update(d)
                continue
            if d.revising:                             # 재시작 때문에 끝나지 못한 AI 수정
                d.failed_revise, d.revising = d.revising, ""
                self.store.update(d)
                self._wait(d, "AI 수정이 재시작으로 중단됨")
                log.warning("revise interrupted by restart #%s", d.id)
                if self.s.admin_chat_id:
                    await app.bot.send_message(
                        self.s.admin_chat_id,
                        f"⚠️ #{d.id} 초안의 AI 수정 요청이 봇 재시작으로 중단됐다옹. 초안은 수정 전 그대로예요. "
                        f"원본으로 승인할지, 같은 요청으로 다시 수정할지 골라 주세요.\n요청: {d.failed_revise[:200]}",
                        reply_markup=self._revise_failed_keyboard(d))
            # 12/24 [1]: 마감이 지났어도 취소하지 않고 검수 대기 유지. 자동 발송 종류만 아직 안 지난 마감 job 을 다시 걺
            self.arm_deadline(app.job_queue, d)
            a = autosend.get(d.id)
            if self.auto_publish(d.kind) and not d.test and not d.off_window and not a.get("told"):
                if a.get("try"):
                    missed.append(f"#{d.id} {KIND_LABEL[d.kind]}: 발송 도중 꺼짐 → 채널에 올라갔는지 확인해 주세요")
                elif datetime.fromisoformat(d.deadline) <= now:
                    missed.append(f"#{d.id} {KIND_LABEL[d.kind]}: 마감({self._kst(d.deadline)})이 지남" + ("" if a.get("v") else ", 기능 배포 전 초안"))
                else:
                    continue
                autosend.put(d.id, told=True)
        if missed and self.s.admin_chat_id:
            await app.bot.send_message(self.s.admin_chat_id, "⏰ 재시작했더니 마감이 지난 초안이 있어 자동 발송하지 않았다옹 (수정·승인은 가능):\n"
                                       + "\n".join(f"• {m}" for m in missed))
        if self.s.admin_chat_id:
            await app.bot.send_message(self.s.admin_chat_id, "🐱 경분이 비서가 출근했다옹! /help 로 사용법 확인")

    async def _post_shutdown(self, app: Application):
        log.warning("bot stop (pid %s, 작성 중: %s)", os.getpid(), ",".join(_busy) or "없음")

    def build(self) -> Application:
        if not self.s.telegram_token:
            raise SystemExit("TELEGRAM_BOT_TOKEN 이 .env 에 없습니다.")
        app = (ApplicationBuilder().token(self.s.telegram_token).post_init(self._post_init)
               .post_shutdown(self._post_shutdown).build())
        app.add_handler(CommandHandler(["start", "help"], self.cmd_start))
        app.add_handler(CommandHandler("id", self.cmd_id))
        app.add_handler(CommandHandler("run", self.cmd_run))
        app.add_handler(CommandHandler("status", self.cmd_status))
        app.add_handler(CommandHandler("regen", self.cmd_regen))
        app.add_handler(CommandHandler("replaycheck", self.cmd_replaycheck))
        app.add_handler(CommandHandler("alertlog", self.cmd_alertlog))
        app.add_handler(CommandHandler("log", self.cmd_log))
        app.add_handler(CommandHandler("deploy", self.cmd_deploy))
        app.add_handler(CommandHandler("sourcecheck", self.cmd_sourcecheck))
        app.add_handler(CommandHandler("flashlog", self.cmd_flashlog))
        app.add_handler(CommandHandler("sources", self.cmd_sources))
        app.add_handler(CommandHandler("autosend", self.cmd_autosend))
        app.add_handler(CommandHandler("autopause", self.cmd_autopause))
        app.add_handler(CommandHandler("autoresume", self.cmd_autoresume))
        app.add_handler(CommandHandler("pause", self.cmd_pause))
        app.add_handler(CommandHandler("resume", self.cmd_resume))
        app.add_handler(CommandHandler("event", self.cmd_event))
        app.add_handler(CommandHandler("events", self.cmd_events))
        app.add_handler(CommandHandler("delevent", self.cmd_delevent))
        app.add_handler(CommandHandler("setchannel", self.cmd_setchannel))
        for name in ("blog", "blogcheck", "blogon", "blogoff"):
            app.add_handler(CommandHandler(name, getattr(self, f"cmd_{name}")))
        app.add_handler(CallbackQueryHandler(self.on_button))
        app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.REPLY & filters.TEXT & ~filters.COMMAND,
                                       self.on_reply))
        app.add_handler(MessageHandler(filters.ChatType.PRIVATE & ~filters.REPLY & filters.TEXT & ~filters.COMMAND,
                                       self.on_text))
        app.add_error_handler(self.on_error)

        for kind in KINDS:
            t = self.s.briefings[kind].collect
            app.job_queue.run_daily(self.job_briefing, time=dtime(t.hour, t.minute, tzinfo=self.s.tz),
                                    data=kind, name=kind)
        for kind in US_KINDS:                  # 미국: 예약 시각의 시간대 그대로 (us_pre 는 뉴욕 08:45 → 서머타임 자동)
            sc = self.s.briefings.get(kind)
            if sc:
                t = sc.collect
                app.job_queue.run_daily(self.job_briefing, time=dtime(t.hour, t.minute, tzinfo=sc.tz or self.s.tz),
                                        data=kind, name=kind)
        us_alerts = (self.s.us or {}).get("alerts") or {}
        if us_alerts.get("enabled"):
            app.job_queue.run_repeating(self.job_us_alerts, interval=int(us_alerts.get("check_every_minutes", 5)) * 60,
                                        first=40, name="us_alerts")
        if self.s.alerts.get("enabled", True) and self.channel_for("alert"):
            minutes = int(self.s.alerts.get("check_every_minutes", 5))
            app.job_queue.run_repeating(self.job_alerts, interval=minutes * 60, first=30, name="alerts")
        ue = us_earnings.cfg(self.s)
        if self.s.us and ue["enabled"]:          # 미국 빅테크 실적 속보 (검수 요청, 채널 미설정이어도 초안은 만듦)
            app.job_queue.run_repeating(self.job_us_earnings, interval=ue["check_every_minutes"] * 60, first=50,
                                        name="us_earnings")
        if flash.cfg(self.s)["enabled"] and self.channel_for("flash"):
            app.job_queue.run_repeating(self.job_flash, interval=60, first=45, name="flash")
        if blog.enabled(self.s):                 # 시각·발표 트리거(release·bigtech)를 모두 이 job 하나가 봄
            app.job_queue.run_repeating(self.blog_tick, interval=BLOG_TICK, first=55, name="blog")
        else:
            log.info("blog: off")
        return app


def run(settings: Settings):
    BriefingBot(settings).build().run_polling(allowed_updates=Update.ALL_TYPES)
