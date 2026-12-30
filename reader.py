"""Read iLearnU class feeds in a local browser session."""
import re
from urllib.parse import urljoin, urlsplit

BASE = "https://www.ilearnu.lu.edu.ph"
HOME = BASE + "/student"
TASK = re.compile(r"\b(task|assignment|activity|quiz|exam|lab|project|homework|submission|deadline|due|worksheet|seatwork|module|test)\b", re.I)
DEADLINE = re.compile(r"(?:due|deadline|until|closes?|submit\s+by)[:\s-]+(?:of\s+)?([^\n|•]+)", re.I)
DATE = re.compile(r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}(?:,\s*\d{4})?(?:\s+at\s+\d{1,2}:\d{2}\s*(?:AM|PM))?", re.I)
POSTED = re.compile(r"Posted\s+([^\n]+)", re.I)


def class_url(href):
    url = urlsplit(urljoin(BASE, href))
    if url.scheme == "https" and url.netloc == urlsplit(BASE).netloc and re.fullmatch(
            r"/student/class/[0-9]+/?", url.path):
        return BASE + url.path.rstrip("/")
    return None


class SignInRequired(Exception):
    pass


async def login(page, username, password):
    from playwright.async_api import TimeoutError as BrowserTimeout
    await page.goto(BASE+"/login", wait_until="domcontentloaded", timeout=45000)
    if page.url.split("?")[0].rstrip("/") == HOME:
        return
    if page.url.split("?")[0].rstrip("/") != BASE+"/login":
        raise SignInRequired
    identity = page.locator("#StudentNo, input[name='StudentNo'], input[name='student_no']").first
    await identity.wait_for(timeout=15000)
    if await page.locator("#browser_id").count():
        await page.wait_for_function("() => !!document.querySelector('#browser_id')?.value.trim()",timeout=12000)
    await identity.fill(username)
    await page.locator('input[type="password"]').first.fill(password)
    await page.locator('#login_form button[type="submit"], #login_form button:has-text("LOGIN"), button[type="submit"], input[type="submit"]').first.click()
    try:
        await page.wait_for_url(HOME+"**", wait_until="domcontentloaded", timeout=15000)
    except BrowserTimeout:
        raise SignInRequired from None


async def classes(page):
    await page.goto(HOME, wait_until="domcontentloaded", timeout=45000)
    if not page.url.startswith(HOME):
        raise SignInRequired
    await page.locator('a[href*="/student/class/"]').first.wait_for(state="attached", timeout=30000)
    rows = await page.locator('a[href*="/student/class/"]').evaluate_all(
        """links => links.map(a=>[a.href, a.innerText || a.textContent, a.parentElement?.title])""")
    result = {}
    for href, label, title in rows:
        url = class_url(href)
        label = " ".join(label.split())
        if url and label:
            result.setdefault(url, label + (" ("+title.strip()+")" if title else ""))
    if not result:
        raise ValueError("No classes found")
    return result


async def read_card(card, url, subject):
    text = (await card.inner_text()).strip()
    if len(text) < 8 or all(x in text.lower() for x in ("quiz", "examination", "virtual class")):
        return None
    heading = card.locator("h1,h2,h3,h4,h5,h6,.card-title,strong,b").first
    title = await heading.inner_text() if await heading.count() else text.splitlines()[0]
    title = " ".join(title.split()) or text.splitlines()[0]
    if len(title)>140:
        title = title[:137]+"..."
    kind = "task" if TASK.search((await card.get_attribute("class") or "")+" "+text) else "announcement"
    links = await card.evaluate("""el => [el.closest('a[href]'),...el.querySelectorAll('a[href]')]
                                      .filter(Boolean).map(a=>a.href)""")
    # Only follow class post detail pages. Never upload account pages or browser state.
    source = url
    for href in links:
        clean = href.split("?")[0].split("#")[0].rstrip("/")
        if re.fullmatch(re.escape(url)+r"/post/[0-9]+", clean):
            source = clean
            break
    body = "\n".join(s.strip() for s in text.splitlines() if s.strip() != title)
    if source != url:
        detail = await card.page.context.new_page()
        try:
            response = await detail.goto(source, wait_until="domcontentloaded", timeout=35000)
            if not response or not response.ok or detail.url.rstrip("/") != source:
                raise ValueError("Could not read the selected class post")
            content = detail.locator(".sp-content-text")
            full = "\n".join(await content.all_inner_texts()).strip()
            if len(full) > len(body):
                body = full
            links.extend(await content.locator("a[href]").evaluate_all("a=>a.map(e=>e.href)"))
        finally:
            await detail.close()
    for href in dict.fromkeys(links):
        if href.startswith("https://meet.google.com/") and href not in body:
            body += "\n" + href
    full_text = text + "\n" + body
    posted = POSTED.search(full_text)
    fallback = DATE.search(full_text)
    date = posted.group(1).strip()[:80] if posted else fallback.group() if fallback else "N/A"
    due = DEADLINE.search(full_text)
    # Preserve the original scraper's identity format for saved task states.
    return dict(external_id=f"{kind}|{url}|{subject}|{title}|{date}",
                title=title, kind=kind, body=body.strip()[:4000], course_code=subject,
                source_url=source, posted_at=date if date!="N/A" else "", due_at=due.group(1).strip()[:120] if due else "")


async def scrape(page, selected):
    posts = {}
    for url, subject in selected.items():
        if class_url(url) != url:
            raise ValueError("Invalid class address")
        response = await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        if page.url.startswith(BASE+"/login"):
            raise SignInRequired
        if not response or not response.ok or class_url(page.url) != url:
            raise ValueError("Check iLearnU sign-in")
        main = page.locator("div.col-md-9").first
        await main.wait_for(state="visible", timeout=20000)
        if "there are no posts to display at the moment" in (await main.inner_text()).lower():
            continue
        cards = main.locator(":scope > a > div.card, :scope > div.card").filter(
            has_not=page.locator(".subject-hero"))
        if not await cards.count():
            cards = main.locator(".card:not(.subject-hero)")
        found = False
        for card in await cards.all():
            if "subject-hero" in (await card.get_attribute("class") or ""):
                continue
            item = await read_card(card, url, subject)
            if item:
                posts[item["external_id"]] = item
                found = True
        if not found:
            raise ValueError("Incomplete class page")
    return list(posts.values())
