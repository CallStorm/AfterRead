from playwright.sync_api import expect

from . import test_session
from .test_readings import begin, button
from .test_models import CATALOG

accounts = test_session.accounts
MOCK_CATALOG = True
SERVER = CATALOG.replace('purpose="chat"', 'purpose="vision"').replace(
    "    def do_GET",
    """
    def do_POST(self):
        import base64,hashlib
        assert self.path=="/v1/chat/completions"
        assert self.headers["Authorization"]=="Bearer fictional-test-catalog-key"
        body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert body["model"]=="paper"
        images=[item["image_url"]["url"] for msg in body["messages"] for item in msg["content"] if item["type"]=="image_url"]
        assert len(images)==1
        data=base64.b64decode(images[0].split(",")[1])
        with open("/tmp/received","a") as f:
            f.write(hashlib.sha256(data).hexdigest())
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"choices":[{"finish_reason":"stop","message":{"content":"Page B"}}]}')
    def do_GET""",
)


def test_ocr(accounts, workspace, page):
    _, docker = workspace
    docker("exec", "-d", "-T", "worker", "python", "-c", SERVER)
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
        VALUES ('vision','paper','North',1,true) RETURNING id)
        INSERT INTO model_defaults(purpose,binding_id) SELECT 'vision',id FROM model;
    """,
    )
    external = []
    page.on(
        "request",
        lambda r: external.append(r.url)
        if not r.url.startswith(accounts + "/")
        else None,
    )
    begin(page, accounts, "三张书摘")
    editor = page.get_by_role("textbox", name="笔记正文")
    editor.fill("我的原话")
    writes = []

    def track(request):
        if request.method in ("POST","PUT") and "/api/v1/assets" in request.url:
            writes.append(request.method)

    page.on("request", track)
    await_hash = editor.evaluate("""async element=>{
        const dt=new DataTransfer()
        const hashes=[]
        for(const color of ['red','green','blue']){
            const c=document.createElement('canvas')
            c.width=c.height=16
            const g=c.getContext('2d')
            g.fillStyle=color
            g.fillRect(0,0,16,16)
            const blob=await new Promise(resolve=>c.toBlob(resolve))
            hashes.push(Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',await blob.arrayBuffer())),v=>v.toString(16).padStart(2,'0')).join(''))
            dt.items.add(new File([blob],color+'.png',{type:'image/png'}))
        }
        element.dispatchEvent(new ClipboardEvent('paste',{clipboardData:dt,bubbles:true,cancelable:true}))
        return hashes[1]
    }""")
    uploads = page.locator(".uploads").get_by_role("status")
    expect(uploads).to_have_count(3)
    expect(uploads).to_have_text(["已上传"] * 3, timeout=30000)
    assert writes == ["POST", "PUT"] * 3
    button(page, "保存笔记").click()
    note = page.locator("article.note")
    expect(note.locator("img")).to_have_count(3)
    button(note, "识别图片").click()
    note.get_by_label("选择原图").select_option(index=2)
    expect(button(note, "开始识别")).to_be_disabled()
    note.get_by_label("仅本次发送第 2 张原图").check()
    button(note, "开始识别").click()
    expect(note.get_by_text("Page B", exact=True)).to_be_visible(timeout=30000)
    button(note, "校正文字").click()
    note.get_by_label("校正内容").fill("第二页原文")
    button(note, "保存校正").click()
    expect(note.get_by_text("第二页原文", exact=True)).to_be_visible()
    expect(note.get_by_text("Page B", exact=True)).to_be_visible()
    expect(note).to_contain_text("我的原话")
    assert docker("exec", "-T", "worker", "cat", "/tmp/received") == await_hash
    button(note, "本图授权").click()
    page.once("dialog", lambda d: d.accept())
    button(note, "撤回授权").click()
    expect(note.get_by_text("已撤回", exact=True)).to_be_visible()
    expect(note.get_by_text("Page B", exact=True)).to_have_count(0)
    expect(note.get_by_text("第二页原文", exact=True)).to_have_count(0)
    expect(note).to_contain_text("我的原话")
    expect(note.get_by_alt_text("查看第 2 张原图")).to_be_visible()
    assert not external
