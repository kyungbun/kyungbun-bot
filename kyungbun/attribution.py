"""뉴스 요약의 주어 섞임 검사: '테슬라와 엔비디아가 스페이스X 합병 무산 여파로 급락' 처럼
서로 다른 기사의 사건·원인을 한 주어로 묶은 문장을 찾습니다.

규칙(키 없이): 원인 표현('여파로', '때문에', '영향으로' 등)이 있는 문장에 기업이 2곳 이상 나오면,
그 기업들이 모두 함께 나오는 기사(제목·같은 주제로 합쳐진 제목)가 하나라도 있어야 합니다. 없으면 의심 문장.
Claude 판정(judge)이 있으면 의심 문장마다 기사 목록과 비교해 기업·사건 조합이 실제 기사에 있는지 다시 봅니다.
"""
from __future__ import annotations

import re

COMPANIES = [
    # 미국
    "엔비디아", "애플", "마이크로소프트", "알파벳", "구글", "아마존", "메타", "브로드컴", "테슬라", "스페이스X",
    "오픈AI", "마이크론", "AMD", "인텔", "TSMC", "퀄컴", "넷플릭스", "오라클", "팔란티어", "코스트코", "어도비",
    "세일즈포스", "ASML", "ARM", "슈퍼마이크로", "버크셔", "JP모건", "골드만삭스", "보잉", "일라이릴리", "노보노디스크",
    "월마트", "디즈니", "코인베이스", "샤오미", "알리바바", "텐센트", "BYD", "소프트뱅크",
    # 국내
    "삼성전자", "SK하이닉스", "LG에너지솔루션", "삼성바이오로직스", "현대차", "기아", "셀트리온", "네이버", "카카오",
    "한화에어로스페이스", "포스코", "LG화학", "삼성SDI", "KB금융", "신한지주", "HD현대", "한미반도체", "에코프로",
    "알테오젠", "두산에너빌리티", "SK이노베이션", "LG전자", "삼성물산", "현대모비스", "HMM", "크래프톤",
]
CAUSAL = re.compile(r"여파|때문|영향으로|영향에|영향을 받|(?:으)?로 인해|탓|덕분|힘입어|부담에|우려에|기대에|소식에|무산|에 따라")


def _names(snap: dict) -> list[str]:
    extra = [r.get("name", "") for rows in (snap.get("rankings") or {}).values() for r in rows]
    names = {n for n in COMPANIES + extra if n and len(n) >= 2}
    # 긴 이름 먼저 (예: 'SK하이닉스' 안의 다른 이름과 겹치지 않게)
    return sorted(names, key=len, reverse=True)


def companies_in(text: str, names: list[str]) -> list[str]:
    found, rest = [], text
    for n in names:
        if n in rest:
            found.append(n)
            rest = rest.replace(n, " ")
    return found


def sentences(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        line = line.strip(" •·-\t")
        out += [s.strip() for s in re.split(r"(?<=[.!?。])\s+|(?<=다\.)", line) if s.strip()]
    return out


def clauses(sentence: str) -> list[str]:
    """'A는 ~소식에 하락했고, B도 약세였습니다' → 절 단위로 (연결어미 뒤 쉼표에서 나눔)."""
    return [c for c in re.split(r"(?<=[고며만서나])\s*,\s*", sentence) if c.strip()]


def articles(snap: dict) -> list[str]:
    """기사 한 건 = 제목 + 같은 주제로 합쳐진 제목들."""
    out = []
    for n in snap.get("news") or []:
        parts = [n.get("title", ""), n.get("summary", "") or n.get("description", "")]
        parts += [a.get("title", "") if isinstance(a, dict) else str(a) for a in n.get("also") or []]
        out.append(" ".join(p for p in parts if p))
    return out


def suspects(text: str, snap: dict) -> list[dict]:
    """[{'sentence', 'companies'}] - 원인 표현 + 기업 2곳 이상인 절인데, 그 기업들이 함께 나오는 기사가 없는 문장."""
    names = _names(snap)
    arts = articles(snap)
    out = []
    for sent in sentences(text):
        if sent.startswith(("🐱", "⚠️")):
            continue
        for s in clauses(sent):
            cos = companies_in(s, names) if CAUSAL.search(s) else []
            if len(cos) >= 2 and not any(all(c in a for c in cos) for a in arts):
                out.append({"sentence": sent, "companies": cos})
                break
    return out


def check(text: str, snap: dict, judge=None) -> list[str]:
    found = suspects(text, snap)
    if not found:
        return []
    verdicts = {}
    if judge:
        try:
            verdicts = judge([f["sentence"] for f in found], articles(snap))
        except Exception as e:  # noqa: BLE001 - 판정 실패 시 규칙 결과대로 실패 처리
            verdicts = {}
            found[0]["note"] = f"(Claude 판정 실패: {type(e).__name__})"
    fails = []
    for i, f in enumerate(found):
        v = verdicts.get(i)
        if v and v.get("supported"):
            continue
        why = (v or {}).get("reason") or f"{'·'.join(f['companies'])} 이(가) 함께 나오는 기사 없음"
        fails.append(f"뉴스 주어 섞임 의심: \"{f['sentence'][:80]}\" - {why}{f.get('note', '')}")
    return fails
