"""실업수당: 노동부 자료의 week ending 이 본문에 쓸 주간과 같을 때만 씀 (2027-01-01 정비 [I]3).
날짜는 [실제: 12/31(목) 발표 = 12/26 로 끝난 주], 건수 188K [실제: 1/1 작업 환경 preview closing, ForexFactory·기사], 문장 꼴은 노동부 정례 문구, 나머지 [임의]."""
import sys
from datetime import datetime
from types import SimpleNamespace

import pytest

from kyungbun import flash, releases
from kyungbun.basis import KST

IT = {"name": releases.CLAIMS, "kst": datetime(2026, 12, 31, 22, 30, tzinfo=KST)}


def _pdf(monkeypatch, week, n="188,000"):
    text = f"In the week ending {week}, the advance figure for seasonally adjusted initial claims was {n}, an increase of 1,000 from the previous week's revised level."
    fake = SimpleNamespace(PdfReader=lambda b: SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: text)]))
    monkeypatch.setitem(sys.modules, "pypdf", fake)
    return flash.dol_source(IT, lambda url: b"")


def test_same_week_is_used(monkeypatch):
    got = _pdf(monkeypatch, "December 26")
    assert got["values"][""] == "188K"
    week = flash.claims_week(IT["kst"])
    assert f"{week.month}월 {week.day}일 주간" in releases.title(releases.CLAIMS, IT["kst"]) and (week.month, week.day) == (12, 26)       # 본문 주간 = 자료 주간


@pytest.mark.parametrize("week", ["December 19", "January 2"])
def test_other_week_is_rejected(monkeypatch, week):
    assert _pdf(monkeypatch, week) is None
