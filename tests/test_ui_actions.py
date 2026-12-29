"""Static checks for Qitai's web button and form dispatch conventions.

Run python -B tests/test_ui_actions.py --list to print a source inventory.
This checks wiring only. Browser and Android tests cover conditions, effects
and native intents. Arbitrary runtime-generated JS is outside this check.
"""
from collections import defaultdict
from pathlib import Path
import re
import sys
import unittest

WEB = Path(__file__).resolve().parents[1] / "web"
NAME = r"[a-zA-Z][\w-]*"
HELPERS = {
    "inbox": {"button": "ib", "tool": "ib", "toggle": "ib"},
    "inbox-admin": {"op": "manage"},
    "migration": {"button": "migrate"},
    "operations": {"button": "ops"},
    "exchange": {"control": "x", "tile": "x"},
}
QUOTED = rf"""['"]({NAME})['"]"""


def sources():
    return {p.stem: p.read_text("utf-8") for p in sorted(WEB.glob("*.js"))}


def arguments(text, start):
    """Split a call or an object literal at top-level commas, keeping templates intact."""
    stack = []
    index = start
    left = start + 1
    while index < len(text):
        char = text[index]
        if stack and stack[-1] in "'\"`":
            if char == "\\":
                index += 1
            elif char == stack[-1]:
                stack.pop()
            elif stack[-1] == "`" and text.startswith("${", index):
                stack.append("}")
                index += 1
        elif char in "'\"`":
            stack.append(char)
        elif char in "({[":
            stack.append({"(": ")", "{": "}", "[": "]"}[char])
        elif char in ")}]":
            if not stack:
                return
            stack.pop()
        elif char == "," and len(stack) == 1:
            yield text[left:index].strip()
            left = index + 1
        index += 1
        if not stack:
            yield text[left:index - 1].strip()
            return
    raise ValueError(f"Incomplete expression near {text[start:start+60]}")


def fields(obj):
    return {item.split(":", 1)[0].strip().strip("\"'") for item in arguments(obj, 0) if item}


def switch_cases(code, key):
    switch = re.search(rf"switch\s*\(\s*{re.escape(key)}\s*\)\s*\{{", code)
    if not switch:
        return set()
    body = ",".join(arguments(code, switch.end() - 1))
    return set(re.findall(r"\bcase\s+" + QUOTED + r"\s*:", body))


def inventory(files):
    """Return {(dispatcher, key): [locations]}, {dispatcher: handled keys}."""
    uses = defaultdict(list)
    destinations = defaultdict(set)
    app = files["app"]
    destinations["do"] = switch_cases(app, "key")
    destinations["form"] = switch_cases(app, "form.id")
    destinations["ib"] = switch_cases(files["inbox"], "op")
    # Only the cases preceding the forwarding call can reach guide.handle.
    forward = re.search(r"((?:case\s+['\"][\w-]+['\"]\s*:\s*)+)[^\n;]*QitaiGuide\.handle\(", app)
    if forward:
        forwarded = set(re.findall(QUOTED, forward[1]))
        destinations["do"] -= forwarded - switch_cases(files["guide"], "key")
    for module, attr, variable in (("migration", "migrate", "action"),
                                  ("operations", "ops", "action"), ("inbox-admin", "manage", "k")):
        destinations[attr].update(re.findall(rf"\b{variable}\s*===\s*" + QUOTED, files[module]))
    destinations["migrate"].update(re.findall(r"action\.startsWith\(" + QUOTED, files["migration"]))
    admin = files["inbox-admin"]
    for routes in re.findall(r"\{([^{}]+)\}\[k\]", admin):
        destinations["manage"].update(fields("{" + routes + "}"))
    destinations["form"].update(re.findall(r"target\.id\s*!==\s*" + QUOTED, admin))
    for name, code in files.items():
        def record(group, key, pos):
            uses[group, key].append(f"{name}.js:{1 + code.count(chr(10), 0, pos)}")

        helpers = dict(btn="do", ib="do", actionRow="do", **HELPERS.get(name, {}))
        for match in re.finditer(r"(?<![\w.])(" + "|".join(helpers) + r")\s*\(\s*([^,\n)]*)", code):
            for key in re.findall(QUOTED, match[2]):
                record(helpers[match[1]], key, match.start())
        for match in re.finditer(r'<button\b[^<]*?\sdata-(do|ib|manage|migrate|ops|x)="([^"]+)"', code):
            value = match[2]
            if re.fullmatch(NAME, value):
                record(match[1], value, match.start())
            elif "?" in value:
                for key in re.findall(QUOTED, value):
                    record(match[1], key, match.start())
        for match in re.finditer(r"\b(confirmAction|present|step)\(", code):
            index = {"confirmAction": 3, "present": 2, "step": 1}[match[1]]
            args = list(arguments(code, match.end() - 1))
            if len(args) > index:
                for key in re.findall(QUOTED, args[index]):
                    record("do", key, match.start())
        for match in re.finditer(r'<button\b[^<]*?\sid="([\w-]+)"', code):
            key = match[1]
            record("button-id", key, match.start())
            selector = rf"""\(\s*['"]#{re.escape(key)}['"]"""
            alias = re.search(r"(\w+)\s*=\s*\$" + selector, code)
            if (re.search(r"\bclick" + selector, code) or re.search(r"\$" + selector + r"\)\.onclick\s*=", code)
                    or alias and re.search(rf"\b{alias[1]}\.onclick\s*=", code)):
                destinations["button-id"].add(key)
        if name != "exchange":
            for match in re.finditer(r'<form\b[^>]*?\sid="([\w-]+)"', code):
                record("form", match[1], match.start())
                if name == "smart":
                    local = re.search(rf"""form\s*=\s*\$\(['"]#{re.escape(match[1])}['"]\)""", code)
                    if local:
                        body = re.split(r"\bform\s*=\s*\$\(", code[local.end():], maxsplit=1)[0]
                        if re.search(r"\bsubmit\(form,", body):
                            destinations["form"].add(match[1])
        for match in re.finditer(r'<button\b[^<]*?\s(data-(?:smart-[\w-]+|match|check|snapshot|preset|qa-report|pair-mode))=', code):
            record("selector", match[1], match.start())
            if re.search(r"\[" + re.escape(match[1]) + r"\]", code):
                destinations["selector"].add(match[1])
    # A small group of password controls is bound positionally.
    desktop = files["desktop"]
    group = re.search(r"tools\.innerHTML\s*=([^;]*);", desktop)
    if group:
        handlers = re.search(r"const \[([^\]]+)\]\s*=\s*tools\.querySelectorAll\('button'\)", desktop)
        aliases = handlers[1].split(",") if handlers else []
        for i, _ in enumerate(re.finditer(r"<button\b", group[1])):
            key = aliases[i].strip() if i < len(aliases) else f"unknown-{i}"
            uses["password-tool", key].append("desktop.js:servicePassword")
            if re.search(rf"\b{re.escape(key)}\.onclick\s*=", desktop):
                destinations["password-tool"].add(key)
    # Local click listener inside visitorPermissions. This button is not a submit.
    if re.search(r'#visitor-access form[\s\S]+?button\.onclick\s*=', app):
        destinations["do"].add("visitor-grant")
    for match in re.finditer(r"const labels\s*=\s*(\{[^{}]+\})", app):
        for key in fields(match[1]):
            uses["do", key].append("app.js:labels")
    for key in re.findall(r"labels\.(\w+)\s*=", app) + re.findall(r"pages\.push\(" + QUOTED, app):
        uses["do", key].append("app.js:tabs")
    for options in re.findall(r"\[([^\]]+)\]\.map\(\(mode,\w+\)=>ib\(mode,", app):
        for key in re.findall(QUOTED, options):
            uses["do", key].append("app.js:layout")

    # Each share modal receives its own handler object and optional submit callback.
    share = files["exchange"]
    for match in re.finditer(r"(?<!function )\b(modal|bind)\(", share):
        args = list(arguments(share, match.end() - 1))
        index = 2 if match[1] == "modal" else 1
        keys_here = fields(args[index]) if len(args) > index and args[index].startswith("{") else set()
        destinations["x"].update(keys_here)
        if index == 2:
            location = f"exchange.js:{share.count(chr(10), 0, match.start()) + 1}"
            keys = re.findall(r"\b(?:control|tile)\(" + QUOTED, args[1])
            for key in keys:
                uses["modal", (location, key)].append(location)
                if key in keys_here:
                    destinations["modal"].add((location, key))
            if "<form" in args[1]:
                uses["submit", location].append(location)
                if len(args) >= 4 and "=>" in args[3]:
                    destinations["submit"].add(location)
    if "form.onsubmit" not in share:
        destinations["submit"].clear()
    for name, attr in (("app", "do"), ("inbox", "ib"), ("inbox-admin", "manage"),
                       ("operations", "ops"), ("migration", "migrate"), ("exchange", "x")):
        if not re.search(rf"\[data-{attr}\]", files[name]):
            destinations[attr].clear()
    return uses, destinations


def missing(files):
    uses, destinations = inventory(files)
    return {item: locations for item, locations in uses.items() if item[1] not in destinations[item[0]]}


class UIActions(unittest.TestCase):
    def test_actions_have_handlers(self):
        self.assertEqual({}, missing(sources()))

    def test_typo_and_missing_callback_are_detected(self):
        # Broken inputs must not produce an apparently empty (passing) audit.
        files = sources()
        files["app"] += """btn('no-action', '', 'test'); '<form id="no-form">';"""
        files["exchange"] += """modal('test', `<form>${control('copy','test')}</form>`, {});"""
        files["guide"] += """btn('guide-missing', '', 'test');"""
        issues = missing(files)
        for item in [("do", "no-action"), ("form", "no-form"), ("do", "guide-missing")]:
            self.assertIn(item, issues)
        self.assertTrue(any(kind == "modal" and key[1] == "copy" for kind, key in issues))
        self.assertTrue(any(kind == "submit" for kind, _ in issues))


if __name__ == "__main__":
    if "--list" in sys.argv:
        actions, handles = inventory(sources())
        print("dispatcher", "key", "handler", "usage", sep="\t")
        for (kind, action), locations in sorted(actions.items()):
            status = "OK" if action in handles[kind] else "MISSING"
            print(kind, action, status, ", ".join(locations), sep="\t")
        sys.exit(int(bool(missing(sources()))))
    else:
        unittest.main()
