import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import catalog
from catalog import discover


class CatalogTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name) / "Projects"
        self.base.mkdir()

    def page(self, name, content="<html><title>练习</title></html>"):
        path = self.base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_root_pages_and_outputs_are_found_once_without_registration(self):
        self.assertEqual(discover(self.base / "missing"), [])
        self.assertEqual(discover(self.base), [])
        self.page("index.html")
        self.page("overview.html")
        self.page("dist/index.html")
        self.page("demo/index.html")
        self.page("demo/child/index.html")
        rows = discover(self.base)
        self.assertEqual([Path(r["path"]).relative_to(self.base).as_posix() for r in rows],
                         [".", "overview.html", "dist", "demo"])
        self.assertTrue(all(row["kind"] == "static" and not row["shared"] for row in rows))
        self.assertTrue(all("recommended" not in row for row in rows))

    def test_declared_entry_replaces_guesses_even_if_invalid(self):
        self.page("bad/index.html")
        self.page("bad/dist/index.html")
        self.page("bad/qitai.json", "{")
        self.page("good/index.html")
        self.page("good/ignored.html")
        self.page("good/main.py", "raise RuntimeError()")
        manifest = self.page("good/qitai.json", json.dumps({
            "name": "展示项目", "runtime": {"type": "python", "entry": "main.py", "port": 8101}
        }))
        self.page("untouched/server.js", "")
        self.page("untouched/index.html")
        self.page("web/dist/index.html")
        self.page("web/dist/qitai.json", '{"runtime":{"type":"static","spa":true}}')
        rows = discover(self.base)
        self.assertEqual([r["kind"] for r in rows], ["service", "static"])
        self.assertEqual(rows[0]["manifest"], str(manifest))
        self.assertFalse(rows[0]["shared"])
        self.assertNotIn("trusted", rows[0])
        self.assertTrue(rows[1]["spa"])
        self.assertEqual(discover(self.base / "good"), rows[:1])
        self.assertEqual(discover(self.base / "bad"), [])

    def test_root_manifest_suppresses_other_suggestions(self):
        self.page("a/index.html")
        self.page("qitai.json", '{"runtime":{"type":"link","url":"https://example.org/"}}')
        rows = discover(self.base)
        self.assertEqual([row["url"] for row in rows], ["https://example.org/"])

    def test_directory_and_standalone_paths(self):
        self.page("Demo/index.html", '<title> A &amp; B </title><script src="app.js"></script>')
        self.page("Demo/dist/index.html", "<!doctype html>")
        self.page("Demo/output/练习.html", "<!doctype html>")
        self.page("Demo/build/sheet.htm")
        self.page("Demo/public/index.html")
        self.page("Demo/docs/index.html")
        self.page("Demo/output/deeper/report.html")
        rows = discover(self.base)
        self.assertEqual([Path(row["path"]).relative_to(self.base).as_posix() for row in rows],
                         ["Demo", "Demo/dist", "Demo/build/sheet.htm", "Demo/output/练习.html",
                          "Demo/public", "Demo/docs"])
        self.assertEqual([row["name"] for row in rows[:2]], ["A & B", "Demo"])

    def test_ignore_dev_private_backups_and_dependent_files(self):
        for project in ("private", "demo-backup", "项目副本", ".hidden", "node_modules",
                        "third-party", "src", "vendor", ".git", "secrets"):
            self.page(project + "/index.html")
        self.page(".git/qitai.json", '{"runtime":{"type":"static"}}')
        self.page("Demo/.git/index.html")
        self.page("Demo/backup.html")
        self.page("Demo/local.html", '<html><img src="asset.png">')
        self.page("Demo/api.html", "<html><script>fetch('/api/projects')</script>")
        self.page("Demo/login-form.html", "<html><input type=password>")
        self.page("Demo/index.html", '<html><script type="module" src="/src/main.jsx"></script>')
        self.page("Demo/output/large.html", "<html>" + "x" * (256 * 1024))
        self.page("Vite/package.json", "{}")
        self.page("Vite/index.html")
        self.page("Vite/public/index.html")
        self.page("Vite/dist/index.html", '<html><script src="/assets/app.js"></script>')
        self.page("Flask/app.py", "")
        self.page("Flask/index.html")
        self.assertEqual([r["path"] for r in discover(self.base)], [str(self.base / "Vite/dist")])

    def test_skip_links(self):
        target = self.page("private/index.html")
        try:
            (self.base / "Link").symlink_to(target.parent, target_is_directory=True)
            (self.base / "index.html").symlink_to(target)
            (self.base / "apps").mkdir()
            (self.base / "apps/Member").symlink_to(target.parent, target_is_directory=True)
            (self.base / "apps/Folder").mkdir()
            (self.base / "apps/Folder/out").symlink_to(target.parent, target_is_directory=True)
            self.page("demo/index.html")
            (self.base / "demo/qitai.json").symlink_to(self.base / "absent")
        except OSError as error:
            self.skipTest(f"Symlinks unavailable: {error}")
        self.assertEqual(discover(self.base), [])
        self.assertEqual(discover(self.base / "Link"), [])

    def test_results_bounded_and_repeatable(self):
        for i in range(5):
            for j in range(12):
                self.page(f"Demo{i}/page{j}.html")
        rows = discover(self.base)
        self.assertEqual(len(rows), 40)
        self.assertEqual(rows, discover(self.base))

    def test_build_outputs_with_non_ascii_paths_and_mixed_project_types(self):
        for out in ("out", "www", "wwwroot", "site"):
            self.page(f"应用 A/{out}/index.html", '<html><script src="/bundle.js"></script>')
        self.page("应用 A/package.json", "{}")
        self.page("应用 A/index.html")
        self.page("应用 A/public/index.html")
        self.page("site/package.json", "{}")
        self.page("site/dist/index.html")
        rows = discover(self.base)
        self.assertEqual([Path(r["path"]).relative_to(self.base).as_posix() for r in rows],
                         ["site/dist", "应用 A/out", "应用 A/www", "应用 A/wwwroot", "应用 A/site"])
        self.assertTrue(all(r["name"] == "应用 A" for r in rows[1:]))
        self.assertTrue(all(not r["shared"] for r in rows))

    def test_workspace_discovery_from_repo_and_parent(self):
        self.page("work/package.json", "{}")
        self.page("work/index.html")
        self.page("work/apps/Store/package.json", "{}")
        self.page("work/apps/Store/index.html")
        self.page("work/apps/Store/public/index.html")
        self.page("work/apps/Store/out/index.html")
        self.page("work/apps/docs/package.json", "{}")
        self.page("work/apps/docs/build/index.html")
        self.page("work/packages/Charts/dist/index.html", "<html>")
        self.page("work/sites/Docs 📖/index.html")
        self.page("work/projects/Showcase/run.py", "raise RuntimeError('no execution')")
        self.page("work/projects/Showcase/qitai.json", json.dumps({
            "runtime": {"type": "python", "entry": "run.py", "port": 8877},
            "shared": True, "trusted": True
        }))
        rows = discover(self.base)
        self.assertEqual(rows, discover(self.base / "work"))
        self.assertEqual([Path(r["path"]).relative_to(self.base).as_posix()
                          for r in rows if r["kind"] == "static"],
                         ["work/apps/docs/build", "work/apps/Store/out",
                          "work/packages/Charts/dist", "work/sites/Docs 📖"])
        self.assertEqual(len(rows), 5)
        service, = [r for r in rows if r["kind"] == "service"]
        self.assertEqual(service["runtime"], "python")
        self.assertNotIn("trusted", service)
        self.assertTrue(all(not r["shared"] for r in rows))

    def test_workspace_boundaries_and_manifest_precedence(self):
        for path in ("app/child", "work/web/child", "work/packages/Foo/sites/child",
                     "work/apps/private", "work/apps/node_modules", "work/apps/.hidden",
                     "work/apps/旧版", "work/apps/Foo/src", "work/apps/project-backup",
                     "work/apps/Foo/child", "work/apps/Foo/out/child", "work/src/apps/demo"):
            self.page(f"{path}/index.html")
        self.page("work/sites/qitai.json", "{")
        self.page("work/sites/invalid/dist/index.html")
        self.page("work/packages/Broken/qitai.json", "{}")
        self.page("work/packages/Broken/out/index.html")
        self.page("work/apps/Good/qitai.json", '{"runtime":{"type":"link","url":"https://example.org/"}}')
        self.page("work/apps/Good/out/index.html")
        rows = discover(self.base)
        self.assertEqual([r["url"] for r in rows], ["https://example.org/"])
        self.page("work/qitai.json", "{")
        self.assertEqual(discover(self.base), [])

    def test_index_precedes_numbered_pages_and_survives_partial_listing(self):
        for i in range(15):
            self.page(f"Book/out/{i}.html")
        index = self.page("Book/out/index.html", "<html><title>Contents</title>")
        rows = discover(self.base)
        self.assertEqual(rows[0]["name"], "Contents")
        self.assertEqual(len(rows), 10)
        self.assertEqual(sum(r["path"] == str(index.parent) for r in rows), 1)
        with patch.object(catalog, "_entries", return_value=[]):
            self.assertEqual(discover(index.parent), rows[:1])

    def test_unreadable_entries_do_not_hide_other_projects(self):
        denied = self.page("apps/Denied/index.html")
        hidden = self.page("apps/Restricted/qitai.json", "{}")
        self.page("apps/Restricted/out/index.html")
        self.page("apps/Missing/extra.html")
        good = self.page("apps/Open/build/index.html")
        original_open, original_stat, original_scan = Path.open, Path.lstat, catalog.os.scandir

        def denied_open(path, *args, **kwargs):
            if path == denied:
                raise PermissionError
            return original_open(path, *args, **kwargs)

        def denied_stat(path, *args, **kwargs):
            if path == hidden:
                raise PermissionError
            return original_stat(path, *args, **kwargs)

        def denied_listing(path):
            if path == self.base / "apps/Missing":
                raise PermissionError
            return original_scan(path)

        with (patch.object(Path, "open", denied_open), patch.object(Path, "lstat", denied_stat),
              patch.object(catalog.os, "scandir", denied_listing)):
            self.assertEqual([r["path"] for r in discover(self.base)], [str(good.parent)])

    def test_workspace_budget_is_shared_across_siblings(self):
        self.page("apps/A/index.html")
        self.page("apps/B/index.html")
        self.page("apps/C/index.html")
        peer = self.page("Z/index.html")
        with patch.object(catalog, "_MAX_PROJECTS", 3):
            rows = discover(self.base)
        self.assertEqual([r["path"] for r in rows], [str(peer.parent), str(self.base / "apps/A")])


if __name__ == "__main__":
    unittest.main()
