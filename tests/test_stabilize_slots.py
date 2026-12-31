"""안정화 2-1: 숫자는 코드가, 문장은 AI 가 (모의 테스트: AI 응답·스냅샷 fixture 는 [임의], 실제 문장은 표시)."""
import json
import re
from pathlib import Path

import pytest

from kyungbun import slots, validate, writer
from kyungbun.writer import ClaudeWriter, TemplateWriter

FIX = Path(__file__).parent / "fixtures"


def _snap(kind="closing"):
    s = json.loads((FIX / "snapshot_midday.json").read_text(encoding="utf-8"))
    s["kind"] = kind
    s["kr_indexes"] = [{**r, "change_pct": p} for r, p in zip(s["kr_indexes"], (1.08, 0.98))]     # 배수 1.5 미만 → 한마디 사실 후보 없음 [임의]
    s["news"] = [{"title": "SK하이닉스, 2조3000억원 규모 공급 계약…3분기 매출 16.2% 증가", "source": "한국경제", "link": "a"}]   # [임의]
    return s


def _writer(*answers):
    w = ClaudeWriter.__new__(ClaudeWriter)
    w.prompts, left = [], list(answers)

    def ask(prompt, purpose="", system=None):
        w.prompts.append((prompt, system))
        a = left.pop(0) if len(left) > 1 else left[0]
        return a if isinstance(a, str) else json.dumps(a, ensure_ascii=False)
    w._ask = ask
    return w


GOOD = {"headline": "코스피는 {kospi.pct} 움직였습니다.", "remark": "", "features": [], "checkpoints": []}


def test_numbers_come_from_code():
    s = _snap()
    price = next(r for r in s["kr_indexes"] if r["name"] == "코스피")
    w = _writer(GOOD)
    text = w.write(s, "up")
    assert f"코스피는 {writer._fmt_pct(price['change_pct'])} 움직였습니다." in text and s["slot_notes"] == []
    assert len(w.prompts) == 1 and "{kospi.pct} = " in w.prompts[0][0] and "자리표시자" in w.prompts[0][1]
    # 숫자 줄은 비상용 초안(코드)과 글자까지 같음
    rows = [ln for ln in TemplateWriter().write(s, "up").splitlines() if ln.startswith("• 코스")]
    assert rows and all(r in text for r in rows)


@pytest.mark.parametrize("bad", [
    "코스피가 5,064.32로 마감했습니다.", "코스피가 +1.2% 올랐습니다.", "외국인이 12일 연속 팔았습니다.",       # 12일 [실제: 12/22]
    "{kospi.pctt} 올랐습니다.", "장이 {kospi.pct 올랐습니다."])
@pytest.mark.parametrize("slot", ["headline", "remark"])
def test_any_number_outside_placeholder_fails_everywhere(bad, slot):
    s = _snap()
    w = _writer({**GOOD, slot: bad})
    text = w.write(s, "up")
    assert len(w.prompts) == 2 and "규칙에 어긋났다" in w.prompts[1][0]                   # 한 번 다시 물음
    if slot == "remark":                                                                  # 후보가 없으면 한마디를 묻지 않음 → test_facts.py
        return
    assert s["slot_notes"] and bad not in text                                            # 코드 문장으로 대신
    assert any("AI 문장 규칙 위반" in x for x in validate.warnings(text, s))


def test_retry_success_leaves_no_note():
    s = _snap()
    assert "움직였습니다" in _writer({**GOOD, "headline": "코스피 5,000 돌파"}, GOOD).write(s, "up") and s["slot_notes"] == []


def test_feature_pct_and_source_by_code_and_article_numbers_only_from_article():
    s = _snap()
    r = slots.stocks(s)["SK하이닉스"]
    f = {"name": "SK하이닉스", "reason": "{n0.1} 규모 공급 계약", "news": 0}
    s["bigcap"], s["theme_outcome"] = {}, {}
    text = _writer({**GOOD, "features": [f, {"name": "없는종목", "reason": "계약", "news": 0},
                                         {"name": "삼성전자", "reason": "계약", "news": 9}]}).write(s, "up")
    assert f"• SK하이닉스 {writer._fmt_pct(r['change_pct'])} - 2조3000억원 규모 공급 계약 (한국경제)" in text
    assert "없는종목" not in text


def test_mark_and_names():
    t = {}
    assert slots.mark("n0", "나스닥100·S&P500 선물, 12/23(수) 22:30 근원 PCE 0.2%", t) == \
        "나스닥100·S&P500 선물, {n0.1=12/23(수)} {n0.2=22:30} 근원 PCE {n0.3=0.2%}"           # [실제: 12/23 일정]
    assert t == {"n0.1": "12/23(수)", "n0.2": "22:30", "n0.3": "0.2%"}
    assert slots.digits_outside("HBM4·미국 10년물·러셀2000·2차전지 5G") == []
    assert slots.fill("{n0.3=0.2%} 상승", t)[0] == "0.2% 상승"


@pytest.mark.parametrize("kind", list(slots.SPEC))
def test_every_kind_composes_in_order(kind):
    base = {"morning": "snapshot_morning.json"}.get(kind, "snapshot_midday.json")
    s = json.loads((FIX / base).read_text(encoding="utf-8"))
    s.update(kind=kind, us_session={"label": "간밤", "date": "12/23(수)"})
    s["news"] = [{"title": "정책 발표", "source": "연합뉴스", "link": "x"}]
    a = {k: [{"text": "정책 발표가 있었습니다", "news": 0}] if k in ("issues", "drivers") else
         ["반도체 업종의 거래대금이 관건입니다"] if k == "checkpoints" else [] for k in slots.SPEC[kind]}
    text = _writer({**a, "headline": "차분한 하루입니다.", "remark": "업종마다 폭이 달랐습니다."}).write(s, "flat")
    assert "차분한 하루입니다." in text.split("\n")[1] and "🐱 경분이 한마디: " in text and "업종마다 폭이 달랐습니다" not in text   # 고른 사실 id 없는 문장은 안 나감
    assert all("한마디" in n for n in s["slot_notes"]) and text.endswith(writer.DISCLAIMER)
    heads = [b.split("\n")[0] for b in text.split("\n\n")[1:-2]]
    pos = [next((i for i, rx in enumerate(slots.ORDER[kind]) if re.search(rx, h)), None) for h in heads]
    pos = [p for p in pos if p is not None]
    assert pos == sorted(pos), heads


def test_bad_json_twice_raises():
    with pytest.raises(RuntimeError):
        _writer("그냥 글").write(_snap(), "up")                 # → 봇이 숫자만 넣은 비상 초안으로


def test_revise_rejects_invented_numbers():
    s, draft = _snap(), "🔔 제목\n• 코스피 5,000.00 🔺+1.00%"                               # [임의]
    assert "짧게" in _writer(draft + "\n짧게").revise(draft, "짧게", s)
    with pytest.raises(ValueError, match="77"):
        _writer(draft + "\n77% 급등").revise(draft, "짧게", s)
    assert "77%" in _writer(draft + "\n77% 급등").revise(draft, "77% 를 넣어줘", s)
