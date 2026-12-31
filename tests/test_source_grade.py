"""출처 등급 목록 하나 (2027-01-01 정비 [E]). 매체 이름은 [실제: 2027-01-01 구글 뉴스 매체별 조회]."""
import re
from pathlib import Path

import pytest

from kyungbun import flash, releases, tidy, us_collect, usnews
from kyungbun.sources import grade, news

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("name", ["연합뉴스", "Chosunbiz", "www.dt.co.kr", "SBS Biz", "MBN 홈페이지", "AP News", "AFP.com", "The New York Times", "뉴스핌", "이데일리TV"])
def test_major(name):
    assert grade.is_major(name) and not grade.excluded_source(name)


@pytest.mark.parametrize("name", ["스포츠동아", "스포츠경향", "TIKR.com", "The Motley Fool", "Zacks Investment Research", "Simply Wall St", "CoinNess", "www.decenter.kr", "블루밍비트",
                                  "톱뉴스", "티스토리", "Naver Blog", "bnt뉴스"])
def test_excluded(name):
    assert grade.excluded_source(name) and not grade.is_major(name)


@pytest.mark.parametrize("name", ["오피니언뉴스", "www.theconnectmoney.com", "Investing.com", "newscenter.co.kr"])
def test_neither(name):
    assert not grade.excluded_source(name) and not grade.is_major(name)


def test_only_one_list():
    """매체 이름을 코드 안에 따로 적어 두지 않음 (목록은 config.yaml 하나)."""
    for p in (ROOT / "kyungbun").rglob("*.py"):
        code = re.sub(r'""".*?"""|#[^\n]*', "", p.read_text(encoding="utf-8"), flags=re.S)
        assert not re.search(r"톱스타뉴스|이코노미블록|seoultopnews|blockmedia|Seeking Alpha", code), p.name


def test_corroboration_ignores_excluded(monkeypatch):
    """발표치 '2곳 일치'에도 제외 매체는 세지 않음 [실제: 1/1 작업 환경 preview 출처 목록에 블루밍비트·토큰포스트·스포탈코리아]."""
    rows = [{"source": s, "title": "신규 실업수당 청구 18만8천건", "summary": "", "published_ts": None} for s in ("연합뉴스", "토큰포스트", "스포탈코리아")]
    assert [s for s, _ in releases.news_texts(["q"], None, lambda q, h: rows)] == ["연합뉴스"]
    assert [a["source"] for a in flash.articles_for([{"name": releases.CLAIMS}], None, lambda q, h: rows)] == ["연합뉴스"] * len(flash.INDICATORS[releases.CLAIMS][1])


def test_us_news_keeps_dropped_and_warnings(monkeypatch):
    from types import SimpleNamespace
    rows = [{"title": "가나전자 인수 협상 결렬 공식화 소식", "source": "오피니언뉴스"}]                      # [임의]
    monkeypatch.setattr(us_collect.news, "collect", lambda *a, **k: (rows, []))
    snap = {}
    assert us_collect._news(SimpleNamespace(us={}, news={}), "us_close", 12, [], snap) == []
    assert snap["big_event_dropped"] == rows and snap["source_warnings"]
    assert usnews.check_big_events("• 가나전자 인수 협상 결렬 공식화 소식", snap)


def test_night_futures_article_not_collected():
    assert news.unrelated({"title": "코스피200 야간선물 0.94% 하락", "source": "연합뉴스"})                   # 숫자 [실제: 12/15], 매체 [임의]
    assert not news.unrelated({"title": "코스피200 야간선물 시장 개편", "source": "연합뉴스"})
    assert tidy.NIGHT_FUTURES is news.NIGHT_FUTURES
