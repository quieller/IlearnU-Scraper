"""2BYTE Windows sync. Only the class snapshot leaves the school browser."""
import asyncio
import ctypes
from ctypes import wintypes
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from playwright.async_api import async_playwright, Error
import reader

HUB = "https://sd2bblockhub-production.up.railway.app"
ASSETS = Path(__file__).resolve().parent
UI = (ASSETS / "index.html").as_uri()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def send(origin, payload, key=None):
    if origin != HUB and not re.fullmatch(r"http://(?:localhost|127\.0\.0\.1)(?::\d+)?", origin):
        raise ValueError("Invalid server address")
    action = "ingest" if key else "pair" if "setup" in payload else "start"
    headers = {"Content-Type": "application/json"}
    if key:
        headers["X-Ingest-Token"] = key
    req = Request(origin+"/api/ilearn/"+action, json.dumps(payload,ensure_ascii=False).encode(),headers)
    with build_opener(NoRedirect()).open(req, timeout=30) as response:
        return json.load(response)


class Blob(ctypes.Structure):
    _fields_ = [("length",wintypes.DWORD),("data",ctypes.c_void_p)]


def protect(raw, decrypt=False):
    """Current Windows user DPAPI, without a machine-wide key or external packages."""
    buf = ctypes.create_string_buffer(raw)
    source = Blob(len(raw), ctypes.addressof(buf))
    out = Blob()
    lib = ctypes.windll.crypt32
    call = lib.CryptUnprotectData if decrypt else lib.CryptProtectData
    if not call(ctypes.byref(source),None,None,None,None,1,ctypes.byref(out)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(out.data, out.length)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(out.data))


class Pairing:
    def __init__(self, username):
        folder = Path(os.environ["LOCALAPPDATA"]) / "2BYTE" / "Scrapers"
        folder.mkdir(parents=True,exist_ok=True)
        name = hashlib.sha256((HUB+"|"+username.strip().casefold()).encode()).hexdigest()
        self.path = folder / (name+".bin")
        self.data = json.loads(protect(self.path.read_bytes(),True)) if self.path.exists() else {}
        self.unsaved = False

    def save(self):
        raw = protect(json.dumps(self.data).encode())
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(raw)
        tmp.replace(self.path)
        self.unsaved = False

    def remember(self, reply):
        self.data = {"key":reply["upload_key"],"claim":reply.get("operator_code"),"until":time.time()+86400}
        self.unsaved = True
        self.save()


class Sync:
    def __init__(self, window, browser):
        self.window, self.browser = window,browser
        self.context = self.pair = self.previous = None
        self.state = {}
        self.events = asyncio.Queue(maxsize=1)
        self.busy = False
        self.job = None

    async def show(self, **changes):
        self.state.update(changes)
        if not self.window.is_closed() and self.window.url == UI:
            await self.window.evaluate("s=>update(s)",self.state)

    async def command(self, source, action, *fields):
        if source["frame"] != self.window.main_frame or self.window.url != UI:
            return
        if action == "stop" and self.job and not self.job.done():
            if not self.job.cancelling():
                self.job.cancel()
            return
        if self.busy or self.events.full():
            return
        if action == "login" and len(fields)==3 and not self.context:
            self.events.put_nowait((action,fields))
        elif action in ("stop","sync") and self.context:
            self.events.put_nowait((action,()))

    async def stop(self, message=""):
        if self.context:
            await self.context.close()
        self.context = self.pair = self.previous = self.page = None
        self.setup = ""
        self.state = {}
        await self.show(active=False,busy=False,error=bool(message),message=message)

    async def signin(self, username, password, setup):
        self.context = await self.browser.new_context(service_workers="block")
        self.page = await self.context.new_page()
        # Never fill credentials after a redirect to another site.
        async def guard(route):
            if route.request.resource_type in {"image","font","media"}:
                return await route.abort()
            if route.request.is_navigation_request() and not route.request.url.startswith(reader.BASE+"/"):
                return await route.abort()
            await route.fallback()
        await self.context.route("**/*",guard)
        await reader.login(self.page,username,password)
        self.pair = Pairing(username)
        self.setup = setup
        self.after_login = True
        await self.show(active=True,heading="Reading your classes…",message="")

    async def provision(self, payload):
        # A one-time setup or start may succeed even if the window closes.
        # Finish saving its response before letting cancellation unwind.
        async def request_and_save():
            reply = await asyncio.to_thread(send,HUB,payload)
            self.setup = ""
            self.pair.remember(reply)
            return reply

        request = asyncio.create_task(request_and_save())
        try:
            return await asyncio.shield(request)
        except asyncio.CancelledError:
            await asyncio.gather(request,return_exceptions=True)
            raise

    async def ready(self, info):
        code = info["code"]
        claim = self.pair.data.get("claim") if time.time()<self.pair.data["until"] else None
        await self.show(active=True,name=info["name"],heading="Your block is ready",
                        code=code[:5]+"-"+code[5:],claim=claim,error=False)

    async def sync(self):
        if self.pair.unsaved:
            self.pair.save()
        key = self.pair.data.get("key")
        if self.setup:
            await self.show(message="Connecting to your block…")
            await self.provision({"setup":self.setup})
            key = self.pair.data["key"]
        if key:
            await self.show(message="Checking your block…")
            info = await asyncio.to_thread(send,HUB,{"check":True},key)
            if info["paused"]:
                await self.show(name=info["name"],heading="Sync paused",code="",claim="",stats="",
                                message="Your admin paused this block. Checking again in 15 minutes.")
                return
            if info.get("awaiting_operator") is False and self.pair.data.get("claim"):
                self.pair.data.pop("claim")
                self.pair.save()
            await self.ready(info)
        await self.show(message="Finding classes on iLearnU…",stats="")
        after_login, self.after_login = self.after_login, False
        selected = await reader.classes(self.page, after_login=after_login)
        if not key:
            await self.show(message="Creating your block…")
            info = await self.provision({"courses":list(selected.values()),"tasks":[]})
            key = self.pair.data["key"]
            await self.ready(info)
        items = await reader.scrape(self.page,selected,self.show)
        payload = {"tasks":items,"courses":list(selected.values())}
        stats = f"{len(selected)} classes · {len(items)} posts"
        await self.show(stats=stats,message="Sending updates to 2BYTE…")
        request = {"unchanged":True} if self.previous==payload else payload
        reply = await asyncio.to_thread(send,HUB,request,key)
        self.previous = payload
        await self.ready({**info,**reply})
        await self.show(message="",last="Last sync: "+datetime.now().strftime("%I:%M %p").lstrip("0"))

    async def work(self, fields):
        await self.show(busy=True,error=False,message="Connecting…")
        if fields:
            try:
                await self.signin(*fields)
            finally:
                fields = ()
        await self.sync()

    async def run(self):
        await self.window.expose_binding("command",self.command)
        await self.window.goto(UI)
        self.window.on("load",lambda: asyncio.create_task(self.show()) if self.window.url==UI else None)
        await self.stop()
        while True:
            try:
                action,fields = await asyncio.wait_for(self.events.get(),900 if self.context else None)
            except asyncio.TimeoutError:
                action,fields = "sync",()
            self.busy = True
            try:
                if action=="stop":
                    await self.stop()
                    continue
                self.job = asyncio.create_task(self.work(fields))
                fields = ()
                await self.job
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():
                    raise
                await self.stop()
            except reader.SignInRequired:
                await self.stop("Sign in again. Check your iLearnU username and password.")
            except HTTPError as error:
                error.close()
                if error.code in (401,403):
                    await self.stop("Connection revoked or setup expired. Ask your block admin for a new setup code.")
                elif error.code == 409:
                    await self.show(heading="Sync paused",code="",claim="",stats="",
                                    message="Your admin paused this block. Checking again in 15 minutes.")
                else:
                    await self.failure({413:"Class data exceeds the server limit.",429:"Too many requests. Try again later.",
                                        400:"Check your setup code or class data."}.get(error.code,"2BYTE couldn’t accept this sync."))
            except (OSError,ValueError,Error,KeyError):
                if self.pair and self.pair.unsaved:
                    await self.failure("Couldn’t save your block on this PC. Check disk access and retry before signing out.")
                else:
                    await self.failure("Couldn’t complete sync. Check your connection and iLearnU access.")
            finally:
                self.job = None
                self.busy = False
                await self.show(busy=False)

    async def failure(self,message):
        if not self.pair:
            await self.stop(message)
        else:
            await self.show(active=True,heading="Sync interrupted",error=True,message=message+" Retrying in 15 minutes.")


async def main():
    async with async_playwright() as pw:
        check = "--check" in sys.argv
        shell = await pw.chromium.launch_persistent_context("",channel="msedge",headless=check,
            args=["--app="+UI,"--window-size=490,820"],no_viewport=True,
            ignore_default_args=["about:blank"])
        try:
            window = next((p for p in shell.pages if p.url==UI),shell.pages[0])
            browser = await pw.chromium.launch(channel="msedge",headless=True)
            try:
                worker = asyncio.create_task(Sync(window,browser).run())
                if check:
                    await window.locator("#connect:enabled").wait_for(timeout=12000)
                    assert protect(protect(b"test"),True)==b"test"
                    worker.cancel()
                    await asyncio.gather(worker,return_exceptions=True)
                    return
                closed = asyncio.create_task(window.wait_for_event("close",timeout=0))
                done,pending = await asyncio.wait((worker,closed),return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending,return_exceptions=True)
                if worker in done and not window.is_closed():
                    worker.result()
            finally:
                await browser.close()
        finally:
            await shell.close()


if __name__=="__main__":
    try:
        asyncio.run(main())
    except Exception:
        if "--check" in sys.argv:
            sys.exit(1)
        ctypes.windll.user32.MessageBoxW(None,"Could not open 2BYTE. Check Microsoft Edge and try again.","2BYTE",16)
        sys.exit(1)
