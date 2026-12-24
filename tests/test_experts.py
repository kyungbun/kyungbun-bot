"""전문가 시각 (네이버 뉴스 검색 API) 테스트. 응답 형식 예시 기준이며 실제 기사가 아닙니다."""
import json
from pathlib import Path

from kyungbun.sources import experts
from kyungbun.writer import TemplateWriter

FIX = Path(__file__).parent / "fixtures"

SAMPLE = {"items": [
    {"title": "코스피, 美 반도체 강세에 상승 출발…&quot;메모리 우려 과도&quot;",
     "originallink": "https://www.hankyung.com/article/1", "link": "https://n.news.naver.com/1",
     "description": "<b>한지영</b> 키움증권 연구원은 &quot;메모리 업황 둔화 우려는 과도하다&quot;고 말했다.",
     "pubDate": "Mon, 07 Dec 2026 07:10:00 +0900"},
    {"title": "증시 전망", "originallink": "https://www.mk.co.kr/news/2", "link": "",
     "description": "삼성증권 김예시 수석연구원은 FOMC 전까지 관망세가 이어질 것으로 봤다.",
     "pubDate": "Mon, 07 Dec 2026 06:50:00 +0900"},
    {"title": "옛 기사", "originallink": "https://www.edaily.co.kr/3", "link": "",
     "description": "한지영 키움증권 연구원은 이전 전망을 내놨다.",
     "pubDate": "Mon, 07 Dec 2026 06:00:00 +0900"},
    {"title": "전문가 없는 기사", "originallink": "https://www.news1.kr/4", "link": "",
     "description": "이날 코스피는 1% 올랐다. 국내 증권 연구원들은 대체로 낙관했다.",
     "pubDate": "Mon, 07 Dec 2026 07:00:00 +0900"},
]}
NOW = 1796595000  # 2026-12-07 07:50 KST


def test_find_expert_both_orders():
    assert experts.find_expert("한지영 키움증권 연구원은 말했다") == {"name": "한지영", "firm": "키움증권", "title": "연구원"}
    assert experts.find_expert("키움증권 한지영 연구원은") == {"name": "한지영", "firm": "키움증권", "title": "연구원"}
    assert experts.find_expert("김예시 NH투자증권 리서치센터장은")["firm"] == "NH투자증권"
    assert experts.find_expert("국내 증권 연구원들은 낙관했다") is None


def test_parse_items_and_press():
    rows = experts.parse_items(SAMPLE)
    assert [r["name"] for r in rows] == ["한지영", "김예시", "한지영"]
    first = rows[0]
    assert first["source"] == "한국경제" and "<b>" not in first["summary"] and '"메모리' in first["summary"]
    assert experts.press_name("https://m.mk.co.kr/x") == "매일경제"
    assert experts.press_name("https://unknown-news.kr/a") == "unknown-news.kr"


PAGES = {  # 원문 페이지 (가짜): 발행 시각 + 본문
    "https://n.news.naver.com/1": (
        '<span class="_ARTICLE_DATE_TIME" data-date-time="2026-12-07 07:10:00">x</span>'
        '<article id="dic_area">코스피가 상승 출발했다. 한지영 키움증권 연구원은 "메모리 업황 둔화 우려는 과도하다"고 말했다. '
        '이어 "외국인 수급이 돌아오면 5,300선 회복도 가능하다"고 덧붙였다. 다른 문장이다.</article>'),
    "https://www.mk.co.kr/news/2": (
        '<meta property="article:published_time" content="2026-12-07T06:50:00+09:00">'
        '<p>삼성증권 김예시 수석연구원은 FOMC 전까지 관망세가 이어질 것으로 봤다.</p>'),
    "https://www.edaily.co.kr/3": '<p>한지영 키움증권 연구원은 이전 전망을 내놨다.</p>',   # 발행일 없음
}


def fake_fetch(url):
    page = PAGES[url]
    return experts._page_ts(page), experts._body(page)


def test_collect_verifies_with_original(monkeypatch):
    monkeypatch.setattr(experts, "search", lambda q, i, s, display=30: SAMPLE)
    rows, errors = experts.collect(["a", "b"], "id", "secret", NOW, max_age_hours=16, max_items=4, fetch=fake_fetch)
    assert [r["name"] for r in rows] == ["한지영", "김예시"]                  # 한 사람당 최신 1건
    assert rows[0]["verified_url"] == "https://n.news.naver.com/1"           # 네이버 원문 우선
    assert "5,300선 회복도 가능하다" in rows[0]["quote"] and "다른 문장" not in rows[0]["quote"]
    assert errors == []


def test_article_without_date_is_dropped(monkeypatch):
    only_old = {"items": [SAMPLE["items"][2]]}
    monkeypatch.setattr(experts, "search", lambda q, i, s, display=30: only_old)
    rows, errors = experts.collect(["a"], "id", "secret", NOW, fetch=fake_fetch)
    assert rows == [] and "발행일을 확인할 수 없음" in errors[0]


def test_republished_old_article_dropped_by_page_date(monkeypatch):
    """검색 날짜는 오늘이지만 원문은 지난주(재송고) + '다음 주' 표현 → 제외."""
    item = {"title": "증시 전망", "originallink": "https://www.hankyung.com/9", "link": "https://n.news.naver.com/9",
            "description": "한지영 키움증권 연구원은 다음 주 FOMC에서 25bp 인상이 유력하다고 말했다.",
            "pubDate": "Mon, 07 Dec 2026 07:00:00 +0900"}
    PAGES["https://n.news.naver.com/9"] = ('<x data-date-time="2026-12-03 08:00:00"></x><article id="dic_area">'
                                          '한지영 키움증권 연구원은 다음 주 FOMC에서 25bp 인상이 유력하다고 말했다.</article>')
    monkeypatch.setattr(experts, "search", lambda q, i, s, display=30: {"items": [item]})
    rows, errors = experts.collect(["a"], "id", "secret", NOW, max_age_hours=16, fetch=fake_fetch)
    assert rows == [] and "원문 발행일 기준" in errors[0]


def test_collect_reports_errors(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("401")
    monkeypatch.setattr(experts, "search", boom)
    rows, errors = experts.collect(["a"], "id", "secret", NOW)
    assert rows == [] and "401" in errors[0]


def _morning_with_experts():
    s = json.loads((FIX / "snapshot_morning.json").read_text(encoding="utf-8"))
    s["expert_views"] = experts.parse_items(SAMPLE)[:2]
    return s


def test_template_and_prompt_include_experts():
    s = _morning_with_experts()
    text = TemplateWriter().write(s, "up")
    assert "🎙 전문가 시각" in text and "• 키움증권 한지영: 코스피, 美 반도체" in text and "(한국경제)" in text
    from kyungbun import slots
    p, _ = slots.prompt(s, "up", [])
    assert "[전문가 발언]" in p and "한지영" in p and "요약문에 없는 의견" not in p  # 규칙은 시스템 프롬프트에


def test_no_keys_no_section():
    from kyungbun.collect import _experts
    from tests.test_bot_flow import make_settings
    errors = []
    assert _experts(make_settings(), "morning", errors, None, 16) == [] and errors == []


def test_hub_request_and_iso_dates(monkeypatch):
    seen = {}

    class R:
        def raise_for_status(self): pass
        def json(self): return {"items": []}

    def fake_get(url, params, headers, timeout):
        seen.update(url=url, headers=headers, params=params)
        return R()

    monkeypatch.setattr(experts.requests, "get", fake_get)
    experts.search("증시", "ID", "SECRET")
    assert seen["url"] == "https://naverapihub.apigw.ntruss.com/search/v1/news"
    assert seen["headers"] == {"X-NCP-APIGW-API-KEY-ID": "ID", "X-NCP-APIGW-API-KEY": "SECRET"}
    # 12/24 [11]: 2027-01-25 스펙 변경(sort=date 미제공, display 최대 20) 전후 모두 동작 [실제: 네이버 클라우드 공지 - 사용자 전달]
    assert "sort" not in seen["params"] and seen["params"]["display"] == 20
    experts.search("증시", "ID", "SECRET", 30)
    assert seen["params"]["display"] == 20                                  # 상한 20
    assert experts._parse_ts("2026-12-07T07:10:00+09:00") == experts._parse_ts("Mon, 07 Dec 2026 07:10:00 +0900")
    assert experts._parse_ts("엉뚱한 값") is None
