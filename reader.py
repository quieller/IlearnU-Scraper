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


async def classes(page, *, after_login=False):
    if not after_login or page.url.split("?")[0].rstrip("/") != HOME:
        response = await page.goto(HOME, wait_until="domcontentloaded", timeout=45000)
        if not response or not response.ok:
            raise ValueError("Could not open your classes")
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


async def class_cards(page, url):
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
        return []
    cards = main.locator(":scope > a > div.card, :scope > div.card").filter(
        has_not=page.locator(".subject-hero"))
    if not await cards.count():
        cards = main.locator(".card:not(.subject-hero)")
    # One browser round trip for the whole feed, including collapsed previews.
    rows = await cards.evaluate_all("""cards => cards.map(el => ({
        text: el.innerText.trim(), classes: el.className,
        title: el.querySelector('h1,h2,h3,h4,h5,h6,.card-title,strong,b')?.innerText,
        links: [el.closest('a[href]'), ...el.querySelectorAll('a[href]')].filter(Boolean).map(a=>a.href)
    }))""")
    rows = [row for row in rows if "subject-hero" not in row["classes"] and len(row["text"]) >= 8
            and not all(x in row["text"].lower() for x in ("quiz", "examination", "virtual class"))]
    if not rows:
        raise ValueError("Incomplete class page")
    return rows


async def read_detail(detail, source):
    response = await detail.goto(source, wait_until="domcontentloaded", timeout=35000)
    if detail.url.startswith(BASE+"/login"):
        raise SignInRequired
    if not response or not response.ok or detail.url.rstrip("/") != source:
        raise ValueError("Could not read the selected class post")
    content = detail.locator(".sp-content-text")
    await content.first.wait_for(state="attached", timeout=10000)
    full = "\n".join(await content.all_inner_texts()).strip()
    links = await content.locator("a[href]").evaluate_all(
        "a=>a.filter(e=>e.href.startsWith('https://meet.google.com/')).map(e=>[e.href,e.innerText.trim()])")
    return full, links


async def read_card(card, url, subject, get_detail):
    text, links = card["text"], card["links"]
    title = card.get("title") or text.splitlines()[0]
    title = " ".join(title.split()) or text.splitlines()[0]
    if len(title)>140:
        title = title[:137]+"..."
    kind = "task" if TASK.search(card["classes"]+" "+text) else "announcement"
    # Only follow class post detail pages. Never upload account pages or browser state.
    source = url
    for href in links:
        clean = href.split("?")[0].split("#")[0].rstrip("/")
        if re.fullmatch(re.escape(url)+r"/post/[0-9]+", clean):
            source = clean
            break
    body = "\n".join(s.strip() for s in text.splitlines() if s.strip() != title)
    full, extra = "", []
    if source != url:
        full, extra = await get_detail(source)
        links.extend(href for href, _ in extra)
    # Keep the legacy date input even when a short detail replaces a long preview.
    full_text = text + "\n" + (full if len(full) > len(body) else body)
    body = full or body
    for href in dict.fromkeys(links):
        if href.startswith("https://meet.google.com/") and href not in body:
            body += "\n" + href
    posted = POSTED.search(full_text)
    fallback = DATE.search(full_text)
    date = posted.group(1).strip()[:80] if posted else fallback.group() if fallback else "N/A"
    due = DEADLINE.search(full) or DEADLINE.search(full_text)
    deadline = due.group(1).strip() if due else ""
    # An inline Meet button can share the deadline line in rendered text.
    for _, label in extra:
        if label:
            deadline = deadline.removesuffix(" " + label).strip()
    # Preserve the original scraper's identity format for saved task states.
    return dict(external_id=f"{kind}|{url}|{subject}|{title}|{date}",
                title=title, kind=kind, body=body.strip(), course_code=subject,
                source_url=source, posted_at=date if date!="N/A" else "", due_at=deadline[:120])


async def scrape(page, selected, progress):
    posts = {}
    detail = None
    details = {}

    async def get_detail(source):
        nonlocal detail
        if source not in details:
            if detail is None:
                detail = await page.context.new_page()
            details[source] = await read_detail(detail, source)
        return details[source]

    try:
        for index, (url, subject) in enumerate(selected.items(), 1):
            label = f"Syncing class {index} of {len(selected)} · {subject}"
            await progress(stats=label, message="Opening class…")
            cards = await class_cards(page, url)
            for number, card in enumerate(cards, 1):
                await progress(message=f"Reading post {number} of {len(cards)}")
                item = await read_card(card, url, subject, get_detail)
                posts[item["external_id"]] = item
    finally:
        if detail is not None:
            await detail.close()
    return list(posts.values())
