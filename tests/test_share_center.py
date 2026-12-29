"""Exercise local authority, foreground jobs, recovery and independent user data via real APIs."""
import asyncio
import json
import os
import unittest
from unittest.mock import patch

import test_hub
from sharing.client import Transport
from sharing.receiver import Receiver
from sharing.station import Station


class CenterTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_hub.HubTests.asyncSetUp
    new_hub = test_hub.HubTests.new_hub
    close_hub = test_hub.HubTests.close_hub
    api = test_hub.HubTests.api
    pair = test_hub.HubTests.pair
    add_static = test_hub.HubTests.add_static

    async def call(self, route, **kwargs):
        return await self.api("sharing/"+route, kwargs)

    async def job(self, action, **kwargs):
        key = (await self.call(action, background=True, **kwargs))["job"]
        for _ in range(180):
            status = await self.call("job", id=key)
            if status["finished"]:
                self.assertNotIn("error", status)
                return status["result"]
            await asyncio.sleep(.05)
        self.fail("Background operation did not finish")

    async def publish(self, desc="文档", work=None, **options):
        data = await self.job("review", title=desc, author="测试", paths=[str(self.folder)], work=work)
        return await self.job("publish", draft=data["draft"], confirm=True, ip="127.0.0.1",
                            indices=list(range(len(data["manifest"]["files"]))),
                            policy=dict(download=True, follow=True, **options))

    async def receive(self, sent):
        preview = await self.job("receive/inspect", url=sent["url"])
        key = preview["item"]["id"]
        await self.call("receive/remember", id=key, subscribe=True)
        diff = await self.job("receive/diff", id=key)
        return key, await self.job("receive/save", id=key, hash=diff["hash"], confirm=True)

    async def test_no_sharing_authority_for_paired_devices(self):
        paired = await self.pair()
        self.assertNotIn("sharing",await self.api("state", phone=paired))
        for op in ("status","review","publish","manage","bind","link","receive/open","upload-start","scan","accept","advertise","hide"):
            await self.api("sharing/"+op, phone=paired, status=403)
        async with self.browser.get(self.mobile+"/exchange.js") as res:
            self.assertEqual(res.status,404)
        async with self.browser.post(self.mobile+"/api/sharing/upload", data=b"x",
                headers={"X-Device":paired, "X-Qitai":"1", "Content-Type":"application/octet-stream"}) as res:
            self.assertEqual(res.status,403)
        async with self.browser.post(self.pc+"/api/sharing/status",json={},headers={"X-Qitai":"1",
                "Origin":"https://unrelated.example"}) as res:
            self.assertEqual(res.status,403)
        self.assertFalse((self.data/"sharing").exists())

    async def preview_import(self, *, download=True, project=False):
        if project:
            item = (await self.add_static())["id"]
            rev = await self.call("review", title="主页的副本", author="作者", project=item)
            sent = await self.call("publish", draft=rev["draft"], confirm=True, ip="127.0.0.1",
                                   indices=[0, 1], policy=dict(download=download, follow=True))
        else:
            sent = await self.publish()
        p = await self.call("receive/inspect", url=sent["url"])
        return sent, dict(id=p["item"]["id"], review=p["review"], confirm=True, subscribe=True, remark="本机备注")

    async def test_import_is_explicit_and_appears_only_in_local_home(self):
        paired = await self.pair()
        sent, args = await self.preview_import(project=True)
        before = (self.data/"library.json").read_bytes()
        self.assertEqual((await self.api("state"))["imports"], [])
        for change in (dict(confirm=False), dict(review=""), dict(review="a"*32)):
            await self.api("sharing/receive/import", dict(args, **change), status=400)
        self.assertEqual((await self.call("status"))["received"], [])
        saved = await self.job("receive/import", **args)
        self.assertEqual(saved["downloaded"], 2)
        self.assertTrue(saved["item"]["subscribed"])
        self.assertEqual(saved["item"]["remark"], "本机备注")
        local = (await self.api("state"))["imports"]
        self.assertEqual(len(local), 1)
        self.assertEqual(local[0]["title"], "主页的副本")
        self.assertEqual(local[0]["copy"], saved["item"]["current"])
        self.assertNotIn(sent["url"], json.dumps(local))
        self.assertNotIn("imports", await self.api("state", phone=paired))
        await self.api("sharing/receive/import", args, phone=paired, status=403)
        again = await self.call("receive/inspect", url=sent["url"])
        await self.api("sharing/receive/import", dict(args, review=again["review"]), status=400)
        self.assertEqual((await self.api("state"))["imports"], local)
        await self.call("receive/forget", id=args["id"], confirm=True)
        self.assertEqual(Receiver(self.data/"sharing", self.hub.inbox).library(), local)
        await self.call("receive/remove-copy", id=args["id"], copy=local[0]["copy"], confirm=True)
        self.assertEqual((await self.api("state"))["imports"], [])
        self.assertEqual((self.data/"library.json").read_bytes(), before)

    async def test_equal_time_imports_keep_order_and_saved_author_on_restart(self):
        project = (await self.add_static())["id"]
        for name in ("A", "B"):
            rev = await self.call("review", title=name, author="原署名", project=project)
            sent = await self.call("publish", draft=rev["draft"], confirm=True, ip="127.0.0.1",
                                   indices=[0, 1], policy=dict(download=True, follow=True))
            item = await self.call("receive/inspect", url=sent["url"])
            await self.call("receive/import", id=item["item"]["id"], review=item["review"], confirm=True)
        reader = self.hub.sharing.reader
        self.assertEqual(len(reader.records), 2)
        # Reverse insertion order so a canonicalized JSON reload would normally reshuffle ties.
        for key in sorted(reader.records, reverse=True):
            rec = reader.records.pop(key)
            rec["checked"] = rec["copies"][0]["created"] = 123
            rec["latest"]["author"] = "新版本署名"
            reader.records[key] = rec
        reader._persist()
        restarted = Receiver(reader.root, self.hub.inbox)
        self.assertEqual(reader.library(), restarted.library())
        self.assertEqual(reader.listing(), restarted.listing())
        self.assertEqual([row["author"] for row in restarted.library()], ["原署名", "原署名"])

    async def test_import_abort_is_atomic_and_files_are_not_projects(self):
        _, args = await self.preview_import()
        reader = self.hub.sharing.reader
        def stop(label, done, total):
            if done:
                raise ValueError("cancel")
        with self.assertRaisesRegex(ValueError, "cancel"):
            await reader.import_copy(args, stop)
        self.assertFalse(reader.records)
        self.assertFalse(list((reader.root/"copies").rglob("incoming-*")))
        with patch("sharing.receiver.atomic", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                await reader.import_copy(args, lambda *a: None)
        self.assertFalse(reader.records)
        saved = await self.call("receive/import", **args)
        self.assertTrue(saved["item"]["current"])
        self.assertFalse((await self.api("state"))["imports"])
        self.assertEqual(len((await self.call("status"))["received"]), 1)

    async def test_no_download_permission_still_allows_bookmark(self):
        _, args = await self.preview_import(project=True, download=False)
        await self.api("sharing/receive/import", args, status=400)
        self.assertFalse((await self.call("status"))["received"])
        link = await self.call("receive/remember", **args)
        self.assertFalse(link["copies"])
        self.assertFalse((await self.api("state"))["imports"])

    async def test_import_consent_expires_across_inspections_and_releases(self):
        sent, args = await self.preview_import()
        later = await self.call("receive/inspect", url=sent["url"])
        await self.api("sharing/receive/import", args, status=400)
        (self.folder/"index.html").write_bytes(b"v2")
        await self.publish(work=sent["work"])
        await self.api("sharing/receive/import", dict(args, review=later["review"]), status=400)
        self.assertFalse((await self.call("status"))["received"])

    async def test_scanner_and_exact_selected_bytes(self):
        (self.folder/".env").write_bytes(b"hidden")
        (self.folder/"test.pem").write_bytes(b"hidden")
        (self.folder/"other.txt").write_bytes(b'api_key="example-value-do-not-send"')
        (self.folder/"personal.sqlite3").write_bytes(b"hidden")
        links=self.folder/"links"
        links.mkdir()
        ignored=self.base/"real.txt"
        ignored.write_bytes(b"ignored")
        os.link(ignored,links/"hard.txt")
        data=await self.call("review",title="快照",author="从未配对",paths=[str(self.folder)])
        self.assertEqual([f["path"] for f in data["manifest"]["files"]],["index.html","main.css"])
        self.assertGreaterEqual(sum(data["excluded"].values()),5)
        (self.folder/"index.html").write_bytes(b"changed")
        payload=dict(draft=data["draft"],indices=[0],ip="127.0.0.1",policy=dict(download=True))
        await self.api("sharing/publish",payload,status=400)
        await self.api("sharing/publish",dict(payload,indices=[-1],confirm=True),status=400)
        link=await self.call("publish",**payload,confirm=True)
        key,res=await self.receive(link)
        copy=self.hub.sharing.reader._dir(key,res["item"]["current"])
        self.assertEqual([f.name for f in copy.iterdir()],["index.html"])
        self.assertEqual((copy/"index.html").read_text("utf-8"),self.page)
        self.assertEqual((self.folder/"index.html").read_bytes(),b"changed")

    async def test_paths_and_duplicates(self):
        protected=self.base/".state"
        protected.mkdir()
        (protected/"public.txt").write_bytes(b"no")
        elsewhere=self.base/"index.html"
        elsewhere.write_bytes(b"other")
        for paths in ([str(protected/"public.txt")],["../bad"],[""],[],[str(self.folder/"index.html"),str(elsewhere)]):
            await self.api("sharing/review",dict(title="T",author="A",paths=paths),status=400)
        batch=await self.call("upload-start")
        for path in ("/file","../file","foo/.env","dir/config.json"):
            async with self.browser.post(self.pc+"/api/sharing/upload",data=b"bad",
                    params=dict(id=batch["id"],path=path),headers={"X-Qitai":"1","Content-Type":"application/octet-stream"}) as res:
                self.assertEqual(res.status,400)
        await self.call("upload-clear",id=batch["id"])

    async def test_restart_expiry_and_private_material(self):
        sent=await self.publish()
        key,saved=await self.receive(sent)
        public=await self.call("status")
        status=json.dumps(public)
        self.assertNotIn(sent["url"].split("#")[1],status)
        self.assertNotIn("credential",status)
        self.assertNotIn("token",status)
        self.assertNotIn("publisher.pem",status)
        self.assertNotEqual(self.hub.mobile.releases.public_key(),self.hub.sharing.reader.records[key]["key"])
        await self.hub.close()
        self.hub=self.new_hub()
        await self.hub.start()
        self.assertEqual((await self.call("link",work=sent["work"]))["url"],sent["url"])
        diff=await self.call("receive/diff",id=key)
        self.assertFalse(diff["dirty"])
        self.assertEqual(diff["bytes"],0)
        self.assertEqual(diff["item"]["current"],saved["item"]["current"])
        await self.call("manage",work=sent["work"],action="revoke",confirm=True)
        await self.api("sharing/receive/check",dict(id=key),status=400)
        self.assertTrue((await self.call("status"))["received"][0]["stopped"])
        self.assertFalse((await self.call("status"))["received"][0]["subscribed"])
        self.assertIsNotNone(self.hub.sharing.reader._manifest(self.hub.sharing.reader.records[key]))

    async def test_cancelled_update_leaves_current_and_changes(self):
        sent=await self.publish()
        key,saved=await self.receive(sent)
        first=saved["item"]["current"]
        reader=self.hub.sharing.reader
        src=reader._dir(key,first)
        (self.folder/"index.html").write_bytes(b"new version")
        (self.folder/"new.txt").write_bytes(b"same")
        (self.folder/"copy.txt").write_bytes(b"same")
        await self.publish(work=sent["work"])
        diff=await self.call("receive/diff",id=key)
        self.assertEqual(diff["bytes"],len(b"new versionsame"))
        def cancel(*a):
            raise ValueError("test interruption")
        with self.assertRaises(ValueError):
            await reader.save(key,dict(hash=diff["hash"],confirm=True),cancel)
        self.assertEqual(reader.records[key]["current"],first)
        self.assertFalse(list(src.parent.glob("incoming-*")))
        (src/"index.html").write_bytes(b"local edit")
        changed=await self.call("receive/diff",id=key)
        self.assertTrue(changed["dirty"])
        self.assertIn("index.html",str(changed["local"]))
        await self.api("sharing/receive/save",dict(id=key,hash=changed["hash"],confirm=True),status=400)
        saved=await self.call("receive/save",id=key,hash=changed["hash"],confirm=True,separate=True)
        self.assertEqual(saved["downloaded"],2)
        self.assertEqual(len(saved["item"]["copies"]),2)
        self.assertEqual((src/"index.html").read_bytes(),b"local edit")
        await self.api("sharing/receive/remove-copy",dict(id=key,copy=first,confirm=True),status=400)
        self.assertEqual((src/"index.html").read_bytes(),b"local edit")

    async def test_offline_bookmark_is_independent(self):
        project=(await self.add_static())["id"]
        data=await self.call("review",title="Web",author="作者",project=project)
        sent=await self.call("publish",draft=data["draft"],confirm=True,ip="127.0.0.1",indices=[0,1],
                              policy=dict(download=True,follow=True))
        key,saved=await self.receive(sent)
        first=saved["item"]["current"]
        await self.call("receive/forget",id=key,confirm=True)
        r=Receiver(self.data/"sharing",self.hub.inbox)
        self.assertNotIn("credential",r.records[key])
        self.assertNotIn("link",r.records[key])
        self.assertEqual(r.records[key]["current"],first)
        url = (await self.call("receive/open",id=key))["url"]
        self.assertRegex(url,r"^http://q[0-9a-f]{32}\.localhost:[0-9]+/__launch#")
        await self.call("receive/remove-copy",id=key,copy=first,confirm=True)
        await self.call("receive/forget",id=key,confirm=True)
        self.assertFalse((await self.call("status"))["received"])
        self.assertTrue((self.folder/"index.html").is_file())

    async def test_external_station_abort_recovery_and_unbind(self):
        site=await Station(self.base/"independent",port=0).start()
        self.addAsyncCleanup(site.close)
        sid=(await self.call("bind",url=site.url,code=site.store.invite("干净的站点"),confirm=True))["id"]
        d=await self.call("review",title="unpublished",author="Test",paths=[str(self.folder)])
        with patch.object(Transport,"put",side_effect=ValueError("disconnect")):
            await self.api("sharing/publish",dict(draft=d["draft"],confirm=True,site=sid,
                           indices=[0,1],policy=dict(download=True)),status=400)
        self.assertIn(d["draft"],self.hub.sharing.author.drafts)
        self.assertFalse((await self.call("status"))["items"])
        await self.call("discard",draft=d["draft"])
        await self.call("unbind",site=sid,confirm=True)
        self.assertFalse((await self.call("status"))["sites"])
        with site.store.db() as db:
            self.assertIsNone(db.execute("SELECT work FROM pending").fetchone())

    async def test_recovery_when_commit_reply_dropped(self):
        original=Transport.publisher
        async def lost(client,action,data):
            reply=await original(client,action,data)
            if action=="commit":
                raise ValueError("reply dropped")
            return reply
        d=await self.call("review",title="recover",author="Test",paths=[str(self.folder)])
        with patch.object(Transport,"publisher",lost):
            await self.api("sharing/publish",dict(draft=d["draft"],confirm=True,ip="127.0.0.1",
                           indices=[0,1],policy=dict(download=True,follow=True)),status=400)
        await self.call("refresh")
        row=(await self.call("status"))["items"][0]
        self.assertEqual((row["revision"],row["title"],row["visitors"]),(1,"recover",0))
        link=await self.call("link",work=row["work"])
        await self.receive(link)

    async def test_unusual_state_root_and_private_station_tree(self):
        # A bundled/portable edition need not use a directory named ".state".
        secrets = self.data/"export"
        secrets.mkdir()
        (secrets/"report.txt").write_text("private", "utf-8")
        await self.api("sharing/review", dict(title="T", author="A", paths=[str(secrets)]), status=400)
        internal = self.folder/"custom-store"
        internal.mkdir()
        (internal/"station.sqlite3").touch()
        (internal/"other.bin").write_bytes(b"private")
        (self.folder/"publisher.json").write_bytes(b"{}")
        (self.folder/"received.json").write_bytes(b"{}")
        m = await self.call("review", title="T", author="A", paths=[str(self.folder)])
        self.assertEqual([r["path"] for r in m["manifest"]["files"]], ["index.html", "main.css"])

    async def test_zero_length_duplicates_and_renewal(self):
        for name in ("empty.txt", "零字节.txt"):
            (self.folder/name).touch()
        sent = await self.publish(ttl=120)
        key, result = await self.receive(sent)
        self.assertEqual(result["downloaded"], 3)
        folder = self.hub.sharing.reader._dir(key, result["item"]["current"])
        self.assertEqual((folder/"零字节.txt").read_bytes(), b"")
        self.assertGreater(result["item"]["policy"]["expires"], 0)
        await self.call("manage", work=sent["work"], action="renew", ttl=0)
        info = await self.call("receive/check", id=key)
        self.assertEqual(info["items"][0]["policy"]["expires"], 0)
        self.assertEqual(info["items"][0]["latest"]["revision"], 1)

    async def test_refresh_updates_station_capability_without_unbinding(self):
        station = await Station(self.base/"site", port=0).start()
        self.addAsyncCleanup(station.close)
        sid = (await self.call("bind", url=station.url, code=station.store.invite("Demo"), confirm=True))["id"]
        with patch.object(Station, "runnable", new=False):
            files_only = await self.call("refresh")
        self.assertEqual(files_only["sites"][0]["id"], sid)
        self.assertFalse(files_only["sites"][0]["web"])
        fresh = await self.call("refresh")
        self.assertTrue(fresh["sites"][0]["web"])

    async def test_deleted_direct_objects_reclaimed_after_desktop_restart(self):
        sent = await self.publish()
        site = next(iter(self.hub.sharing.author.direct.values()))
        store = site.store
        files = [f for f in (store.root/"objects").rglob("*") if f.is_file()]
        self.assertTrue(files)
        await self.call("manage", work=sent["work"], action="delete", confirm=True)
        self.assertTrue(all(f.exists() for f in files))
        await self.hub.close()
        with store.db(True) as db:
            db.execute("UPDATE objects SET stored=0")
        self.hub = self.new_hub()
        await self.hub.start()
        self.assertFalse(self.hub.sharing.author.direct)
        self.assertFalse(any(f.exists() for f in files))
        self.assertEqual((self.folder/"index.html").read_text("utf-8"), self.page)

    async def test_damaged_optional_index_does_not_stop_manager(self):
        item = await self.add_static()
        await self.hub.close()
        bad = self.data/"sharing"
        bad.mkdir(exist_ok=True)
        invalid = {"publisher.json": b'{"targets":{"bad":false},"works":{}}',
                   "received.json": b'{"9":null}'}
        for name, raw in invalid.items():
            (bad/name).write_bytes(raw)
        self.hub = self.new_hub()
        await self.hub.start()
        self.assertIn(item["id"], {i["id"] for i in (await self.api("state"))["items"]})
        status = await self.call("status")
        self.assertFalse(status["received"] or status["items"] or status["sites"])
        self.assertIn("无法读取", status["warning"])
        self.assertFalse(self.hub.sharing.author.direct)
        for name, raw in invalid.items():
            self.assertEqual((bad/name).read_bytes(), raw)

    async def test_index_write_failure_keeps_selected_copy_after_restart(self):
        sent = await self.publish()
        key, saved = await self.receive(sent)
        reader = self.hub.sharing.reader
        copy = saved["item"]["current"]
        (self.folder/"index.html").write_bytes(b"now changed")
        await self.publish(work=sent["work"])
        diff = await self.call("receive/diff", id=key)
        from sharing.protocol import atomic

        def disk_full(path, data):
            if path == reader.index and len(json.loads(data)[key]["copies"]) == 2:
                raise OSError("disk full")
            atomic(path, data)

        with patch("sharing.receiver.atomic", side_effect=disk_full):
            with self.assertRaises(OSError):
                await reader.save(key, dict(hash=diff["hash"], confirm=True), lambda *a: None)
        self.assertEqual(reader.records[key]["current"], copy)
        self.assertEqual(Receiver(reader.root, self.hub.inbox).records[key]["current"], copy)
        self.assertEqual((reader._dir(key,copy)/"index.html").read_bytes(), self.page.encode())
        self.assertEqual(list(reader._dir(key,copy).parent.iterdir()), [reader._dir(key,copy)])
