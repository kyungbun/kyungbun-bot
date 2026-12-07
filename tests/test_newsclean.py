from kyungbun import newsclean, validate

SNAP = {"global_markets": [{"symbol": "KRW=X", "name": "원/달러 환율", "price": 1312.87, "prev_close": 1318.1, "change": -5.23}],
        "kr_previous_close": [{"code": "KOSPI", "name": "코스피", "price": 5241.55, "change": 12.0}]}


def test_merge_same_source_same_topic():
    rows = [{"title": "뉴욕증시, 엔비디아 급락에 나스닥 2%대 하락", "source": "뉴스핌"},
            {"title": "[뉴욕증시] 나스닥 2% 하락…엔비디아 약세 여파", "source": "뉴스핌"},
            {"title": "나스닥 2% 하락, 엔비디아 약세", "source": "연합뉴스"},          # 다른 언론사는 그대로
            {"title": "유가, 중동 긴장에 3% 상승", "source": "뉴스핌"}]               # 같은 언론사 다른 주제
    out, notes = newsclean.merge_same_source(rows)
    assert [(r["title"][:4], r["source"]) for r in out] == [("뉴욕증시", "뉴스핌"), ("나스닥 ", "연합뉴스"), ("유가, ", "뉴스핌")]
    assert out[0]["also"] == ["[뉴욕증시] 나스닥 2% 하락…엔비디아 약세 여파"] and len(notes) == 1


def test_scrub_article_price_that_differs_from_data():
    rows = [{"title": "원·달러 환율 1,314.4원 마감…달러 강세", "source": "뉴스1"},
            {"title": "환율 1,312.9원 마감", "source": "A"},                              # 데이터와 같음(반올림) → 유지
            {"title": "코스피 5,180.20포인트 출발", "source": "B"}]
    out, notes = newsclean.scrub_prices(rows, SNAP)
    assert out[0]["title"] == "원·달러 환율 마감…달러 강세"
    assert out[1]["title"] == "환율 1,312.9원 마감"
    assert out[2]["title"] == "코스피 출발"
    assert len(notes) == 2 and "1,314.4원" in notes[0]


def test_validate_catches_article_price_in_text():
    bad = "• 환율이 1,314.4원까지 올랐습니다 (뉴스1)"
    assert validate.check_article_prices(bad, SNAP) == ["데이터와 다른 시세 숫자: 환율 '1,314.4원' (• 환율이 1,314.4원까지 올랐습니다 (뉴스1))"]
    assert validate.check_article_prices("• 원/달러 환율 1,312.87원", SNAP) == []
    assert validate.check_article_prices("• 환율 1,314.4원", {}) == []                     # 데이터 없으면 판단 안 함


def test_snapshot_clean_records_audit():
    snap = {**SNAP, "news": [{"title": "원·달러 환율 1,314.4원 마감", "source": "뉴스1"}]}
    newsclean.clean(snap)
    assert snap["news"][0]["title"] == "원·달러 환율 마감" and snap["news_audit"]
