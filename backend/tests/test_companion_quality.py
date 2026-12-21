from afterread.companion.citations import verified_quotes
from afterread.companion.tools import Work


def test_distinct_exact_quotes_only():
    text = "跨团队交接时的等待也许比路上耗时更难预测"
    sources = {1: "原文：" + text, 2: "计划本周完成风险核验", 3: "本周完成风险核验"}
    answer = f"「{text}」和“本周完成风险核验”"
    assert verified_quotes(answer, sources, {}) == {1: text}
    assert verified_quotes(text, sources, {}) == {}
    assert verified_quotes("「跨团队交接时的迟疑」", sources, {}) == {}
    assert verified_quotes("等待", sources, {1: "等待", 2: "等待"}) == {1: "等待"}


def test_book_title():
    work = Work("demo", "recommend", 1, {}, None, None)
    assert work.recommend("目标：高德拉特《目标》", "项目管理")
    assert not work.recommend("目标", "重复")
    assert work.recommend("《清单革命》", "交接")
    assert work.recommend("《史记》选读", "保留完整题名")
    assert [title for title, _ in work.recommendations] == [
        "目标",
        "清单革命",
        "《史记》选读",
    ]
