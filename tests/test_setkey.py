from kyungbun import setkey


def test_setkey_replaces_and_appends(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# 주석\nTELEGRAM_BOT_TOKEN=old:token\nCHANNEL_KR=@kyungbun_kr\nDART_API_KEY=\n", encoding="utf-8")
    answers = iter(["new:token$&\\1", "", " 'naver-id' ", "naver-secret", "", ""])
    out = []
    got = setkey.main(env, ask=lambda prompt: next(answers), say=out.append)
    text = env.read_text(encoding="utf-8")
    assert "TELEGRAM_BOT_TOKEN=new:token$&\\1\n" in text and "old:token" not in text   # 특수문자 그대로
    assert "CHANNEL_KR=@kyungbun_kr" in text and text.startswith("# 주석")
    assert text.endswith("NAVER_CLIENT_ID=naver-id\nNAVER_CLIENT_SECRET=naver-secret\n")
    assert text.count("DART_API_KEY=") == 1 and set(got) == {"TELEGRAM_BOT_TOKEN", "NAVER_CLIENT_ID", "NAVER_CLIENT_SECRET"}
    assert oct(env.stat().st_mode)[-3:] == "600"
    assert "new:token" not in "".join(out)        # 화면에는 끝 4자리만


def test_setkey_nothing(tmp_path):
    env = tmp_path / ".env"
    env.write_text("A=1\n", encoding="utf-8")
    setkey.main(env, ask=lambda p: "", say=lambda s: None)
    assert env.read_text(encoding="utf-8") == "A=1\n"
