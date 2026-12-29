"""Run a tiny, read-only web app on this computer with Python 3."""

import argparse
import json
import socket
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


PAGE = """<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>电脑时钟 · 栖台端口示例</title>
<style>
  body { margin: 0; padding: 5vw; min-height: 100svh; box-sizing: border-box;
         display: grid; place-items: center; background: #ecf5f4;
         color: #173138; font: 1rem/1.65 system-ui, sans-serif; }
  main { padding: clamp(1.25rem, 6vw, 3rem); border-radius: 1.5rem; background: white;
         width: min(100%, 28rem); box-sizing: border-box; }
  small { color: #08695e; }
  h1 { margin: 1rem 0 0; font-size: 1.25rem; }
  output { display: block; font-size: clamp(2.25rem, 12vw, 4rem);
           font-weight: 600; font-variant-numeric: tabular-nums; }
  p { color: #476067; margin: .5rem 0 1.25rem; }
  button { border: none; border-radius: .8rem; width: 100%; padding: .85rem;
           color: white; background: #08695e; cursor: pointer; font: inherit; }
  button:disabled { opacity: .7; cursor: wait; }
</style>
<main>
  <small>栖台 · 本机服务示例</small>
  <h1>电脑时间（UTC）</h1>
  <output id="time">--:--:--</output>
  <p id="status" role="status">正在向电脑请求当前时间…</p>
  <button type="button">重新获取时间</button>
</main>
<script>
  const button = document.querySelector('button');
  const statusText = document.querySelector('#status');
  const clock = document.querySelector('#time');
  async function refresh() {
    button.disabled = true;
    try {
      const response = await fetch('/api/time', {cache: 'no-store'});
      if (!response.ok) throw new Error();
      const data = await response.json();
      clock.value = data.utc;
      statusText.textContent = '已收到电脑的回复。稍等一秒，再点按钮试试。';
    } catch {
      clock.value = '--:--:--';
      statusText.textContent = '请求失败，请确认示例仍在运行，网络和访问授权有效。';
    } finally {
      button.disabled = false;
    }
  }
  button.addEventListener('click', refresh);
  refresh();
</script>
</html>""".encode("utf-8")


class ClockServer(ThreadingHTTPServer):
    def server_bind(self):
        # On Windows the HTTP server default can let two demos share a port.
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class ClockHandler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        # Do not record request URLs or headers.
        pass

    def do_GET(self):
        self.respond(send_body=True)

    def do_HEAD(self):
        self.respond(send_body=False)

    def respond(self, send_body):
        # Only these two routes exist. Never map a URL to the filesystem.
        path = self.path.partition("?")[0]
        if path == "/":
            content_type = "text/html"
            body = PAGE
        elif path == "/api/time":
            content_type = "application/json"
            now = datetime.now(timezone.utc).strftime("%H:%M:%S")
            body = json.dumps({"utc": now}).encode("utf-8")
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if send_body:
            self.wfile.write(body)


def main():
    parser = argparse.ArgumentParser(description="Start a loopback-only clock demo.")
    parser.add_argument("--port", type=int, default=8765, help="TCP port (default: 8765)")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("choose a port from 1024 to 65535")
    try:
        server = ClockServer(("127.0.0.1", args.port), ClockHandler)
    except OSError as exc:
        parser.error(f"port {args.port} unavailable ({exc}). Try another --port.")
    with server:
        print(f"http://127.0.0.1:{args.port}/", flush=True)
        print("Press Ctrl+C to stop.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
