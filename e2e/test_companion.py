from playwright.sync_api import expect

from . import test_session
from .test_readings import begin, button

accounts = test_session.accounts


def test_prepare_and_revoke(accounts, workspace, page):
    _, docker = workspace
    docker(
        "exec",
        "-T",
        "postgres",
        "psql",
        "-U",
        "afterread_migrate",
        "-d",
        "afterread_dev",
        "-v",
        "ON_ERROR_STOP=1",
        "-c",
        """
        WITH model AS (INSERT INTO model_bindings(purpose,alias,recipient,revision,enabled)
            VALUES ('chat','paper','North',1,true) RETURNING id)
        INSERT INTO model_defaults(purpose,binding_id) SELECT 'chat',id FROM model;
    """,
    )
    begin(page, accounts, "荔枝")
    page.get_by_role("textbox", name="笔记正文").fill("先看期限")
    button(page, "保存笔记").click()
    expect(page.locator("article.note")).to_contain_text("先看期限")
    button(page, "本遍讨论").click()
    panel = page.locator(".companion")
    button(panel, "新建讨论").click()
    panel.get_by_label("我的问题").fill("怎样安排？")
    expect(panel.get_by_text("paper · North · 第 1 版")).to_be_visible()
    panel.get_by_label("先看期限", exact=False).select_option("selected")
    confirm = button(panel, "准备问题")
    expect(confirm).to_be_disabled()
    panel.get_by_label("仅授权本次问题和选中的文字").check()
    panel.get_by_label("先看期限", exact=False).select_option("excluded")
    expect(confirm).to_be_disabled()
    panel.get_by_label("先看期限", exact=False).select_option("selected")
    panel.get_by_label("仅授权本次问题和选中的文字").check()
    confirm.click()
    expect(panel.get_by_text("等待启动", exact=True)).to_be_visible()
    page.reload()
    button(page, "本遍讨论").click()
    button(panel, "打开讨论").click()
    expect(panel.get_by_text("怎样安排？", exact=True)).to_be_visible()
    button(panel, "管理授权").click()
    button(panel, "撤回授权").first.click()
    expect(panel.get_by_text("已取消", exact=True)).to_be_visible()
    panel.get_by_label("先看期限", exact=False).select_option("selected")
    panel.get_by_text("单独管理持续授权").click()
    button(panel, "确认持续授权").click()
    expect(panel.get_by_text("已保存持续授权。")).to_be_visible()
    expect(button(panel, "撤回授权")).to_have_count(1)
    button(panel, "撤回授权").click()
    expect(button(panel, "撤回授权")).to_have_count(0)
    expect(page.locator("article.note")).to_contain_text("先看期限")
    button(page, "返回书架").click()
    button(page, "书房讨论").click()
    button(panel, "新建讨论").click()
    expect(panel.get_by_label("我的问题")).to_be_visible()
    expect(panel.get_by_text("怎样安排？", exact=True)).to_have_count(0)
