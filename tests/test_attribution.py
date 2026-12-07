"""뉴스 주어 섞임 검사 (모의 테스트). 문장: [실제: 12/8 아침 발송본, 사용자 보고] / 기사 제목: [임의]"""
from kyungbun import attribution, validate

BAD = "테슬라와 엔비디아가 스페이스X와의 합병 무산 여파로 급락했습니다."           # [실제: 12/8 발송본]
NEWS = [{"title": "테슬라, 스페이스X와 합병 논의 종료…주가 급락", "source": "A일보"},       # [임의]
        {"title": "엔비디아, 차익실현 매물에 3% 하락", "source": "B경제"}]                   # [임의]


def test_mixed_subject_flagged_without_key():
    snap = {"news": NEWS}
    fails = attribution.check(f"🇺🇸 간밤 미국장\n• {BAD}", snap)
    assert len(fails) == 1 and all(c in fails[0] for c in ("테슬라", "엔비디아"))


def test_split_sentences_pass():
    snap = {"news": NEWS}
    ok = "테슬라는 스페이스X와의 합병 논의 종료 소식에 하락했고, 엔비디아도 약세였습니다."
    assert attribution.check(ok, snap) == []           # 원인 표현이 붙은 기업 쌍(테슬라·스페이스X)은 같은 기사에 있음


def test_same_article_both_companies_passes():
    snap = {"news": [{"title": "엔비디아 실적 기대에 삼성전자·SK하이닉스 강세", "source": "C"}]}   # [임의]
    assert attribution.check("엔비디아 실적 기대에 삼성전자와 SK하이닉스가 강세였습니다.", snap) == []


def test_claude_judge_overrides_and_failure_keeps_fail():
    snap = {"news": NEWS}
    assert attribution.check(BAD, snap, judge=lambda s, a: {0: {"supported": True, "reason": "x"}}) == []
    fails = attribution.check(BAD, snap, judge=lambda s, a: {0: {"supported": False, "reason": "엔비디아는 합병과 무관"}})
    assert "엔비디아는 합병과 무관" in fails[0]

    def boom(s, a):
        raise TimeoutError
    assert "Claude 판정 실패" in attribution.check(BAD, snap, judge=boom)[0]


def test_wired_into_validate():
    snap = {"kind": "morning", "as_of": "2026-12-08 07:45 KST", "news": NEWS}
    assert any("뉴스 주어 섞임 의심" in f for f in validate.check(BAD, snap))
