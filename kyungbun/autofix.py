"""초안 자동 수정 (AI 호출 없음, 사용자 승인 2027-01-01): 검사 → 수정 → 전체 재검사, 최대 3회.

1) 정답이 계산되는 것: invariants.commands 의 답장 명령을 quickedit 로 적용 (사람이 답장하는 것과 같은 길)
2) 계산할 수 없는 것: 원인 줄을 찾아 지움. 첫 문장·한마디는 지우지 않고 코드가 만든 문장으로 바꿈. 추측으로 채우지 않음
   원인 줄 = 그 줄을 빼면(바꾸면) 그 문제가 사라지고 새 문제는 생기지 않는 줄
3) 보류: 문제가 남음 · 핵심 섹션이 빠짐 · 지운 줄이 너무 많음 · 값 표(핵심 섹션)의 줄이 원인
사람이 고친 글은 손대지 않고 검사만 한다 (fix=False).
"""
from __future__ import annotations

import logging
import random
import re
from dataclasses import dataclass, field

from . import coverage, facts, invariants, josa, quickedit, remarks, validate
from .config import US_KINDS

log = logging.getLogger(__name__)
ROUNDS = 3
MAX_DROP, MAX_SHARE = 4, 0.25            # 정답 계산 없이 지운 줄: 4줄 또는 본문 줄의 1/4 을 넘으면 보류
# 종류마다 이것이 없으면 브리핑이 아닌 섹션 (coverage.TABLE 의 키). 나머지 핵심 섹션은 자료가 있을 때만 요구
PRIMARY = {"morning": "us_market", "early": "kr_indexes", "midday": "kr_indexes", "closing": "kr_indexes", "weekly": "last_week",
           "us_close": "indexes", "us_pre": "futures", "us_weekly": "indexes"}
SCHEDULE = {"next_week", "tonight", "next_night"}          # 줄 하나가 빠져도 되는 핵심 섹션 (남는 줄이 있을 때)
FED = re.compile(r"(?:제롬\s?)?파월(?:\s?(?:연준\s?)?의장)?")
QUOTED = re.compile(r"'([^'\n]{6,})'")


@dataclass
class Step:
    old: str
    new: str                  # '' 이면 지움
    why: str
    kind: str                 # command(정답 계산) | drop(지움) | code(코드 문장)


@dataclass
class Result:
    text: str
    fails: list[str] = field(default_factory=list)       # 마지막 검사의 ❌
    risks: list[str] = field(default_factory=list)       # 마지막 검사의 위험한 ⚠️
    held: list[str] = field(default_factory=list)        # 자동 발송을 막는 이유 (비면 통과)
    steps: list[Step] = field(default_factory=list)
    first: list[str] = field(default_factory=list)       # 고치기 전 ❌ (주간 통계용)
    rounds: int = 0
    snap_changed: bool = False                           # 한마디 근거(remark_fact)를 바꿈 → 스냅샷 파일도 저장해야 함


class _Frozen:
    """첫 검사에서 받은 AI 판정을 다시 씀. 처음 보는 것은 묻지 않고 '확인 못 함 = 불합격'으로 (API 호출을 늘리지 않음)."""

    def __init__(self, fn):
        self.fn, self.memo, self.err, self.open = fn, {}, None, True

    def _ask(self, keys, call):
        if self.open and any(k not in self.memo for k in keys):
            self.open = False                             # 묻는 것은 한 번뿐 (첫 검사)
            try:
                self.memo.update(call())
            except Exception as e:  # noqa: BLE001
                self.err = e
        if self.err:
            raise self.err


class _Experts(_Frozen):
    def __call__(self, pairs):
        key = lambda p: (p["name"], p["summary"], p["quote"])                          # noqa: E731
        self._ask([key(p) for p in pairs], lambda: self._got(pairs, key))
        return {p["name"]: self.memo.get(key(p), {"same": False, "reason": "고친 뒤 다시 판정하지 않음"}) for p in pairs}

    def _got(self, pairs, key):
        got = self.fn(pairs) or {}
        return {key(p): got.get(p["name"]) or {} for p in pairs}


class _Attribution(_Frozen):
    def __call__(self, sents, arts):
        self._ask(sents, lambda: {s: v for i, v in (self.fn(sents, arts) or {}).items() if 0 <= i < len(sents) for s in [sents[i]]})
        return {i: self.memo[s] for i, s in enumerate(sents) if s in self.memo}


class _Check:
    def __init__(self, snap, judge, attribution):
        self.snap, self.judge = snap, _Experts(judge) if judge else None
        self.attribution = _Attribution(attribution) if attribution else None

    def fails(self, text: str) -> list[str]:
        out = validate.check(text, self.snap, self.judge, self.attribution)
        for j in (self.judge, self.attribution):          # 첫 검사가 끝나면 더는 묻지 않음 (이때 물을 것이 없었어도)
            if j:
                j.open = False
        return out

    def risks(self, text: str) -> list[str]:
        return validate.holds(text, self.snap)

    def all(self, text: str) -> list[str]:
        return list(dict.fromkeys(self.fails(text) + self.risks(text)))


# ---------- 줄 나누기 ----------
def _bullet(ln: str) -> bool:
    return ln.strip().startswith(("•", "·", "- "))


def _rows(text: str) -> list[tuple[int, str, str]]:
    """(줄 번호, 제목, 줄) 가운데 첫 두 줄·한마디·면책이 아닌 내용 줄."""
    out, head = [], ""
    for i, ln in enumerate(text.split("\n")):
        st = ln.strip()
        if not st:
            continue
        if not _bullet(ln):
            head = st
        if i > 1 and _bullet(ln):
            out.append((i, head, ln))
    return out


def _core(kind: str, head: str) -> str | None:
    """이 제목이 핵심 섹션이면 그 키."""
    return next((s.key for s in coverage.TABLE.get(kind, []) if re.search(s.head, head)), None)


def missing_core(text: str, snap: dict) -> list[str]:
    """빠진 핵심 섹션 이름: 종류의 뼈대 섹션은 언제나, 나머지는 자료가 있을 때."""
    kind, out = snap.get("kind"), []
    for s in coverage.TABLE.get(kind, []):
        if (s.key == PRIMARY.get(kind) or s.have(snap)) and not re.search(s.head, text, re.M):
            out.append(s.label)
    flat = re.sub(r"\s", "", text)
    for t in coverage.rows_for(kind) if kind in coverage.TABLE else []:          # 지수·금리·환율 줄 하나만 빠진 것도
        lost = [r["name"] for r in t.get(snap) if r.get("price") is not None and re.sub(r"\s|\([^()]*\)", "", r["name"]) not in re.sub(r"\([^()]*\)", "", flat)]
        out += [n for n in lost if n not in out]
    return out


def _without(text: str, gone: set[int]) -> str:
    """줄들을 빼되, 섹션의 내용 줄이 모두 빠지면 제목도 뺌."""
    lines = text.split("\n")
    rows = [(i, h) for i, h, _ in _rows(text)]
    heads = {h for i, h in rows if i in gone}
    empty = {h for h in heads if all(i in gone for i, x in rows if x == h)}
    keep = [ln for i, ln in enumerate(lines) if i not in gone and not (i > 1 and ln.strip() in empty)]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(keep)).strip()


# ---------- 코드 문장 ----------
def _key(ln: str) -> str:
    """숫자 줄의 이름 부분 ('• 코스피 5,177.80 🔽-1.16%' → '코스피')."""
    return re.split(r"\s[🔺🔽➖+\-]?\d|:", ln.strip().lstrip("•·- "), maxsplit=1)[0].strip()


def _code_lines(snap: dict, mood: str) -> dict[tuple[str, str], str]:
    """{(제목, 이름): 코드가 쓴 숫자 줄}."""
    from .writer import TemplateWriter, finalize
    w, blank = TemplateWriter(), {"headline": "", "remark": remarks.MARK}
    raw = w._us(snap, mood, blank) if snap.get("kind") in US_KINDS else w._kr(snap, mood, blank)
    return {(h, _key(ln)): ln for _, h, ln in _rows(finalize(raw, snap)) if re.search(r"\d", ln)}


def _greetings(snap: dict, mood: str) -> list[str]:
    from .writer import TemplateWriter, finalize
    w, blank = TemplateWriter(), {"headline": "", "remark": remarks.MARK}
    raw = w._us(snap, mood, blank) if snap.get("kind") in US_KINDS else w._kr(snap, mood, blank)
    lines = finalize(raw, snap).split("\n")
    base = [lines[1]] if len(lines) > 1 and lines[1].strip() else []
    return ([] if base and TURN.search(base[0]) else _index_greeting(snap, base)) + base


TURN = re.compile(r"돌아섰습니다")


def _index_greeting(snap: dict, base: list[str]) -> list[str]:
    """지수 등락만 말하는 첫 문장. '시장이 크게 흔들렸습니다' 같은 분위기 문장은 그날 숫자와 다를 수 있어 그보다 먼저 씀."""
    from .writer import _fmt_pct
    kind, emoji = snap.get("kind"), (base[0].split(" ", 1)[0] + " ") if base else ""
    key, names = ("global_markets", ("S&P500", "나스닥")) if kind == "morning" else ("kr_indexes", ("코스피", "코스닥"))
    if kind not in ("morning", "early", "midday", "closing"):
        return []
    rows = {r.get("name"): r for r in snap.get(key) or [] if r.get("change_pct") is not None}
    if any(n not in rows for n in names):
        return []
    a, b = (_fmt_pct(rows[n]["change_pct"]) for n in names)
    if kind == "morning":
        us = snap.get("us_session") or {}
        return [f"{emoji}{us['label']} 미국장은 S&P500 {a}, 나스닥 {b}로 마감했습니다."] if us.get("label") and not us.get("intraday") else []
    return [f"{emoji}코스피는 {a}, 코스닥은 {b}" + ("로 마감했습니다." if kind == "closing" else "입니다.")]


def _fewer(ln: str, prefix: str = "") -> list[str]:
    """여러 문장이면 둘째 문장부터 하나씩 뺀 것 (나머지는 그대로 살림). 첫 문장을 빼면 '같은 …' 처럼 가리킬 말이 없어져 빼지 않음."""
    sents = re.split(r"(?<=[가-힣)]\.)\s+", ln.removeprefix(prefix).strip())
    return [prefix + " ".join(sents[:i] + sents[i + 1:]) for i in reversed(range(1, len(sents)))]


def _remarks(text: str, snap: dict, mood: str) -> list[tuple[str, object]]:
    """한마디 후보: 코드가 계산한 사실 문장(facts) → 숫자 없는 문장 모음. 같은 글이면 같은 순서."""
    old = remarks.extract(text) or ""
    body = text.replace(old, "", 1) if old else text
    out = [(f.text, f) for f in facts.select(snap, body)[0][:4]]
    kind = snap.get("kind", "")
    rng = random.Random(len(text))
    pool = {remarks.pick(mood, rng, remarks.file_for(kind), "us" if kind in US_KINDS else "kr") for _ in range(6)}
    return out + [(p, None) for p in sorted(pool)]


# ---------- 고치기 ----------
def _commands(text: str, snap: dict) -> tuple[str, list[Step]]:
    steps = []
    if (new := josa.fix(text)) != text:
        steps, text = _diff(text, new, "조사", "command"), new
    found = validate.find(text, snap)
    for c in invariants.commands(text, found).splitlines():
        new, _, errs = quickedit.apply(text, c)
        if new is None or errs or new == text:
            continue
        why = next((f.why for f in found if c in str(f.command)), "") or next((f.why for f in found if f.command and f.level == "fail"), "다시 계산한 값")
        steps += _diff(text, new, why, "command")
        text = new
    if validate.person_warnings(text, snap) and not re.search(r"파월\s?전|전\s?(?:연준\s?)?의장", text):
        new = FED.sub("연준 의장", text)
        steps += _diff(text, new, "현재 연준 의장 이름과 다름", "command")
        text = new
    return text, steps


def _diff(a: str, b: str, why: str, kind: str) -> list[Step]:
    from .daystate import text_diff
    return [Step(x["old"], x["new"], why, kind) for x in text_diff(a, b)]


def _cites(issue: str, ln: str) -> bool:
    """메시지가 이 줄을 인용했는가 ('…' 안의 글은 줄여 쓴 것일 수 있음)."""
    body = ln.strip().lstrip("•·- ")
    return any(f.rstrip("….").lstrip("•·- ")[:30] in ln or (len(body) >= 8 and body[:20] in f) for f in QUOTED.findall(issue))


ABOUT_REMARK, ABOUT_FIRST = re.compile(r"한마디"), re.compile(r"첫 (?:문장|인사)|헤드라인")


def _order(issue: str, rows) -> list[int]:
    """원인일 것 같은 줄부터: 메시지가 인용한 줄 → 재료·체크포인트·전문가 → 나머지. 같은 순위면 아래 줄부터 (중복은 뒤의 것을 뺌)."""
    def rank(r):
        i, head, ln = r
        soft = bool(re.search(r"재료|체크포인트|포인트|전문가|이슈|대형주", head))
        return (not _cites(issue, ln), not soft, -i)
    return [r[0] for r in sorted(rows, key=rank)]


def _resolve(text: str, issue: str, before: list[str], chk: _Check, mood: str) -> tuple[str, Step | list[Step], bool] | None:
    """issue 를 없애는 가장 작은 변경. (새 글, 기록, remark_fact 바뀜)."""
    snap, kind = chk.snap, chk.snap.get("kind", "")
    known = set(before) - {issue}

    def ok(new: str) -> bool:
        return new != text and not (set(chk.all(new)) - known)

    lines = text.split("\n")
    rem = next((i for i, ln in enumerate(lines) if remarks.MARK in ln), None)
    rows = [r for r in _rows(text) if (c := _core(kind, r[1])) is None or c in SCHEDULE and sum(x[1] == r[1] for x in _rows(text)) > 1]
    about_remark = bool(ABOUT_REMARK.search(issue)) or (rem is not None and _cites(issue, lines[rem]))

    def remark():
        if rem is None:
            return None
        for short in _fewer(lines[rem], lines[rem].split(remarks.MARK, 1)[0] + remarks.MARK + " "):
            if ok(new := "\n".join([*lines[:rem], short, *lines[rem + 1:]])):
                return new, Step(lines[rem].strip(), short.strip(), issue, "code"), False
        was, prefix = (snap.get("remark_fact"), snap.get("remark_fact_cut")), lines[rem].split(remarks.MARK, 1)[0]
        from .writer import normalize_arrows, one_paren, set_fact
        for t, f in _remarks(text, snap, mood):
            new = "\n".join([*lines[:rem], f"{prefix}{remarks.MARK} {one_paren(normalize_arrows(t))}", *lines[rem + 1:]])
            set_fact(snap, f, t, was[1] or [], by_code=True)
            if ok(new):
                return new, Step(lines[rem].strip(), new.split("\n")[rem].strip(), issue, "code"), True
        snap["remark_fact"], snap["remark_fact_cut"] = was
        return None

    def greeting():
        for g in [*_fewer(lines[1]), *_greetings(snap, mood)] if len(lines) > 1 else []:
            new = "\n".join([lines[0], g, *lines[2:]])
            if ok(new):
                return new, Step(lines[1].strip(), g.strip(), issue, "code"), False
        return None

    def restore():
        code = _code_lines(snap, mood)
        for i, h, ln in _rows(text):
            want = code.get((h, _key(ln)))
            if want and want.strip() != ln.strip() and ok(new := "\n".join([*lines[:i], want, *lines[i + 1:]])):
                return new, Step(ln.strip(), want.strip(), issue, "command"), False
        return None

    def drop():
        from .writer import cause_only
        for i, _, ln in rows:                                 # 특징주: 결과 말을 잘라 원인만 남기면 되는가
            if (short := cause_only(ln)) != ln and ok(new := "\n".join([*lines[:i], short, *lines[i + 1:]])):
                return new, Step(ln.strip(), short.strip(), issue, "command"), False
        for i in _order(issue, rows):
            new = _without(text, {i})
            if ok(new):
                return new, Step(lines[i].strip(), "", issue, "drop"), False
        for head in dict.fromkeys(h for _, h, _ in reversed(rows)):        # 줄 하나로 안 되면 섹션째
            mine = [(i, ln) for i, h, ln in rows if h == head]
            if len(mine) > 1 and _core(kind, head) is None and ok(new := _without(text, {i for i, _ in mine})):
                return new, [Step(ln.strip(), "", issue, "drop") for _, ln in mine], False
        return None

    first = bool(ABOUT_FIRST.search(issue)) or (len(lines) > 1 and _cites(issue, lines[1]))
    todo = [restore, *([remark, greeting, drop] if about_remark else [greeting, drop, remark] if first else [drop, greeting, remark])]
    return next((got for fn in todo if (got := fn())), None)


def run(text: str, snap: dict | None, mood: str = "flat", judge=None, attribution=None, fix: bool = True) -> Result:
    """_run 이 오류로 멈춰도 검수 요청은 나가야 함 → 원래 글 그대로, 자동 발송은 보류."""
    import copy
    keep = copy.deepcopy(snap)
    try:
        return _run(text, snap, mood, judge, attribution, fix)
    except Exception as e:  # noqa: BLE001
        log.exception("autofix failed")
        if snap is not None:
            snap.clear()
            snap.update(keep)
        res = Result(text, held=[f"자동 검사·수정 오류: {type(e).__name__}: {str(e)[:120]}"])
        res.fails = res.first = validate.check(text, snap, judge)          # AI 에게 다시 묻지 않게 뉴스 주어는 단어 규칙으로
        return res


def _run(text: str, snap: dict | None, mood: str = "flat", judge=None, attribution=None, fix: bool = True) -> Result:
    """글 하나를 검사하고 (fix 면) 고친 뒤 다시 검사. judge·attribution: 기존 초안 검증이 쓰던 AI 판정 함수 (첫 검사에서 한 번만 부름)."""
    res = Result(text)
    if not snap:
        res.fails = validate.check(text, snap, judge, attribution)
        res.held = ["데이터 스냅샷이 없어 대조할 수 없음"]
        return res
    chk = _Check(snap, judge, attribution)
    fails = chk.fails(text)
    risks = chk.risks(text)
    res.first = list(fails)
    while fix and (fails or risks) and res.rounds < ROUNDS:
        res.rounds += 1
        start = text
        text, steps = _commands(text, snap)
        res.steps += steps
        issues = chk.all(text)
        gone_wrong = set(chk.all("\n".join(text.split("\n")[:1])))
        for issue in list(issues):
            if issue not in issues:                       # 앞 수정으로 함께 사라짐
                continue
            if issue in gone_wrong:                       # 글을 통째로 비워도 남는 문제 (수집 단계) → 보류
                continue
            got = _resolve(text, issue, issues, chk, mood)
            if not got:
                continue
            text, step, touched = got
            res.steps += step if isinstance(step, list) else [step]
            res.snap_changed |= touched
            issues = chk.all(text)
        fails, risks = chk.fails(text), chk.risks(text)
        if text == start:
            break
    res.text, res.fails, res.risks = text, fails, risks
    res.held = [f"❌ {f}" for f in fails] + [f"⚠️ {r}" for r in risks if r not in fails]
    if gone := missing_core(text, snap):
        res.held.append(f"핵심 섹션 빠짐: {', '.join(gone)}")
    dropped = sum(s.kind == "drop" for s in res.steps)
    total = len(_rows(res.text)) + dropped
    if dropped > MAX_DROP or (dropped > 1 and dropped > total * MAX_SHARE):
        res.held.append(f"지운 줄이 너무 많음: {dropped}줄 (본문 {total}줄)")
    return res
