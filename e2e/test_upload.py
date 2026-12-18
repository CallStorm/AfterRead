"""Real browser upload through Caddy. No storage keys or direct storage URLs."""
from playwright.sync_api import expect

from .test_session import accounts, submit_login


def test_private_image_roundtrip(accounts, page):
    page.goto(accounts)
    submit_login(page, "lily")
    expect(page.get_by_role("heading", name="我的书房")).to_be_visible()
    asset = page.evaluate("""async () => {
      const csrf = (await (await fetch('/api/v1/session')).json()).csrf_token
      const canvas = document.createElement('canvas')
      canvas.width = 48; canvas.height = 48
      canvas.getContext('2d').fillRect(3, 5, 40, 38)
      const file = await new Promise(resolve => canvas.toBlob(resolve))
      const hash = async data => Array.from(new Uint8Array(await crypto.subtle.digest(
        'SHA-256', await data.arrayBuffer())), b => b.toString(16).padStart(2, '0')).join('')
      const sha256 = await hash(file)
      const write = async (path, method, body, type) => {
        const r = await fetch('/api/v1/assets'+path,{method,body,headers:{
          'X-CSRF-Token':csrf,'Idempotency-Key':crypto.randomUUID(),'Content-Type':type
        }})
        if(!r.ok) throw Error(method+' image: '+r.status)
        return r.json()
      }
      const input={kind:'page',media_type:file.type,byte_size:file.size,sha256}
      const reserved=await write('','POST',JSON.stringify(input),'application/json')
      const path='/'+reserved.asset_id+'/content'
      const ready=await write(path,'PUT',file,file.type)
      const original=await fetch('/api/v1/assets'+path+'?variant=original')
      return {path, state:ready.state, source:ready.source_id,
        same:original.ok && await hash(await original.blob())===sha256,
        cache:original.headers.get('cache-control')}
    }""")
    assert asset["state"] == "ready" and asset["source"] and asset["same"]
    assert "no-store" in asset["cache"]
    other = page.context.browser.new_context()
    try:
        tab = other.new_page()
        tab.goto(accounts)
        submit_login(tab, "peach")
        expect(tab.get_by_role("heading", name="我的书房")).to_be_visible()
        assert other.request.get(accounts + "/api/v1/assets" + asset["path"]).status == 404
    finally:
        other.close()
