"""Optional, operator-controlled site customizations. Never read from a project."""

import json
import re
from pathlib import Path

from manifest import regular


class Profiles:
    def __init__(self, data: Path):
        path = data / "profiles.json"
        self.adapters = data / "adapters"
        self.sites = {}
        self.suggestions = []
        if not path.exists():
            return
        try:
            raw = json.loads(path.read_text("utf-8-sig"))
            for site in raw.get("sites", []):
                entry = Path(site["entry"])
                if not entry.is_absolute() or entry in self.sites:
                    raise ValueError("本机适配需要唯一的绝对入口路径。")
                if "allow" in site:
                    site["allow"] = re.compile(site["allow"])
                for script in site.get("mobile", {}).values():
                    if not re.fullmatch(r"[A-Za-z0-9_-]+\.js", script):
                        raise ValueError("手机适配脚本名称无效。")
                for target in site.get("links", {}).values():
                    if not Path(target).is_absolute():
                        raise ValueError("关联项目需要绝对入口路径。")
                port = site.get("preferredPort")
                if port is not None and (type(port) is not int or not 1024 <= port <= 65535):
                    raise ValueError("首选端口无效。")
                self.sites[entry] = site
            self.suggestions = raw.get("suggestions", [])
            for proposal in self.suggestions:
                if not Path(proposal.get("path") or proposal["script"]).is_absolute():
                    raise ValueError("本机建议需要绝对路径。")
        except (TypeError, ValueError, AttributeError, KeyError, re.error) as exc:
            raise ValueError("请检查本机 profiles.json 的格式。") from exc

    def site(self, config):
        return self.sites.get(Path(config["path"]), {}) if "path" in config else {}

    def candidates(self, roots):
        for proposal in self.suggestions:
            path = Path(proposal.get("path") or proposal["script"])
            if any(path.is_relative_to(root) for root in roots) and path.exists():
                yield dict(proposal, shared=False)

    def adapt(self, resource: Path, script: str):
        # A project cannot supply or name an adapter via qitai.json.
        adapter = self.adapters / script
        if not regular(self.adapters, directory=True) or not regular(adapter):
            raise ValueError("找不到本机手机适配脚本。")
        extra = adapter.read_bytes()
        content = resource.read_bytes()
        if resource.suffix.lower() in (".js", ".mjs"):
            return content + b"\n" + extra, "text/javascript"
        if resource.suffix.lower() in (".htm", ".html"):
            return content.replace(b"</body>", b"<script>" + extra + b"</script></body>", 1), "text/html"
        raise ValueError("只支持对 HTML 和 JavaScript 添加手机适配。")
