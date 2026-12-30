"""Offline Edge tests with simulated iLearnU pages and an isolated Windows profile."""
import asyncio
from io import BytesIO
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import client
import reader


class TransportTest(unittest.TestCase):
    def test_start_and_authenticated_ingest(self):
        with patch.object(client, "build_opener") as opener:
            send = opener.return_value.open
            send.side_effect = [BytesIO(b"{}"),BytesIO(b"{}")]
            client.send(client.HUB,{"courses":["IT 2400"],"tasks":[]})
            client.send(client.HUB,{"courses":["IT 2400"],"tasks":[{"title":"Homework"}]},"device")
            start, ingest = (call.args[0] for call in send.call_args_list)
            self.assertEqual(start.full_url,client.HUB+"/api/ilearn/start")
            self.assertEqual(ingest.full_url,client.HUB+"/api/ilearn/ingest")
            self.assertEqual(start.get_method(),"POST")
            self.assertEqual(ingest.get_method(),"POST")
            self.assertFalse(start.has_header("X-ingest-token"))
            self.assertEqual(ingest.get_header("X-ingest-token"),"device")


class SyncTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.traffic = []
        self.paths = []
        self.pages = []
        self.downloading = asyncio.Event()
        self.resume = asyncio.Event()
        self.resume.set()
        self.paused = self.revoked = self.offline = self.broken = False
        self.awaiting = True
        self.full = "Finish the worksheet " + "x"*4100 + "\nDue January 1, 2027"
        pw = await self.enterAsyncContext(client.async_playwright())
        browser = await pw.chromium.launch(channel="msedge", headless=True)
        self.addAsyncCleanup(browser.close)
        test = self

        class School:
            async def new_context(self, **kwargs):
                context = await browser.new_context(**kwargs)
                await context.route("**/*", test.respond)
                context.on("page", lambda page: test.pages.append(page))
                return context

        self.window = await browser.new_page(viewport={"width":390,"height":800})
        self.window.set_default_timeout(12000)
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.folder)))
        self.enterContext(patch.object(client,"send",self.send))
        self.sync = client.Sync(self.window,School())
        self.worker = asyncio.create_task(self.sync.run())
        self.addAsyncCleanup(self.shutdown)
        await self.window.locator("#connect:enabled").wait_for(timeout=20000)

    async def shutdown(self):
        self.resume.set()
        self.worker.cancel()
        await asyncio.gather(self.worker, return_exceptions=True)
        if not self.worker.cancelled():
            self.worker.result()

    async def respond(self, route):
        request = route.request
        path = request.url.removeprefix(reader.BASE)
        self.paths.append(path)
        if path=="/login":
            body = """<form method="post" action="/student" id="login_form">
                <input id="StudentNo" name="StudentNo"><input type="password" name="pass">
                <button type="submit">LOGIN</button></form>"""
        elif path=="/student":
            if request.method=="POST":
                self.assertIn("pass=private-test",request.post_data)
            body = '<a href="/student/class/123">IT 2400</a><a href="/student/class/333">IT 2401</a>'
        elif path=="/student/class/123":
            body = '<div class="col-md-9">There are no posts to display at the moment</div>'
        elif path=="/student/class/333":
            body = """<div class="col-md-9"><img src="/unused.png">
                <a href="/student/class/333/post/1"><div class="card"><b>Homework</b>
                <p>Posted December 12, 2026</p><p>Finish…</p></div></a>
                <a href="/student/class/333/post/2"><div class="card"><b>Welcome back</b>
                <p>Details…</p></div></a></div>"""
        elif path=="/student/class/333/post/1":
            body = f"""<div class="sp-content-text">{self.full.replace(chr(10),'<br>')}
                <a href="https://meet.google.com/abc-defg-hij">Join</a></div>"""
        elif path=="/student/class/333/post/2":
            self.downloading.set()
            await self.resume.wait()
            if self.broken:
                return await route.fulfill(status=503, body="Unavailable")
            body = '<div class="sp-content-text">First class next week.</div>'
        else:
            return await route.abort()
        await route.fulfill(body=body,content_type="text/html")

    def send(self, origin, payload, key=None):
        self.assertEqual(origin,client.HUB)
        self.traffic.append((key,payload))
        if self.offline:
            raise OSError("offline")
        if self.revoked:
            raise HTTPError(origin,401,"revoked",{},None)
        info = dict(name="Block TEST",code="AAAAABBBBB")
        if not key:
            return dict(info,upload_key="device",operator_code="TESTTESTTESTTEST")
        if payload.get("check"):
            return dict(info,paused=self.paused,awaiting_operator=self.awaiting)
        return {"changed":not payload.get("unchanged")}

    async def login(self, user="demo-user", setup=""):
        await self.window.fill("#user",user)
        await self.window.fill("#pass","private-test")
        if setup:
            await self.window.click("#form summary")
            await self.window.fill("#setup",setup)
        await self.window.click("#connect")

    async def logout(self):
        await self.window.click("#stop")
        await self.window.locator("#connect:enabled").wait_for(timeout=5000)
        self.assertEqual(await self.window.inner_text("#claim"),"")
        self.assertEqual(await self.window.inner_text("#code"),"")

    async def finished(self):
        await self.window.locator("#refresh:enabled").wait_for()
        self.assertTrue((await self.window.inner_text("#last")).startswith("Last sync:"))
        self.assertFalse(await self.window.is_visible("#status.error"))

    async def test_early_codes_and_return(self):
        self.resume.clear()
        await self.login()
        await asyncio.wait_for(self.downloading.wait(), 20)
        for selector, value in [("#code","AAAAA-BBBBB"),("#claim","TESTTESTTESTTEST"),
                                ("#stats","Syncing class 2 of 2 · IT 2401"),
                                ("#status","Reading post 2 of 2")]:
            self.assertTrue(await self.window.is_visible(selector))
            self.assertEqual(await self.window.inner_text(selector),value)
        self.assertEqual(await self.window.input_value("#pass"),"")
        self.assertTrue(await self.window.evaluate("document.documentElement.scrollWidth<=innerWidth"))
        self.assertTrue(await self.window.is_disabled("#refresh"))
        await self.window.evaluate("()=>Promise.all([command('sync'),command('login','demo-user','private-test','')])")
        self.assertEqual(self.traffic,[(None,{"courses":["IT 2400","IT 2401"],"tasks":[]})])
        self.assertEqual(client.Pairing("demo-user").data["key"],"device")
        self.assertEqual(client.Pairing("demo-user").data["claim"],"TESTTESTTESTTEST")
        self.assertEqual(self.paths.count("/student"),1)
        self.assertNotIn("/unused.png",self.paths)
        self.assertEqual(len(self.pages),2)
        self.resume.set()
        await self.finished()
        self.assertTrue(self.pages[1].is_closed())
        key, snapshot = self.traffic[1]
        self.assertEqual(key,"device")
        self.assertEqual(len(snapshot["tasks"]),2)
        first = snapshot["tasks"][0]
        self.assertIn(self.full,first["body"])
        self.assertIn("https://meet.google.com/abc-defg-hij",first["body"])
        self.assertEqual(first["due_at"],"January 1, 2027")
        self.assertEqual(first["external_id"],f"task|{reader.HOME}/class/333|IT 2401|Homework|December 12, 2026")
        await self.window.click("#refresh")
        await self.finished()
        self.assertEqual(self.traffic[2:],[("device",{"check":True}),("device",{"unchanged":True})])
        await self.logout()
        await self.login()
        await self.finished()
        self.assertEqual(self.traffic[4:],[("device",{"check":True}),("device",snapshot)])
        self.assertNotIn("private-test",str(self.traffic))
        self.assertNotIn("demo-user",str(self.traffic))
        self.assertEqual(len(list(self.folder.rglob("*.bin"))),1)

    async def test_failure_offline_and_retry(self):
        await self.login()
        await self.finished()
        old = self.sync.previous
        self.broken = True
        await self.window.click("#refresh")
        await self.window.locator("#status.error").wait_for()
        await self.window.locator("#refresh:enabled").wait_for()
        self.assertEqual(await self.window.inner_text("#refresh"),"Retry now")
        self.assertIs(self.sync.previous,old)
        self.assertEqual(self.traffic[2:],[("device",{"check":True})])
        self.assertTrue(await self.window.is_visible("#claim"))
        self.broken = False
        self.offline = True
        await self.window.click("#refresh")
        await self.window.locator("#refresh:enabled").wait_for()
        self.assertTrue(await self.window.is_visible("#status.error"))
        self.assertIs(self.sync.previous,old)
        self.offline = False
        await self.window.click("#refresh")
        await self.finished()
        self.assertEqual(self.traffic[-1],("device",{"unchanged":True}))
        self.assertEqual(sum(key is None for key,_ in self.traffic),1)

    async def test_cancel_and_resume(self):
        self.resume.clear()
        await self.login()
        await asyncio.wait_for(self.downloading.wait(),20)
        await self.logout()
        self.assertEqual(len(self.traffic),1)
        self.resume.set()
        await self.login()
        await self.finished()
        self.assertEqual(self.traffic[1],("device",{"check":True}))
        self.assertEqual(len(self.traffic),3)

    async def test_setup_pause_claim_revocation_and_isolation(self):
        self.paused = True
        await self.login(setup="SETUPTESTCODEXYZ")
        await self.window.locator("#refresh:enabled").wait_for()
        self.assertEqual(await self.window.inner_text("#heading"),"Sync paused")
        self.assertFalse(await self.window.is_visible("#invite"))
        self.assertEqual(self.traffic,[(None,{"setup":"SETUPTESTCODEXYZ"}),("device",{"check":True})])
        self.paused = self.awaiting = False
        await self.window.click("#refresh")
        await self.finished()
        self.assertFalse(await self.window.is_visible("#admin"))
        self.revoked = True
        await self.window.click("#refresh")
        await self.window.locator("#loginStatus.error").wait_for()
        self.assertEqual(await self.window.inner_text("#code"),"")
        self.assertEqual(self.traffic[-1],("device",{"check":True}))
        self.revoked = False
        await self.login("another-user")
        await self.finished()
        self.assertEqual(self.traffic[-2],(None,{"courses":["IT 2400","IT 2401"],"tasks":[]}))
        self.assertEqual(len(list(self.folder.rglob("*.bin"))),2)
