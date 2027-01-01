"""숫자 뒤 조사를 읽는 소리에 맞춤 (12/29 [J]5, 종류 I). AI 없이 코드가 고침.

'5,183.64을' → '5,183.64를' (사 → 받침 없음), '15.43로' → '15.43으로' (삼 → 받침 ㅁ), '5,200을' (이백 → 받침 ㄱ).
단위가 붙으면 단위 끝소리로 (2027-01-01 [G]6): 원·만·건(ㄴ) 억·종목(ㄱ) 일·거래일(ㄹ) 달러·조·bp·포인트·배(받침 없음).
받침: 숫자 끝 자리를 읽는 소리로. 정수 끝이 0 이면 자리(십·백·천·만)로. '%'(퍼센트)·'%p'(포인트)는 받침 없음.
[실제: 12/29 초안 '5,183.64을', '15.43로']
"""
from __future__ import annotations

import re

NONE, RIEUL, OTHER = "none", "rieul", "other"
DIGIT = {"0": OTHER, "1": RIEUL, "2": NONE, "3": OTHER, "4": NONE, "5": NONE, "6": OTHER, "7": RIEUL, "8": RIEUL, "9": NONE}
PLACE = {1: OTHER, 2: OTHER, 3: OTHER, 4: OTHER}          # 십(ㅂ) 백(ㄱ) 천(ㄴ) 만(ㄴ), 그 위(십만·백만…)도 ㄴ·ㄱ 받침

PAIRS = {"을": ("를", "을", "을"), "를": ("를", "을", "을"), "이": ("가", "이", "이"), "가": ("가", "이", "이"),
         "은": ("는", "은", "은"), "는": ("는", "은", "은"), "과": ("와", "과", "과"), "와": ("와", "과", "과"),
         "으로": ("로", "로", "으로"), "로": ("로", "로", "으로")}
# 숫자(쉼표·소수) + 단위(없음·%·%p) + 조사, 조사 뒤는 띄어쓰기·문장부호·줄끝 (예: '5가지', '3이상', '로봇' 은 건드리지 않음)
UNIT = {"%p": NONE, "%": NONE, "bp": NONE, "포인트": NONE, "p": NONE, "달러": NONE, "조": NONE, "배": NONE, "개": NONE, "주": NONE, "원": OTHER, "만": OTHER,
        "건": OTHER, "명": OTHER, "억": OTHER, "종목": OTHER, "거래일": RIEUL, "일": RIEUL}
_UNITS = "|".join(sorted((re.escape(u) for u in UNIT), key=len, reverse=True))
NUM_JOSA = re.compile(rf"(?<![\d.,/:])(\d[\d,]*(?:\.\d+)?)((?:\s?(?:{_UNITS}))*)(으로|을|를|이|가|은|는|과|와|로)(?=[\s,.!?)…·]|$)")


def final(number: str, unit: str = "") -> str:
    if unit.strip():                                   # '1,200억원' → 끝 단위 '원'
        return UNIT[next(u for u in sorted(UNIT, key=len, reverse=True) if unit.endswith(u))]
    n = number.replace(",", "")
    if "." in n:
        return DIGIT[n[-1]]
    stripped = n.rstrip("0")
    zeros = len(n) - len(stripped)
    if not stripped:                                   # 0
        return OTHER
    return DIGIT[stripped[-1]] if zeros == 0 else OTHER


# 수급 주체(모두 받침 ㄴ) 뒤 조사. '(추정)' 은 읽지 않고 건너뜀 [실제: 2027-01-01 autofixcheck DM '기관가 10거래일 연속 순매수 뒤']
ACTOR_JOSA = re.compile(r"(외국인|기관|개인|기타법인)(\(추정\))?(가|는|를|와|로)(?=[\s,.]|$)")
ACTOR_FIX = {"가": "이", "는": "은", "를": "을", "와": "과", "로": "으로"}


def subject(name: str) -> str:
    """'기관' → '기관이', '개미' → '개미가' (괄호는 건너뛰고 읽음)."""
    ch = re.sub(r"\([^)]*\)$", "", name)[-1:]
    return name + ("이" if "가" <= ch <= "힣" and (ord(ch) - 0xAC00) % 28 else "가")


def fix(text: str) -> str:
    return ACTOR_JOSA.sub(lambda m: m[1] + (m[2] or "") + ACTOR_FIX[m[3]], _fix_numbers(text))


def _fix_numbers(text: str) -> str:
    def rep(m: re.Match) -> str:
        num, unit, j = m.group(1), m.group(2) or "", m.group(3)
        idx = {NONE: 0, RIEUL: 1, OTHER: 2}[final(num, unit)]
        return num + unit + PAIRS[j][idx]
    return NUM_JOSA.sub(rep, text)


def problems(text: str) -> list[str]:
    """고칠 것이 남은 줄 (답장 수정본 등 코드가 고치기 전 글)."""
    out = []
    for ln in text.splitlines():
        if fix(ln) != ln:
            bad = [m.group(0) for rx in (NUM_JOSA, ACTOR_JOSA) for m in rx.finditer(ln) if fix(m.group(0)) != m.group(0)]
            out.append(f"{'숫자 뒤' if _fix_numbers(ln) != ln else '주체 뒤'} 조사: '{', '.join(bad[:3])}' → '{', '.join(fix(b) for b in bad[:3])}'")
    return out
