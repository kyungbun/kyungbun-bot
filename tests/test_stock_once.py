"""같은 종목·같은 기사는 글 전체에서 한 섹션에만 (2027-01-01 정비 [F]3). 종목 배치 [실제: 12/14 12:30·12/28 마감], 숫자 [임의]."""
from kyungbun import tidy

ROWS = [{"name": n, "change_pct": p} for n, p in (("엔키화이트햇", 12.3), ("삼성전자", 1.1), ("SK하이닉스", 2.2), ("셀트리온", 3.2), ("현대차", -0.5))]


def _run(kind, body):
    return tidy.run("제목\n인사\n\n" + body, {"kind": kind, "as_of": "2026-12-28 16:00 KST", "watch_stocks": ROWS})


def test_material_vs_strong():
    out, notes = _run("midday", "📰 오전장을 움직인 재료\n• 엔키화이트햇(🔺+12.30%) 보안 수주\n\n💪 강세 종목\n• 엔키화이트햇 🔺+12.30% - 정부 보안 사업 수주 (뉴스1)")
    assert out.count("엔키화이트햇") == 1 and "강세 종목" in out and "재료" not in out and notes


def test_morning_signal_vs_features_and_bigcap():
    out, _ = _run("closing", "🌅 아침 신호 대비\n• 반도체 신호대로 삼성전자 🔺+1.10%, SK하이닉스 🔺+2.20%\n\n🔥 오늘의 특징주\n• SK하이닉스 🔺+2.20% - 신규 공급 계약 (뉴스1)\n"
                             "• 셀트리온 🔺+3.20% - 미국 허가 (뉴스1)\n\n🏢 대형주 흐름\n• 삼성전자 🔺+1.10% · 현대차 🔽-0.50%")
    assert out.count("SK하이닉스") == 1 and out.count("삼성전자") == 1 and "• 현대차 🔽-0.50%" in out and "셀트리온" in out


def test_reason_may_name_other_company():
    body = "🔥 오늘의 특징주\n• 셀트리온 🔺+3.20% - 삼성전자와 공동 개발 (뉴스1)\n\n🏢 대형주 흐름\n• 삼성전자 🔺+1.10%"
    out, notes = _run("closing", body)
    assert body in out and not notes


def test_other_kinds_untouched():
    body = "📰 간밤 이슈\n• 삼성전자 투자\n\n🔥 특징주\n• 삼성전자 🔺+1.10% - 투자 (뉴스1)"
    assert body in _run("morning", body)[0]
