from playwright.sync_api import expect
from .test_readings import button
from . import test_session
from .test_stream import SERVER, open_discussion

accounts = test_session.accounts
MOCK_CATALOG = True
GUIDANCE = SERVER.replace(
    '        chunk(dict(role="assistant",content="先试"))',
    """
        request=json.loads(next(m["content"] for m in body["messages"] if m["role"]=="user"))
        assert "拒绝样本" not in str(request)
        goals=[s for s in request["sources"].values() if s.startswith("goal")]
        assert len(goals)==1
        goal=goals[0].split(" · ")[1]
        if request["scenario"]=="recommend" and body["messages"][-1]["role"]!="tool":
            args=json.dumps(dict(title="目标：高德拉特《目标》",reason=goal+"的练习"))
            tool=dict(index=0,id="call_1",type="function",function=dict(name="recommend",arguments=args))
            chunk(dict(role="assistant",tool_calls=[tool]))
            chunk({},"tool_calls")
            self.wfile.write(b"data: [DONE]"+bytes([10,10]))
            return
        chunk(dict(role="assistant", content=goal+"如何影响选择？"))
        chunk({},"stop")
        self.wfile.write(b"data: [DONE]"+bytes([10,10]))
        return
""",
)


def test_guidance(accounts, workspace, page):
    panel = open_discussion(accounts, workspace, page, GUIDANCE)
    button(panel, "画像与模板").click()
    for goal in ["拒绝样本", "协作", "历史"]:
        panel.get_by_label("画像内容").fill(goal)
        button(panel, "保存画像草稿").click()
        expect(panel.get_by_label("核对画像")).to_have_value(goal)
        button(panel, "拒绝画像" if goal == "拒绝样本" else "确认画像").click()
        expect(panel.get_by_label("核对画像")).to_have_count(0)
    expect(panel.get_by_label("画像内容")).to_have_css("display", "block")
    button(panel, "画像与模板").click()
    expect(panel.get_by_text("拒绝样本")).to_have_count(0)
    for i, (goal, scene) in enumerate(
        [("协作", "guide"), ("历史", "guide"), ("历史", "recommend")]
    ):
        panel.get_by_label("讨论场景").select_option(scene)
        panel.get_by_label("阅读目标 · 协作").select_option(
            "selected" if goal == "协作" else ""
        )
        panel.get_by_label("阅读目标 · 历史").select_option(
            "selected" if goal == "历史" else ""
        )
        panel.get_by_label("我的问题").fill("长安的荔枝")
        panel.get_by_label("仅授权本次问题和选中的文字").check()
        button(panel, "发送问题").click()
        expect(panel.get_by_text("已完成", exact=True)).to_have_count(
            i + 1, timeout=45000
        )
        expect(
            panel.get_by_text(goal + "如何影响选择？", exact=True).first
        ).to_be_visible()
    button(panel, "回答详情").first.click()
    expect(
        panel.locator(".answer-basis a").filter(has_text="画像").first
    ).to_be_visible()
    for width in [1280, 375]:
        page.set_viewport_size({"width": width, "height": 850})
        expect(panel.get_by_label("我的问题")).to_be_visible()
        assert panel.evaluate("el => el.scrollWidth <= el.clientWidth")
        assert panel.get_by_label("我的问题").evaluate(
            "el => el.clientWidth > el.closest('fieldset').clientWidth * 0.8"
        )
    button(panel, "荐书记录").click()
    expect(panel.get_by_text("1 · 目标", exact=True)).to_be_visible()
    expect(panel.get_by_text("历史的练习")).to_be_visible()
    button(panel, "加入想读").click()
    expect(panel.get_by_text("已加入书架")).to_be_visible()
    expect(button(page, "目标")).to_be_visible()
