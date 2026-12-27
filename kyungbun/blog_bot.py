"""블로그 초안의 텔레그램 쪽 (2026-12-27): 일정 확인, /blog·/blogcheck·/blogon·/blogoff, 버튼. 모두 관리자 DM 으로만 보낸다."""
from __future__ import annotations

import asyncio
import io
import logging
import os
from datetime import date, datetime

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from . import blog, blog_check, usage
from .config import KIND_LABEL

log = logging.getLogger(__name__)
TICK_SECONDS = 60
OFF = "📝 블로그 초안은 Claude 앱으로 받도록 꺼져 있어요 (config blog.enabled)"
OFF_SWITCH = "📝 전체 스위치(config blog.enabled)가 꺼져 있어요"


def kinds_help() -> str:
    return " · ".join(f"{k}({v[0]})" for k, v in blog.KINDS.items())


class BlogMixin:
    """BriefingBot 에 섞어 씀 (self.s 설정, self.writer, self._now, self._tell_admin, self._is_admin)."""

    _blog_lock: asyncio.Lock | None = None

    async def blog_tick(self, context):
        """1분마다: 지금 만들 블로그 초안이 있나. 이미 만드는 중이면 다음 분에."""
        self._blog_lock = self._blog_lock or asyncio.Lock()
        if self.paused or self._blog_lock.locked():
            return
        for kind, what in blog.due(self._now(), self.s, os.getpid()):
            now = self._now()
            name, day = blog.KINDS[kind][0], now.date()
            stamp = now.isoformat(timespec="seconds")
            if what == "run":
                await self._blog_make(context.bot, kind, day, auto=True)
            elif what == "holiday":
                blog.mark(day, kind, status="skipped", at=stamp)
                await self._tell_admin(context.bot, f"📝 {blog.short(day)} 오늘은 휴장일이라 국내 마감 초안 없음")
            else:
                need = KIND_LABEL[blog.WAIT_FOR[kind]]
                blog.mark(day, kind, status="waiting" if what == "waiting" else "skipped", at=stamp)
                await self._tell_admin(context.bot, f"📝 {name} 초안은 {need}이 채널로 나간 직후에 만듭니다 (아직 발송본 없음)" if what == "waiting"
                                       else f"📝 {need}이 오늘 채널로 나가지 않아 {name} 초안 없음")

    async def _blog_make(self, bot, kind: str, day: date, *, auto: bool = False, **kw):
        """만들어서 관리자에게 보냄. 재료 없음·잔액 부족·실패는 한 줄 안내."""
        from .bot import producing
        self._blog_lock = self._blog_lock or asyncio.Lock()
        name = blog.KINDS[kind][0]

        def note(status, **more):
            if auto:
                blog.mark(self._now().date(), kind, status=status, at=self._now().isoformat(timespec="seconds"), pid=os.getpid(), **more)
        async with self._blog_lock:
            b = usage.balance(self.s.raw.get("budget") or {}, self._now())
            if b and b["low"]:
                note("skipped")
                await self._tell_admin(bot, f"📝 AI 추정 잔액이 {usage.money(b['balance'])}로 기준보다 적어 {name} 블로그 초안을 건너뜁니다")
                return
            note("running", tries=((blog.load_runs().get(self._now().date().isoformat()) or {}).get(kind) or {}).get("tries", 0) + 1)
            try:
                with producing(f"blog_{kind}"):
                    r = await asyncio.to_thread(blog.generate, kind, day, self.s, self.writer, self._now(), **kw)
                    await self._blog_send(bot, r)
            except blog.NoMaterial as e:
                note("skipped")
                if not (auto and kind in ("release", "bigtech")):        # 사건이 있을 때만 쓰는 글: 없는 날마다 알리지 않음
                    await self._tell_admin(bot, str(e))
                return
            except Exception as e:  # noqa: BLE001
                log.exception("blog draft failed")
                note("failed")
                await self._tell_admin(bot, f"🚨 {name} 블로그 초안 실패 ({type(e).__name__}). 다시 만들기: /blog {kind} {day}")
                return
            note("done", fails=blog_check.fails(r["checks"]), warns=sum(c["mark"] == "⚠️" for c in r["checks"]))

    async def _blog_send(self, bot, r: dict):
        """머리말 → 본문 조각 → 검증(버튼) → txt 파일. parse_mode 없음."""
        kind, day, chat = r["mat"]["kind"], r["mat"]["day"], self.s.admin_chat_id
        if not chat:
            return
        await self._tell_admin(bot, f"📝 블로그 초안 | 카테고리: {blog.KINDS[kind][1]} | 첫 줄은 제목 칸으로")
        for part in blog.split(r["text"]):
            await self._tell_admin(bot, part)
        await self._blog_report(bot, r)
        await bot.send_document(chat, io.BytesIO(r["text"].encode("utf-8")), filename=f"blog_{day.replace('-', '')}_{kind}.txt")

    async def _blog_report(self, bot, r: dict):
        from .bot import _chunks
        kind, day = r["mat"]["kind"], r["mat"]["day"]
        rows = [[InlineKeyboardButton("🔄 다시 쓰기", callback_data=f"blog:re:{kind}:{day}"),
                 InlineKeyboardButton("✂️ 짧게", callback_data=f"blog:short:{kind}:{day}")]]
        if r["mat"].get("final_available") and any(c["group"] == "수급" and c["mark"] == "⚠️" for c in r["checks"]):
            rows.append([InlineKeyboardButton("📊 수급을 확정치로 바꿔 다시 쓰기", callback_data=f"blog:final:{kind}:{day}")])
        parts = _chunks(blog.report_text(r))
        for i, part in enumerate(parts):
            await self._tell_admin(bot, part, **({"reply_markup": InlineKeyboardMarkup(rows)} if i == len(parts) - 1 else {}))

    async def blog_button(self, bot, parts: list[str]):
        """blog:<re|short|final>:<종류>:<날짜>"""
        if not blog.enabled(self.s):
            await self._tell_admin(bot, OFF)
            return
        try:
            _, act, kind, iso = parts
            day = date.fromisoformat(iso)
            if act not in ("re", "short", "final") or kind not in blog.KINDS:
                raise ValueError(act)
        except ValueError:
            await self._tell_admin(bot, "📝 모르는 버튼입니다. /blog 로 다시 만들어 주세요")
            return
        old = blog.load(day, kind)
        kw: dict = {"brief": act == "short"}
        if act == "final":
            if not old or not old["mat"].get("final_available"):
                await self._tell_admin(bot, f"📝 저장된 확정치가 없습니다. /blog {kind} {day} 로 다시 만들어 주세요")
                return
            kw["final_flows"] = old["mat"]["final_available"]
        elif old:
            kw["mat"] = old["mat"]
        await self._tell_admin(bot, "📝 다시 쓰는 중입니다 (1~2분)")
        await self._blog_make(bot, kind, day, **kw)

    async def _blog_args(self, update, context, usage_text: str) -> tuple[str, date] | None:
        from .bot import parse_day
        args = list(context.args or [])
        day = parse_day(args[1] if len(args) > 1 else "", self._now().date())
        if not args or args[0] not in blog.KINDS or day is None or len(args) > 2:
            await update.message.reply_text(f"사용법: {usage_text}\n종류: {kinds_help()}")
            return None
        return args[0], day

    async def cmd_blog(self, update, context):
        if not self._is_admin(update):
            return
        if not blog.enabled(self.s):
            await self._tell_admin(context.bot, OFF)
            return
        if got := await self._blog_args(update, context, "/blog kr_close 2026-12-24"):
            await self._tell_admin(context.bot, f"📝 {blog.KINDS[got[0]][0]} {blog.short(got[1])} 초안을 만드는 중입니다 (1~2분)")
            await self._blog_make(context.bot, *got)

    async def cmd_blogcheck(self, update, context):
        """검증만: 저장된 초안이 있으면 그 글을, 없으면 AI 없이 만든 글을 지금 다시 검증."""
        if not self._is_admin(update):
            return
        if not blog.enabled(self.s):
            await self._tell_admin(context.bot, OFF)
            return
        if not (got := await self._blog_args(update, context, "/blogcheck kr_close 2026-12-24")):
            return
        try:
            r = await asyncio.to_thread(recheck, *got, self.s, self._now())
        except blog.NoMaterial as e:
            await self._tell_admin(context.bot, str(e))
            return
        await self._blog_report(context.bot, r)

    async def cmd_blogon(self, update, context):
        await self._blog_switch(update, context, True)

    async def cmd_blogoff(self, update, context):
        await self._blog_switch(update, context, False)

    async def _blog_switch(self, update, context, on: bool):
        if not self._is_admin(update):
            return
        if not blog.enabled(self.s):
            await self._tell_admin(context.bot, OFF_SWITCH)
            return
        args = list(context.args or [])
        if len(args) != 1 or args[0] not in blog.KINDS:
            await update.message.reply_text(f"사용법: /blog{'on' if on else 'off'} us_close\n종류: {kinds_help()}")
            return
        blog.set_enabled(args[0], on)
        c = blog.cfg(self.s)
        await update.message.reply_text(f"📝 {blog.KINDS[args[0]][0]} 자동 초안 {'켬' if on else '끔'} · 시각 {c['kinds'][args[0]]['at']:%H:%M}")

    def blog_status(self, now: datetime) -> str:
        try:
            return blog.status_line(self.s, now)
        except Exception as e:  # noqa: BLE001 - 설정이 잘못돼도 /status 는 나와야 함
            return f"• 📝 블로그 초안: 설정 확인 필요 ({e})"


def recheck(kind: str, day: date, settings, now: datetime, deps: dict | None = None) -> dict:
    old = blog.load(day, kind)
    if not old:
        r = blog.generate(kind, day, settings, None, now, deps=deps, keep=False)
        return {**r, "notes": ["저장된 초안이 없어 AI 없이 만든 글로 검증함", *r["notes"][1:]]}
    checks, stamp = blog_check.run(old["mat"], old["text"], settings, now, deps)
    r = {**old, "checks": checks, "stamp": stamp, "text": blog.with_warning(old["text"], blog_check.fails(checks))}
    blog.save(r)
    return r
