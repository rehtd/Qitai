"""Disposable loopback-only application for the guest browser and HTTP tests."""
import asyncio
import os

from aiohttp import web, WSMsgType


async def serve(request):
    if request.path == "/demo/":
        return web.Response(content_type="text/html", text="""<!doctype html>
        <meta charset="utf-8"><h1>服务首页</h1><p id="api"></p><p id="ws"></p>
        <script>
          fetch('/api/echo', {method:'POST', body:'接口就绪'}).then(r=>r.json()).then(d=>{
            document.querySelector('#api').textContent=d.body;
          });
          const socket=new WebSocket((location.protocol==='https:'?'wss:':'ws:')+'//'+location.host+'/socket','demo.v1');
          socket.onopen=()=>socket.send('消息就绪');
          socket.onmessage=e=>document.querySelector('#ws').textContent=e.data;
        </script>""")
    if request.path == "/api/echo":
        out = web.json_response(dict(headers=dict(request.headers), cookies=dict(request.cookies),
                                     url=request.raw_path, body=await request.text()),
                                headers={"Access-Control-Allow-Origin": "*", "Refresh": "0;url=/other"})
        out.set_cookie("demo", "cookie", httponly=True)
        return out
    if request.path == "/move":
        raise web.HTTPFound("http://" + request.host + "/demo/?go=ok#item")
    if request.path == "/outside":
        raise web.HTTPFound("http://127.0.0.1:1/forbidden")
    if request.path == "/slow":
        stream = web.StreamResponse()
        await stream.prepare(request)
        await stream.write(b"hello")
        await asyncio.sleep(30)
        return stream
    if request.path == "/socket":
        ws = web.WebSocketResponse(protocols=("demo.v1",))
        await ws.prepare(request)
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                await ws.send_str(msg.data)
            elif msg.type == WSMsgType.BINARY:
                await ws.send_bytes(msg.data)
        return ws
    return web.Response(text="demo")


if __name__ == "__main__":
    app = web.Application()
    app.router.add_route("*", "/{path:.*}", serve)
    web.run_app(app, host="127.0.0.1", port=int(os.environ["PORT"]), access_log=None)
