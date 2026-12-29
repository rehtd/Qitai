"""Storage, boundaries, expiry and HTTP tests. All listeners are disposable and loopback-only."""
import asyncio
import concurrent.futures
from pathlib import Path
import secrets
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace

import aiohttp
from aiohttp import web

from sharing.delivery import Content, range_of
from sharing.origins import origin, parse_link
from sharing.protocol import (APP, MAX_FILE, MAX_FILES, encoded, digest, public_key, publisher_key,
                              seal, token, token_hash, validate, valid_path, verify)
from sharing.station import Station
from sharing.store import StationStore


def file(path, data):
    return dict(path=path, sha256=digest(data), size=len(data))


def manifest(rows, work=None, revision=1, web=False):
    return dict(app=APP, title="示例 <project>", author="测试", description="", note="", license="MIT",
                kind="web" if web else "files", work=work or secrets.token_hex(12), revision=revision,
                created=int(time.time()), entry="index.html" if web else "", spa=False, files=rows)


class Contracts(unittest.TestCase):
    def test_paths(self):
        for bad in ("", None, "c:/user", "a.xlsx:zone", "a//b", "a/../b", "子目录/∕/..",
                    "\\\\share", "etc/.env", "etc/passwd", "a/.git/HEAD", "auth.json", "pfx/key.pem",
                    "db/shipping.sqlite", "api-token.js", "system/secret.txt", "system/id_rsa",
                    "nul.log", "lpt3.txt", "com1", "COM¹.x", "test./main", "a/．env", "local.properties",
                    "qitai.json", "__grant", "node_modules/abc.js", "a/hi\u202ex.exe", "foo\nbar",
                    "app.p12", "secrets/list.txt", "a"*241, "d/"*33+"f"):
            with self.subTest(bad=bad):
                self.assertFalse(valid_path(bad))
        for path in ("目录/示例 1.md", "课件/题目.docx", "模型.glb", "LICENSE", "v2.3/demo.min.js", "a@b.txt"):
            self.assertTrue(valid_path(path))

    def test_origins(self):
        good = ("http://127.0.0.1:1234", "http://192.168.1.1:8080", "http://100.64.22.5:9564",
                "https://share.example.org", "https://site.example.org:9623")
        for base in good:
            self.assertEqual(origin(base+"/"), base)
            code = token()
            self.assertEqual(parse_link(base+"/s/"+"a"*24+"#"+code), (base,"a"*24,code))
        self.assertEqual(origin("https://a.example:443"), "https://a.example")
        for bad in ("http://127.0.0.2:8888", "http://example.org:1234", "http://localhost:8787",
                    "http://127.0.0.1:22", "http://127.1:8181", "http://0.0.0.0:1000",
                    "http://169.254.169.254:10000", "http://10.0.0.1:10000/path", "https://example.org?q",
                    "https://example.org@other.org", "https://user:p@other.org", "https://192.168.0.2",
                    "https://example.org#private", "file:///tmp/x", "https://e.x\\x", "https://e.x:890",
                    "https://example.org:65536", "https://%31.example.org", "\thttps://example.org"):
            with self.assertRaises(ValueError, msg=bad):
                origin(bad)
        with self.assertRaises(ValueError):
            parse_link(good[0]+"/s/"+"a"*24)

    def test_limits_and_cross_platform_names(self):
        row=file("a.txt", b"1")
        for names in (["hello","HELLO"],["data","data/a"],["a/b","a"],["é","e\u0301"],["a","ａ"]):
            with self.assertRaises(ValueError):
                validate(manifest([file(n,b"x") for n in names]))
        for rows in ([], [dict(row,size=MAX_FILE+1)], [dict(row,size=True)],
                     [dict(row,sha256="xyz")], [row,dict(row,path="b",size=2)],
                     [row]*(MAX_FILES+1), [file(str(i),bytes([i]))|{"size":MAX_FILE} for i in range(5)]):
            with self.assertRaises(ValueError):
                validate(manifest(rows))
        for name in ("run.py","app.exe","bad.html.txt.zip"):
            with self.assertRaises(ValueError):
                validate(manifest([file("index.html",b"ok"),file(name,b"!")],web=True))
        with self.assertRaises(ValueError):
            validate(manifest([row],web=True))

    def test_range(self):
        for pattern, result in [(None,(0,9,200)),("bytes=4-5",(4,6,206)),("bytes=8-",(8,9,206)),
                                ("bytes=-3",(6,9,206)),("bytes=3-100",(3,9,206))]:
            self.assertEqual(range_of(pattern,9),result)
        for bad in ("bytes=-0","bytes=8-6","bytes=20-","bytes=2-3,7-8","items=0-2","bytes=-"):
            with self.assertRaises(web.HTTPRequestRangeNotSatisfiable):
                range_of(bad,9)


class Fixture:
    def owner(self, key=None):
        return self.store.bind(self.store.invite("demo"),public_key(key or self.key))["owner"]

    def begin(self, content=b"v1", *, work=None, revision=1, owner=None, follow=True,
              slots=0, download=True, password="", web=False, ttl=604800, name=None):
        rows = [file(name or ("index.html" if web else "file.txt"),content)]
        spec = manifest(rows,work,revision,web)
        who = owner or self.who
        policy = dict(secret=token_hash(self.secret), follow=follow, slots=slots,
                      download=download, password=password, ttl=ttl)
        data = dict(work=spec["work"],package=seal(spec,self.key),policy=policy)
        result = self.store.begin(who,data)
        self.assertEqual(result["hash"],digest(encoded(spec)))
        return dict(work=spec["work"], version=result["hash"], owner=who, missing=result["missing"],
                    data=data, spec=spec, content=content)

    def upload(self, p):
        for sha in p["missing"]:
            tmp = self.root/secrets.token_hex(8)
            tmp.write_bytes(p["content"])
            self.store.put(p["owner"],p["work"],p["version"],sha,tmp,digest(p["content"]))

    def commit(self,p):
        return self.store.commit(p["owner"],p["work"],p["version"])

    def publish(self,*a,**kw):
        p=self.begin(*a,**kw)
        self.upload(p)
        self.commit(p)
        return p

    def claim(self,p,previous="",password=""):
        return self.store.claim(p["work"],self.secret,password,previous)


class Transactions(Fixture,unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.key=publisher_key(self.root/"publisher")
        self.store=StationStore(self.root/"station")
        self.who,self.secret=self.owner(),token()

    def test_invitation_and_signatures(self):
        bound=self.store.invite("short",60)
        self.store.bind(bound,public_key(self.key))
        with self.assertRaises(ValueError):
            self.store.bind(bound,public_key(self.key))
        p=self.begin()
        original=p["data"]["package"]
        signed=dict(original,signature="AAAA")
        with self.assertRaises(ValueError):
            verify(signed,p["work"])
        other=publisher_key(self.root/"elsewhere")
        with self.assertRaises(ValueError):
            self.store.begin(self.who,dict(p["data"],package=seal(p["spec"],other)))
        with self.assertRaises(ValueError):
            verify(original,"f"*24)
        self.assertNotIn(str(self.root).encode(),encoded(p["spec"]))

    def test_incremental_and_atomic(self):
        p=self.publish()
        visit=self.claim(p)
        again=self.store.begin(self.who,p["data"])
        self.assertTrue(again["committed"])
        self.assertEqual(self.commit(p)["revision"],1)
        same=self.publish(work=p["work"],revision=2)
        self.assertEqual(same["missing"],[])
        partial=self.begin(b"other",work=p["work"],revision=3)
        with self.assertRaises(ValueError):
            self.commit(partial)
        self.assertEqual(self.store.access(p["work"],visit)[0]["revision"],2)
        tmp=self.root/"invalid"
        tmp.write_bytes(b"bad")
        with self.assertRaises(ValueError):
            self.store.put(self.who,p["work"],partial["version"],partial["missing"][0],tmp,digest(b"bad"))
        self.upload(partial)
        self.assertEqual(self.commit(partial)["revision"],3)
        self.assertEqual(len(self.store.history(self.who,p["work"])["releases"]),3)
        self.assertEqual(self.store.listing(self.who)["usage"]["storage"],7)
        self.assertNotIn("package",self.store.access(p["work"],visit,partial["version"])[0])

    def test_isolated_owners_and_disable(self):
        p=self.publish()
        visit=self.claim(p)
        other=self.owner()
        second=self.begin(owner=other)
        self.assertTrue(second["missing"])
        with self.assertRaises(ValueError):
            self.store.manage(other,p["work"],dict(action="delete",confirm=True))
        self.store.disable(self.who)
        self.assertIsNone(self.store.access(p["work"],visit))
        with self.assertRaises(ValueError):
            self.store.listing(self.who)
        self.store.manage(self.who,p["work"],dict(action="delete",confirm=True),admin=True)

    def test_fixed_and_preview_permissions(self):
        p=self.publish(follow=False,download=False)
        with self.assertRaises(ValueError):
            self.begin(work=p["work"],revision=2)
        with self.assertRaises(ValueError):
            self.begin(name="document.bin",download=False)
        with self.assertRaises(ValueError):
            self.begin(work=p["work"],revision=2,web=True)

    def test_capacity_and_traffic(self):
        self.store.quota=4
        self.store.total=6
        self.store.traffic=5
        self.store.daily=6
        self.publish(b"1234")
        self.publish(b"1234")
        with self.assertRaises(ValueError):
            self.begin(b"x")
        another=self.owner()
        with self.assertRaises(ValueError):
            self.begin(b"abc",owner=another)
        self.assertTrue(self.store.charge(self.who,5))
        self.assertFalse(self.store.charge(self.who,1))
        self.assertTrue(self.store.charge(another,1))
        self.assertFalse(self.store.charge(another,1))

    def test_browser_refresh_and_slots_are_atomic(self):
        p=self.publish(slots=1)
        def compete():
            try:
                return self.claim(p)
            except ValueError:
                return None
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as workers:
            winners=list(filter(None,workers.map(lambda _:compete(),range(15))))
        self.assertEqual(len(winners),1)
        self.assertEqual(self.claim(p,previous=winners[0]),winners[0])
        self.assertEqual(self.store.listing(self.who)["items"][0]["visitors"],1)

    def test_expiry_rotation_and_revocation(self):
        p=self.publish(slots=1,password="open-source",ttl=60)
        work=p["work"]
        with self.assertRaises(ValueError):
            self.claim(p,password="wrong")
        visit=self.claim(p,password="open-source")
        _,_,generation=self.store.access(work,visit)
        with patch("sharing.store.now",return_value=int(time.time())+120):
            self.assertIsNone(self.store.access(work,visit))
            self.assertFalse(self.store.valid(work,generation))
            with self.assertRaises(ValueError):
                self.begin(work=work,revision=2)
            self.store.manage(self.who,work,dict(action="renew",ttl=0))
            self.assertTrue(self.store.access(work,visit))
        fresh=token()
        self.store.manage(self.who,work,dict(action="rotate",secret=token_hash(fresh)))
        self.assertFalse(self.store.valid(work,generation))
        self.assertIsNone(self.store.access(work,visit))
        with self.assertRaises(ValueError):
            self.claim(p,password="open-source")
        self.secret=fresh
        new=self.claim(p,password="open-source")
        self.store.manage(self.who,work,dict(action="revoke"))
        self.assertIsNone(self.store.access(work,new))
        with self.assertRaises(ValueError):
            self.store.manage(self.who,work,dict(action="renew",ttl=0))

    def test_restart_and_retention(self):
        p=self.publish()
        q=self.publish()
        visit=self.claim(p)
        self.store=StationStore(self.root/"station")
        self.assertEqual(self.store.access(p["work"],visit)[0]["hash"],p["version"])
        self.store.manage(self.who,p["work"],dict(action="delete",confirm=True))
        self.assertEqual(self.store.listing(self.who)["usage"]["storage"],2)
        self.assertIsNotNone(self.store.access(q["work"],self.claim(q)))
        self.store.manage(self.who,q["work"],dict(action="delete",confirm=True))
        self.store.clean(force=True)
        self.assertEqual(self.store.listing(self.who)["usage"]["storage"],0)


class ProtocolHTTP(Fixture,unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.station=await Station(self.root/"server",port=0).start()
        self.addAsyncCleanup(self.station.close)
        self.client=aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),trust_env=False)
        self.addAsyncCleanup(self.client.close)
        self.key=publisher_key(self.root/"author")
        self.store=self.station.store
        self.who,self.secret=self.owner(),token()

    async def test_authority_is_separate(self):
        p=self.publish()
        base=self.station.url
        link=base+"/s/"+p["work"]
        h={"Content-Type":"application/json","X-Qitai-Share":"1"}
        for method,url,headers,expected in [
            ("GET","/api/state",{},404),("GET","/android/Qitai.apk",{},404),
            ("POST","/v1/list",h,401),("POST","/v1/commit",h,401),
            ("GET","/s/"+p["work"]+"/info",{},401),("GET","/",{"Host":"other.invalid"},403),
            ("GET","/",{"Origin":"https://outside.invalid"},403),
            ("GET","/gate.js",{"Service-Worker":"script"},403)]:
            async with self.client.request(method,base+url,headers=headers) as response:
                self.assertEqual(response.status,expected,url)
        async with self.client.head(link) as response:
            self.assertEqual(response.status,200)
        self.assertEqual(self.store.listing(self.who)["items"][0]["visitors"],0)
        async with self.client.post(link+"/enter",headers={**h,"Origin":base},json=dict(secret=self.secret)) as res:
            self.assertEqual(await res.json(),{})
            self.assertIn("HttpOnly",res.headers["Set-Cookie"])
            self.assertIn("SameSite=Strict",res.headers["Set-Cookie"])

    async def test_no_download_and_same_origin(self):
        p=self.publish(b"123456789",download=False)
        headers={"Authorization":"Bearer "+self.claim(p)}
        link=self.station.url+"/s/"+p["work"]
        for suffix in ("archive/"+p["version"],"file/"+p["version"]+"/0"):
            async with self.client.get(link+"/"+suffix,headers=headers) as res:
                self.assertEqual(res.status,403)
        preview=link+"/preview/"+p["version"]+"/0"
        async with self.client.get(preview,headers={**headers,"Range":"bytes=2-4"}) as res:
            self.assertEqual(res.status,206)
            self.assertIn("sandbox",res.headers["Content-Security-Policy"])
            self.assertEqual(await res.read(),b"345")
        async with self.client.get(preview,headers={**headers,"Sec-Fetch-Site":"cross-site"}) as res:
            self.assertEqual(res.status,403)
        self.store.manage(self.who,p["work"],dict(action="revoke"))
        async with self.client.get(preview,headers=headers) as res:
            self.assertEqual(res.status,410)

    async def test_passive_file_types_and_expired_upload(self):
        for name in ("given.html","diagram.svg","demo.js","report.exe"):
            p=self.publish(b"sample",name=name)
            headers={"Authorization":"Bearer "+self.claim(p)}
            target=self.station.url+"/s/"+p["work"]
            for kind,expected in (("preview",403),("file",200)):
                async with self.client.get(target+"/"+kind+"/"+p["version"]+"/0",headers=headers) as res:
                    self.assertEqual(res.status,expected)
                    if expected==200:
                        self.assertIn("attachment",res.headers["Content-Disposition"])
                        self.assertEqual(res.content_type,"application/octet-stream")
        p=self.begin(b"incomplete")
        self.upload(p)
        with patch("sharing.store.now",return_value=int(time.time())+90000):
            self.store.clean()
            with self.assertRaises(ValueError):
                self.commit(p)

    async def test_reader_disconnect_during_media_range(self):
        path = self.root/"sample.mp3"
        path.write_bytes(b"media")
        row = file(path.name, path.read_bytes())
        content = Content(manifest([row]), lambda value: path)
        request = SimpleNamespace(method="GET", headers={"Range": "bytes=1-3"}, transport=None)
        with patch.object(web.StreamResponse, "prepare", new_callable=AsyncMock), \
                patch.object(web.StreamResponse, "write", side_effect=ConnectionResetError()) as send:
            response = await content.send(request, row)
        send.assert_awaited_once_with(b"edi")
        self.assertEqual(response.status, 206)
        self.assertFalse(response.keep_alive)

    async def test_authenticated_recheck_during_stream(self):
        p=self.publish(b"x"*2**20)
        headers={"Authorization":"Bearer "+self.claim(p)}
        link=self.station.url+"/s/"+p["work"]
        original=self.store.valid
        calls=[]
        def revoke(*args):
            calls.append(True)
            if len(calls)==3:
                self.store.manage(self.who,p["work"],dict(action="revoke"))
            return original(*args)
        with patch.object(self.store,"valid",side_effect=revoke):
            async with self.client.get(link+"/file/"+p["version"]+"/0",headers=headers) as res:
                self.assertEqual(res.status,200)
                with self.assertRaises(aiohttp.ClientPayloadError):
                    await asyncio.wait_for(res.read(),timeout=8)
            self.assertGreaterEqual(len(calls),3)
        async with self.client.get(link+"/info",headers=headers) as res:
            self.assertEqual(res.status,410)

    async def test_fixed_session_and_live_revocation(self):
        p=self.publish(b"first",web=True)
        headers={"Authorization":"Bearer "+self.claim(p),"X-Qitai-Share":"1"}
        link=self.station.url+"/s/"+p["work"]
        async with self.client.post(link+"/launch/"+p["version"],headers=headers,json={}) as res:
            base,ticket=(await res.json())["url"].split("/__launch#")
        async with self.client.post(base+"/__grant",data=ticket) as res:
            self.assertEqual(res.status,204)
            cookies=res.cookies
        async with self.client.post(base+"/__grant",data=ticket) as res:
            self.assertEqual(res.status,403)
        self.publish(b"next",work=p["work"],web=True,revision=2)
        async with self.client.get(base+"/",cookies=cookies) as res:
            self.assertEqual(await res.read(),b"first")
            self.assertIn("worker-src 'none'",res.headers["Content-Security-Policy"])
        async with self.client.get(link+"/file/"+p["version"]+"/0",headers=headers) as res:
            self.assertEqual(res.status,409)
        self.store.manage(self.who,p["work"],dict(action="revoke"))
        async with self.client.get(base+"/",cookies=cookies) as res:
            self.assertEqual(res.status,410)

    async def test_public_reverse_proxy_hosts_and_runtime(self):
        site=Station(self.root/"published",port=0,public_url="https://share.example.org")
        self.assertFalse(site.runnable)
        with self.assertRaises(ValueError):
            Station(self.root/"other",port=0,public_url="https://share.example.org",apps_domain="share.example.org")
        proxy=await Station(self.root/"proxy",port=0,public_url="https://share.example.org",
                            apps_domain="works.example.net").start()
        self.addAsyncCleanup(proxy.close)
        self.store=proxy.store
        self.who=self.owner()
        p=self.publish(b"self-host",web=True)
        here=f"http://127.0.0.1:{proxy.port}"
        headers={"Host":"share.example.org","Origin":"https://share.example.org",
                 "Authorization":"Bearer "+self.claim(p),"X-Qitai-Share":"1"}
        async with self.client.post(here+"/s/"+p["work"]+"/launch/"+p["version"],headers=headers,json={}) as res:
            url=(await res.json())["url"]
        host,ticket=url.removeprefix("https://").split("/__launch#")
        self.assertTrue(host.endswith(".works.example.net"))
        async with self.client.post(here+"/__grant",headers={"Host":host,"Origin":"https://"+host},data=ticket) as res:
            self.assertEqual(res.status,204)
            cookie=res.headers["Set-Cookie"]
            self.assertTrue(cookie.startswith("__Host-"))
            self.assertIn("Secure",cookie)
            self.assertNotIn("Domain=",cookie)
        async with self.client.get(here+"/",headers={"Host":host,"Cookie":cookie.split(";")[0]}) as res:
            self.assertEqual(await res.read(),b"self-host")
        async with self.client.get(here+"/v1/status",headers={"Host":"unregistered.works.example.net"}) as res:
            self.assertEqual(res.status,403)
