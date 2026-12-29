"""Advisory, read-only phone/offline checks for a proposed static site."""

from html.parser import HTMLParser
import os
from pathlib import Path
import re
from urllib.parse import unquote, urljoin, urlsplit

from aiohttp import web

from manifest import local_directory, regular
from static_apps import _locate, _unsafe

_HTML_BYTES = 256 * 1024
_JS_BYTES = 128 * 1024
_MAX_SCRIPTS = 8
_READ_ERRORS = (web.HTTPNotFound, OSError, RuntimeError, ValueError, AssertionError)
_HINTS = {
    "loopback": "页面引用了 localhost 等本机地址，手机会访问自己。建议改用同源相对地址，并接入提供页面和接口的服务端口。",
    "api": "页面可能请求 /api 接口。静态托管不运行后端，如需接口请接入提供该页面和接口的服务端口。",
    "socket": "页面使用 WebSocket，实时功能需要连接在线服务，离线时可能不可用。",
    "remote": "页面引用外部资源或接口，离线时可能不可用。可将依赖的 CDN 资源一并放入发布目录。",
    "viewport": "页面指定了较宽的固定视口，手机上文字可能偏小。建议检查 viewport 和窄屏布局。",
}

# Skip comments and arbitrary strings, including documentation examples. Only
# inspect literals in common network calls, API settings and module imports.
_TOKENS = re.compile(r"""//[^\r\n]*|/\*.*?(?:\*/|\Z)
    |(?P<socket>\bnew\s+(?:(?:window|globalThis)\.)?WebSocket\s*\(\s*)
    |(?P<module>\b(?:import(?:\s*\()?|from)\s*)
    |(?P<request>(?:
        \b(?:fetch|axios(?:\.(?:get|post|put|patch|delete|head))?|EventSource|sendBeacon)\s*\(
        |\.open\s*\(\s*["'](?:GET|POST|PUT|PATCH|DELETE|HEAD)["']\s*,
        |\b(?i:baseURL|api(?:_?(?:url|base|base_?url|endpoint))?|endpoint|ws_?url)\s*[:=]
    )\s*)
    |(?P<string>"(?:[^"\\]*\\.)*[^"\\]*(?:"|\\?\Z)
              |'(?:[^'\\]*\\.)*[^'\\]*(?:'|\\?\Z)
              |`(?:[^`\\]*\\.)*[^`\\]*(?:`|\\?\Z))""", re.X | re.S)
_API = re.compile(r"^/(?:api|graphql)(?:/|$)", re.I)
_WIDTH = re.compile(r"(?:^|[,;\s])width\s*=\s*([0-9]{1,5})(?=$|[,;\s])", re.I)
_MEDIA = {"script", "img", "audio", "video", "source", "track", "iframe"}


def _read(config, path, size):
    # Refuse links/junctions before resolving a path (even a network target).
    # _locate then applies the same scope, privacy and exclusions as serving.
    current = Path(config["root"])
    parts = path[1:].split("/") if path != "/" else [Path(config["path"]).name]
    if len(parts) > 24:
        return ""
    for i, part in enumerate(parts):
        current /= part
        if _unsafe(part) or not regular(current, directory=i < len(parts) - 1):
            return ""
    target = _locate(path, config)
    before = target.lstat()
    with target.open("rb") as stream:
        info = os.fstat(stream.fileno())
        if info.st_nlink != 1 or not os.path.samestat(before, info):
            return ""
        return stream.read(size).decode("utf-8-sig", "replace")


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hints = set()
        self.scripts = []
        self.base = "/"
        self.inline = False

    def _reference(self, value, base, *, script=False, request=False):
        value = value.strip()
        if not value or len(value) > 2048 or "\\" in value or value.startswith("///"):
            return
        try:
            url = urlsplit(urljoin(base, value))
            host = (url.hostname or "").lower().rstrip(".")
        except ValueError:
            return
        if url.scheme not in ("", "http", "https", "ws", "wss"):
            return
        if host:
            if host in ("localhost", "::1", "0.0.0.0", "::") or re.fullmatch(r"127(?:\.\d{1,3}){3}", host):
                self.hints.add("loopback")
            else:
                self.hints.add("remote")
            return
        if url.scheme or url.netloc:
            return
        path = unquote(url.path)
        if request and _API.match(path) and not Path(path).suffix:
            self.hints.add("api")
        if (script and path.startswith("/") and path.lower().endswith((".js", ".mjs"))
                and len(self.scripts) < _MAX_SCRIPTS and url.path not in self.scripts):
            self.scripts.append(url.path)

    def javascript(self, text, origin):
        # Only a literal immediately following a network or import expression counts.
        end, module = -1, False
        for token in _TOKENS.finditer(text):
            if token["socket"]:
                self.hints.add("socket")
            if token["request"] or token["module"] or token["socket"]:
                end, module = token.end(), bool(token["module"])
            elif token["string"] and token.start() == end:
                self._reference(token[0][1:-1], origin if module else self.base,
                                script=module, request=not module)

    def handle_starttag(self, tag, attrs):
        attrs = {key: value or "" for key, value in attrs}
        if tag == "base" and 0 < len(attrs.get("href", "")) <= 2048 and self.base == "/":
            try:
                self.base = urljoin("/", attrs["href"])
            except ValueError:
                pass
        if tag == "meta" and attrs.get("name", "").lower() == "viewport":
            width = _WIDTH.search(attrs.get("content", ""))
            if width and int(width[1]) >= 768:
                self.hints.add("viewport")
        if tag == "script":
            mime = attrs.get("type", "").split(";")[0].strip().lower()
            if mime not in ("", "module", "text/javascript", "application/javascript"):
                return
            self.inline = "src" not in attrs
        if tag in _MEDIA:
            self._reference(attrs.get("src", ""), self.base, script=tag == "script")
        if (tag == "link" and set(attrs.get("rel", "").lower().split())
                & {"stylesheet", "preload", "modulepreload", "icon"}):
            self._reference(attrs.get("href", ""), self.base)

    def handle_endtag(self, tag):
        if tag == "script":
            self.inline = False

    def handle_data(self, text):
        if self.inline:
            self.javascript(text, self.base)


def inspect_static(config) -> list[str]:
    """Sample an HTML entry and at most eight referenced scripts, never run or fetch them."""
    if Path(config["path"]).suffix.lower() not in (".htm", ".html"):
        return []
    page = _Page()
    try:
        local_directory(Path(config["root"]))
        page.feed(_read(config, "/", _HTML_BYTES))
        page.close()
    except _READ_ERRORS:
        return []
    if config["scope"] == "folder":
        # Modules can enqueue other modules. Count even missing or denied paths.
        for origin in page.scripts:
            try:
                page.javascript(_read(config, unquote(origin), _JS_BYTES), origin)
            except _READ_ERRORS:
                continue
    return [message for key, message in _HINTS.items() if key in page.hints]
