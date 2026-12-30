"""Run with python -m unittest test_sync. No network, accounts or real profiles."""
import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
import client
import reader


class SyncTest(unittest.IsolatedAsyncioTestCase):
    async def test_sync(self):
        traffic = []
        school = reader.BASE
        async def respond(route):
            request = route.request
            path = request.url.removeprefix(school)
            if path=="/login":
                body = """<form method="post" action="/student" id="login_form">
                    <input id="StudentNo" name="StudentNo"><input type="password" name="pass">
                    <button type="submit">LOGIN</button></form>"""
            elif path=="/student":
                if request.method=="POST":
                    assert "pass=private-test" in request.post_data
                body = '<a href="/student/class/123">IT 2400</a><a href="/student/class/333">IT 2401</a>'
            elif path=="/student/class/123":
                body = '<div class="col-md-9"><div class="card"><b>Homework</b><p>Due January 1, 2027</p></div></div>'
            elif path=="/student/class/333":
                body = '<div class="col-md-9">There are no posts to display at the moment</div>'
            else:
                return await route.abort()
            await route.fulfill(body=body,content_type="text/html")

        def send(origin,payload,key=None):
            traffic.append((key,payload))
            response = dict(name="Block TEST",code="AAAAABBBBB",paused=False)
            if not key:
                response.update(upload_key="device",operator_code="TESTTESTTESTTEST")
            return response

        async with client.async_playwright() as pw:
            browser = await pw.chromium.launch(channel="msedge",headless=True)
            class School:
                async def new_context(self,**kwargs):
                    context = await browser.new_context(**kwargs)
                    await context.route("**/*",respond)
                    return context

            window = await browser.new_page(viewport={"width":390,"height":800})
            with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,LOCALAPPDATA=folder), patch.object(client,"send",send):
                worker = asyncio.create_task(client.Sync(window,School()).run())
                try:
                    await window.wait_for_selector("#connect:enabled",timeout=15000)
                    for i in range(2):
                        await window.fill("#user","demo-user")
                        await window.fill("#pass","private-test")
                        await window.click("#connect")
                        await window.wait_for_selector("#invite:visible",timeout=20000)
                        self.assertEqual(await window.inner_text("#code"),"AAAAA-BBBBB")
                        self.assertEqual(await window.input_value("#pass"),"")
                        self.assertTrue(await window.evaluate("document.documentElement.scrollWidth<=innerWidth"))
                        if not i:
                            await window.click("#refresh")
                            await window.locator("#refresh:enabled").wait_for()
                        await window.click("#stop")
                        await window.wait_for_selector("#login:visible")
                        self.assertEqual(await window.inner_text("#claim"),"")
                    self.assertEqual(sum(key is None for key,_ in traffic),1)
                    self.assertNotIn("private-test",str(traffic))
                    self.assertNotIn("demo-user",str(traffic))
                    self.assertEqual(traffic[0][1]["courses"],["IT 2400","IT 2401"])
                    self.assertEqual(len(traffic[0][1]["tasks"]),1)
                    self.assertEqual(len(list(Path(folder).rglob("*.bin"))),1)
                finally:
                    worker.cancel()
                    await asyncio.gather(worker,return_exceptions=True)
                    await browser.close()
