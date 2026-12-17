import asyncio
import json
import os
from pathlib import Path
import re
from urllib.parse import urljoin, urlparse

from dotenv import load_dotenv
from playwright.async_api import async_playwright

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env", override=True)

BASE_URL = os.getenv("ILEARNU_BASE_URL", "https://www.ilearnu.lu.edu.ph").rstrip("/")
LOGIN_URL = f"{BASE_URL}/login"
STUDENT_HOME_URL = f"{BASE_URL}/student"
SCHEDULE_URL = f"{BASE_URL}/student/schedule"
STUDENT_ID = os.getenv("ILEARNU_ID", "").strip()
PASSWORD = os.getenv("ILEARNU_PASS", "").strip()
HEADLESS = os.getenv("HEADLESS", "true").strip().lower() in {"1", "true", "yes"}

STATE_FILE = BASE_DIR / "seen_tasks.json"
CACHE_FILE = BASE_DIR / "latest_tasks.json"
PROFESSORS_FILE = BASE_DIR / "professors.json"
SCHEDULE_FILE = BASE_DIR / "schedule.json"
DEBUG_SCREENSHOT = BASE_DIR / "login_debug.png"
DEBUG_HTML = BASE_DIR / "login_debug.html"

TASK_KEYWORD_PATTERN = re.compile(
    r"\b(?:task|assignment|activity|quiz|exam|lab|project|homework|submission|deadline|due|worksheet|seatwork|module|test)\b",
    re.IGNORECASE,
)

DAYS_OF_WEEK = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
TIME_SLOT_PATTERN = re.compile(r"^\s*(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})\s*$")
POST_URL_PATTERN = re.compile(r"(?:https?://[^\s\"'<>]+)?/student/class/\d+/post/\d+")
URL_PATTERN = re.compile(r"https?://[^\s<>\"'|]+")

PROFESSOR_PATTERN = re.compile(
    r"(?:Instructor|Professor|Teacher|Faculty|Adviser|Prof\.?)\s*[:\-]\s*([^\n|•]{3,60})",
    re.IGNORECASE,
)

FILE_LINK_SELECTOR = (
    'a[href*="/uploads/"], a[href*="/storage/"], a[href*="/file/"], a[download], '
    'a[href$=".pdf"], a[href$=".docx"], a[href$=".doc"], a[href$=".pptx"], '
    'a[href$=".xlsx"], a[href$=".zip"], a[href$=".png"], a[href$=".jpg"]'
)


class FriendlyError(Exception):
    """User-safe message shown in Discord or console."""


def load_seen_ids() -> set[str]:
    if STATE_FILE.exists():
        raw = STATE_FILE.read_text(encoding="utf-8").strip()
        if not raw:
            return set()
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                return set(str(x) for x in data)
        except json.JSONDecodeError:
            print(f"Warning: {STATE_FILE.name} was corrupted; starting with an empty seen set.")
    return set()


def save_seen_ids(seen_ids: set[str]) -> None:
    STATE_FILE.write_text(json.dumps(sorted(seen_ids), indent=2), encoding="utf-8")


def save_cached_tasks(items: list[dict]) -> None:
    CACHE_FILE.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")


def load_cached_tasks() -> list[dict]:
    if not CACHE_FILE.exists():
        return []
    raw = CACHE_FILE.read_text(encoding="utf-8").strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return data
    except json.JSONDecodeError:
        print(f"Warning: {CACHE_FILE.name} was corrupted; returning empty list.")
    return []


def save_professors(profs: dict[str, str]) -> None:
    PROFESSORS_FILE.write_text(json.dumps(profs, indent=2, ensure_ascii=False), encoding="utf-8")


def load_professors() -> dict[str, str]:
    if PROFESSORS_FILE.exists():
        try:
            data = json.loads(PROFESSORS_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def save_schedule(entries: list[dict[str, str]]) -> None:
    SCHEDULE_FILE.write_text(json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")


def load_schedule() -> list[dict[str, str]]:
    if not SCHEDULE_FILE.exists():
        return []
    raw = SCHEDULE_FILE.read_text(encoding="utf-8").strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        print(f"Warning: {SCHEDULE_FILE.name} was corrupted; returning empty list.")
    return []


def _parse_slot_minutes(hhmm: str) -> int:
    hour, minute = map(int, hhmm.split(":"))
    if 1 <= hour <= 6:
        hour += 12
    return hour * 60 + minute


def clean_multiline_text(raw: str, max_len: int = 4000) -> str:
    lines = [" ".join(line.split()) for line in raw.splitlines()]
    lines = [line for line in lines if line]
    joined = "\n".join(lines).strip()
    if len(joined) > max_len:
        return joined[: max_len - 3].rstrip() + "..."
    return joined


def is_shareable_link(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    if not parsed.netloc.endswith("ilearnu.lu.edu.ph"):
        return True
    return bool(
        re.search(
            r"/(uploads|storage|files?)/|\.(pdf|docx?|pptx?|xlsx?|zip|png|jpe?g)$",
            parsed.path,
            re.I,
        )
    )


def merge_links(*groups: list[str]) -> list[str]:
    links: list[str] = []
    for group in groups:
        for url in group:
            url = url.rstrip(".,;:!?])}")
            if url.endswith(")") and url.count("(") < url.count(")"):
                url = url.rstrip(")")
            if url not in links and is_shareable_link(url):
                links.append(url)
    return links


async def collect_links(locator) -> list[str]:
    try:
        hrefs = await locator.evaluate(
            """e => {
                const found = [e.closest('a[href]'), ...e.querySelectorAll('a[href]')]
                    .filter(Boolean).map(a => a.href);
                e.querySelectorAll('iframe[src]').forEach(f => found.push(f.src));
                return found;
            }"""
        )
    except Exception:
        return []
    return merge_links(hrefs)


async def read_post_page(page) -> str:
    try:
        await page.locator(".sp-content-text, .sp-page, div.col-md-9").first.wait_for(timeout=15000)
    except Exception:
        pass

    parts: list[str] = []
    content = page.locator(".sp-content-text")
    n = await content.count()
    if n > 0:
        texts = [(await content.nth(i).inner_text()).strip() for i in range(n)]
        body = "\n".join(t for t in texts if t)
        if len(body) >= 2 and body[0] == body[-1] == '"':
            body = body[1:-1].strip()
        parts.append(body)

        info = page.locator(".sp-info-table").first
        if await info.count() > 0:
            rows = info.locator("tr")
            lines = []
            for i in range(await rows.count()):
                cells = rows.nth(i).locator("th, td")
                vals = [" ".join((await cells.nth(j).inner_text()).split()) for j in range(await cells.count())]
                vals = [v for v in vals if v]
                if vals:
                    lines.append(": ".join(vals) if len(vals) == 2 else " | ".join(vals))
            if lines:
                parts.append("\n".join(lines))
        scope = page.locator(".sp-page").first
        if await scope.count() == 0:
            scope = page.locator("body")
    else:
        await page.evaluate("() => document.querySelectorAll('.subject-hero').forEach(e => e.remove())")
        scope = page.locator("div.col-md-9, main").first
        if await scope.count() == 0:
            scope = page.locator("body")
        parts.append((await scope.inner_text()).strip())

    full_text = clean_multiline_text("\n".join(parts), max_len=3800)

    attachments: list[str] = []
    file_links = scope.locator(FILE_LINK_SELECTOR)
    for i in range(await file_links.count()):
        fl = file_links.nth(i)
        f_name = " ".join((await fl.inner_text()).split()).strip()
        f_href = (await fl.get_attribute("href") or "").strip()
        if f_href:
            full_f_url = urljoin(BASE_URL, f_href)
            label = f"{f_name} ({full_f_url})" if f_name else full_f_url
            if label not in attachments and full_f_url not in full_text:
                attachments.append(label)
    if attachments:
        full_text += "\nAttachments: " + ", ".join(attachments)

    link_scope = page.locator("#nav-detail").first
    if await link_scope.count() == 0:
        link_scope = page.locator(".sp-page, div.col-md-9, main").first
    if await link_scope.count() > 0:
        hidden = [u for u in await collect_links(link_scope) if u not in full_text]
        if hidden:
            full_text += "\nLinks:\n" + "\n".join(hidden)
    return full_text


async def extract_full_post_details(context, post_url: str, fallback_text: str) -> tuple[str, str]:
    detail_page = await context.new_page()
    try:
        await detail_page.goto(post_url, wait_until="domcontentloaded", timeout=35000)
        full_text = await read_post_page(detail_page)
        best_text = full_text if len(full_text) >= len(fallback_text) else fallback_text
        return best_text, full_text
    except Exception as e:
        print(f"Warning: could not fetch full post details from {post_url}: {e}")
        return fallback_text, fallback_text
    finally:
        await detail_page.close()


async def find_post_url_in_card(el) -> str:
    try:
        blob = await el.evaluate(
            """e => {
                const a = e.closest('a[href]');
                return (a ? a.getAttribute('href') : '') + ' ' + e.outerHTML;
            }"""
        )
    except Exception:
        return ""
    urls = {urljoin(BASE_URL, m.group(0)) for m in POST_URL_PATTERN.finditer(blob)}
    return urls.pop() if len(urls) == 1 else ""


async def extract_professor(page) -> str:
    name_loc = page.locator(".subject-hero .instructor-name, .instructor-name").first
    try:
        if await name_loc.count() > 0:
            name = " ".join((await name_loc.inner_text()).split()).strip()
            if name:
                return name
    except Exception:
        pass

    for sel in (".subject-hero", '[class*="instructor"]', '[class*="teacher"]', "body"):
        loc = page.locator(sel).first
        try:
            if await loc.count() == 0:
                continue
            match = PROFESSOR_PATTERN.search(await loc.inner_text())
            if match:
                return " ".join(match.group(1).split()).strip()
        except Exception:
            continue
    return ""


async def _collect_class_links(page) -> list[tuple[str, str]]:
    classes_to_visit: list[tuple[str, str]] = []
    seen_urls: set[str] = set()

    # Always make sure we are on /student (or try /student if no class links are visible)
    if page.url.rstrip("/") != STUDENT_HOME_URL.rstrip("/"):
        await page.goto(STUDENT_HOME_URL, wait_until="domcontentloaded", timeout=45000)

    try:
        await page.wait_for_load_state("networkidle", timeout=8000)
    except Exception:
        pass

    try:
        await page.locator('a[href*="/student/class/"]').first.wait_for(state="attached", timeout=12000)
    except Exception:
        pass

    # Query across main frame and any child frames
    frames = [page.main_frame] + [f for f in page.frames if f != page.main_frame]
    for frame in frames:
        try:
            anchors = await frame.evaluate(
                """() => Array.from(document.querySelectorAll('a[href]')).map(a => ({
                    href: (a.getAttribute('href') || '').trim(),
                    text: (a.innerText || a.textContent || '').trim(),
                    parentTitle: (a.parentElement && a.parentElement.getAttribute('title')) || ''
                }))"""
            )
        except Exception:
            continue

        for item in anchors:
            href = item["href"]
            if not href or "/student/class/" not in href:
                continue
            # Match /student/class/<digits> (with optional trailing slash or query)
            if not re.search(r"/student/class/\d+/?(?:[?#].*)?$", href):
                continue
            full_url = urljoin(BASE_URL, href.split("?")[0].split("#")[0])
            if full_url in seen_urls:
                continue
            seen_urls.add(full_url)

            raw_label = " ".join(item["text"].split()).strip()
            parent_title = item["parentTitle"].strip()
            subject_name = (
                f"{raw_label} ({parent_title})"
                if parent_title
                else (raw_label or full_url)
            )
            classes_to_visit.append((subject_name, full_url))

    if not classes_to_visit:
        print(f"Debug: on URL '{page.url}' (title: '{await page.title()}')")
        try:
            sample_hrefs = await page.evaluate(
                """() => Array.from(document.querySelectorAll('a[href]'))
                    .map(a => a.getAttribute('href') || '')
                    .filter(h => h.includes('class') || h.includes('student'))
                    .slice(0, 15)"""
            )
            print(f"Debug: matching sample hrefs: {sample_hrefs}")
        except Exception:
            pass

    return classes_to_visit


async def scrape_subject_pages(page, context) -> tuple[list[dict], dict[str, str]]:
    found: list[dict] = []
    classes_to_visit = await _collect_class_links(page)
    print(f"Found {len(classes_to_visit)} class link(s).")

    date_pattern = re.compile(
        r"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}(?:,\s*\d{4})?(?:\s+at\s+\d{1,2}:\d{2}\s*(?:AM|PM|am|pm))?)",
        re.IGNORECASE,
    )
    deadline_pattern = re.compile(
        r"(?:due|deadline|until|closes?|submit\s+by)[:\s-]+([^\n|•]+)",
        re.IGNORECASE,
    )

    visited_detail_urls: set[str] = set()
    professors: dict[str, str] = {}

    for subject_name, class_url in classes_to_visit:
        try:
            await page.goto(class_url, wait_until="domcontentloaded", timeout=45000)
        except Exception as e:
            print(f"Warning: failed to load {subject_name} ({class_url}): {e}")
            continue

        main_col = page.locator("div.col-md-9").first
        scope = main_col if await main_col.count() > 0 else page.locator("body")
        scope_text = " ".join((await scope.inner_text()).split()).lower()

        professor = await extract_professor(page)
        if professor:
            professors[subject_name] = professor

        if "there are no posts to display at the moment" in scope_text:
            continue

        # On iLearnU class pages (see tip.html), posts/announcements/virtual classes sit inside
        # div.card inside div.col-md-9 (excluding .subject-hero and the right-hand schedule card).
        cards = scope.locator(":scope > a > div.card, :scope > div.card")
        if await cards.count() == 0:
            cards = scope.locator('.card:not(.subject-hero)')

        seen_texts: set[str] = set()
        for idx in range(await cards.count()):
            el = cards.nth(idx)
            cls_attr = (await el.get_attribute("class") or "").lower()
            if "subject-hero" in cls_attr:
                continue

            raw_text = (await el.inner_text()).strip()
            clean_text = " ".join(raw_text.split())
            if not clean_text or len(clean_text) < 8:
                continue
            if clean_text in seen_texts:
                continue
            seen_texts.add(clean_text)

            # Skip right-side daily widget card ("Quiz / Examination / Virtual Class")
            if "quiz" in clean_text.lower() and "examination" in clean_text.lower() and "virtual class" in clean_text.lower():
                continue

            wrapping_a = el.locator("xpath=ancestor::a[@href][1]").first
            post_href = ""
            if await wrapping_a.count() > 0:
                href_val = (await wrapping_a.get_attribute("href") or "").strip()
                if href_val and not href_val.startswith("#") and "javascript" not in href_val:
                    post_href = href_val

            if not post_href:
                inner_a = el.locator("a[href]").first
                if await inner_a.count() > 0:
                    href_val = (await inner_a.get_attribute("href") or "").strip()
                    if href_val and not href_val.startswith("#") and "javascript" not in href_val:
                        post_href = href_val

            if not post_href:
                post_href = await find_post_url_in_card(el)

            is_task = bool(
                TASK_KEYWORD_PATTERN.search(cls_attr)
                or TASK_KEYWORD_PATTERN.search(clean_text)
            )
            is_announcement = "announcement" in cls_attr or "announce" in clean_text.lower() or bool(post_href) or "card" in cls_attr
            if not is_task and not is_announcement:
                continue

            item_type = "task" if is_task else "announcement"

            lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
            heading_loc = el.locator("h1, h2, h3, h4, h5, h6, .card-title, strong, b").first
            if await heading_loc.count() > 0:
                title = " ".join((await heading_loc.inner_text()).split()).strip()
            else:
                title = lines[0] if lines else clean_text[:100]
            if len(title) > 140:
                title = title[:137] + "..."

            body_lines = [ln for ln in lines if ln != title]
            card_body_text = clean_multiline_text("\n".join(body_lines)) if body_lines else clean_multiline_text(raw_text)

            card_links = await collect_links(el)
            item_url = urljoin(BASE_URL, post_href) if post_href else class_url

            # If the card links to a /student/class/<id>/post/<id> page, fetch the full post text
            if post_href and "/post/" in item_url and item_url not in visited_detail_urls:
                visited_detail_urls.add(item_url)
                description, detail_raw = await extract_full_post_details(
                    context, item_url, card_body_text or "None"
                )
                full_search_text = f"{clean_text}\n{detail_raw}"
            else:
                description = card_body_text or "None"
                full_search_text = clean_text

            posted_match = re.search(r"Posted\s+([^\n]+)", full_search_text, re.IGNORECASE)
            if posted_match:
                date_uploaded = posted_match.group(1).strip()[:80]
            else:
                date_match = date_pattern.search(full_search_text)
                date_uploaded = date_match.group(1).strip() if date_match else "N/A"

            deadline_match = deadline_pattern.search(full_search_text)
            deadline = deadline_match.group(1).strip()[:120] if deadline_match else "None"

            links = merge_links(
                card_links,
                URL_PATTERN.findall(f"{description}\n{full_search_text}"),
            )

            unique_id = f"{item_type}|{class_url}|{subject_name}|{title}|{date_uploaded}"
            found.append(
                {
                    "id": unique_id,
                    "type": item_type,
                    "task_name": title,
                    "date_uploaded": date_uploaded,
                    "deadline": deadline,
                    "subject": subject_name,
                    "professor": professor,
                    "description": description,
                    "url": item_url,
                    "links": links,
                }
            )

    print(f"Scraped {len(found)} total item(s) across {len(classes_to_visit)} subject(s).")
    return found, professors


async def scrape_schedule(page) -> list[dict[str, str]]:
    if page.url.rstrip("/") != SCHEDULE_URL.rstrip("/"):
        await page.goto(SCHEDULE_URL, wait_until="domcontentloaded", timeout=45000)

    table = page.locator("table.sched-table").first
    await table.wait_for(state="visible", timeout=15000)

    headers = [
        " ".join((await th.inner_text()).split()).strip()
        for th in await table.locator("thead th").all()
    ]
    day_headers = headers[1:] if len(headers) > 1 else DAYS_OF_WEEK

    rows = table.locator("tbody tr")
    active_spans: dict[int, int] = {}
    parsed_slots: list[dict] = []

    for r_idx in range(await rows.count()):
        row = rows.nth(r_idx)
        time_label = " ".join((await row.locator("th").first.inner_text()).split()).strip()
        m = TIME_SLOT_PATTERN.match(time_label)
        if not m:
            continue
        start_str, end_str = m.group(1), m.group(2)
        start_min = _parse_slot_minutes(start_str)
        end_min = _parse_slot_minutes(end_str)

        next_spans: dict[int, int] = {}
        for col, rem in active_spans.items():
            if rem > 1:
                next_spans[col] = rem - 1
        active_spans = next_spans

        col_cursor = 0
        cells = row.locator("td")
        for c_idx in range(await cells.count()):
            while col_cursor in active_spans:
                col_cursor += 1

            td = cells.nth(c_idx)
            rowspan_raw = await td.get_attribute("rowspan")
            rowspan = int(rowspan_raw) if rowspan_raw and rowspan_raw.isdigit() else 1

            inner = td.locator(".sched-class-inner").first
            if await inner.count() > 0:
                subject = (
                    " ".join((await inner.locator("b").first.inner_text()).split()).strip()
                    if await inner.locator("b").count() > 0
                    else ""
                )
                small = inner.locator("small").first
                professor = ""
                room = ""
                if await small.count() > 0:
                    prof_loc = small.locator("i").first
                    if await prof_loc.count() > 0:
                        professor = " ".join((await prof_loc.inner_text()).split()).strip()
                    lines = [
                        " ".join(ln.split()).strip()
                        for ln in (await small.inner_text()).splitlines()
                        if ln.strip()
                    ]
                    if professor and lines and lines[0] == professor:
                        lines = lines[1:]
                    room = " / ".join(lines)

                day = day_headers[col_cursor] if col_cursor < len(day_headers) else f"Col{col_cursor}"
                parsed_slots.append(
                    {
                        "day": day,
                        "subject": subject,
                        "professor": professor,
                        "room": room,
                        "start_min": start_min,
                        "end_min": end_min,
                        "start_time": start_str,
                        "end_time": end_str,
                    }
                )

            if rowspan > 1:
                active_spans[col_cursor] = rowspan - 1
            col_cursor += 1

    merged: list[dict] = []
    for slot in sorted(parsed_slots, key=lambda s: (s["day"], s["start_min"])):
        if (
            merged
            and merged[-1]["day"] == slot["day"]
            and merged[-1]["subject"] == slot["subject"]
            and merged[-1]["professor"] == slot["professor"]
            and merged[-1]["room"] == slot["room"]
            and merged[-1]["_end_min"] == slot["start_min"]
        ):
            merged[-1]["_end_min"] = slot["end_min"]
            merged[-1]["end_time"] = slot["end_time"]
        else:
            merged.append({**slot, "_end_min": slot["end_min"]})

    schedule = [
        {
            "day": item["day"],
            "time": f"{item['start_time']}-{item['end_time']}",
            "subject": item["subject"],
            "professor": item["professor"],
            "room": item["room"],
        }
        for item in merged
    ]
    print(f"Scraped {len(schedule)} schedule slot(s).")
    return schedule


async def _ensure_logged_in(page, failed_responses: list[str]) -> None:
    if not STUDENT_ID or not PASSWORD:
        raise FriendlyError(
            "Your iLearnU Student ID or Password is missing. Open `.env` and fill in `ILEARNU_ID` and `ILEARNU_PASS`."
        )

    try:
        await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=45000)
    except Exception:
        raise FriendlyError(
            "Could not open iLearnU. Check your internet connection or see if iLearnU is down."
        )

    if "/student" in page.url and "/login" not in page.url:
        return

    try:
        await page.wait_for_function(
            "() => (document.querySelector('#browser_id')?.value?.trim().length ?? 0) > 0",
            timeout=10000,
        )
        await page.wait_for_timeout(300)
    except Exception:
        pass

    student_input = page.locator("#StudentNo, input[name='StudentNo'], input[name='student_no']").first
    await student_input.wait_for(state="visible", timeout=20000)
    await student_input.click()
    await student_input.fill(STUDENT_ID)
    if (await student_input.input_value()).strip() != STUDENT_ID:
        await student_input.press_sequentially(STUDENT_ID, delay=40)

    pass_input = page.locator('#login_form input[type="password"], input[type="password"]').first
    await pass_input.click()
    await pass_input.fill(PASSWORD)

    submit_btn = page.locator(
        '#login_form button[type="submit"], #login_form button:has-text("LOGIN"), '
        'button[type="submit"], input[type="submit"]'
    ).first

    async with page.expect_navigation(wait_until="domcontentloaded", timeout=25000):
        await submit_btn.click()

    try:
        await page.wait_for_url("**/student**", wait_until="domcontentloaded", timeout=10000)
    except Exception:
        pass

    if "/student" not in page.url:
        popup_text = ""
        popup = page.locator(
            ".swal2-popup, .sweet-alert, .alert, .invalid-feedback, .error, [role='alert']"
        ).first
        if await popup.count() > 0:
            popup_text = " ".join((await popup.inner_text()).split()).strip()

        try:
            await page.screenshot(path=DEBUG_SCREENSHOT, full_page=True)
            DEBUG_HTML.write_text(await page.content(), encoding="utf-8")
        except Exception as dbg_err:
            print(f"Debug capture error: {dbg_err}")

        net_summary = "; ".join(failed_responses[:5]) if failed_responses else "none"
        raise RuntimeError(
            f"Post-login navigation failed. Current URL: {page.url} | "
            f"Alert/Feedback: {popup_text or 'none'} | "
            f"HTTP >=400: {net_summary} | "
            f"Saved debug to {DEBUG_SCREENSHOT.name} & {DEBUG_HTML.name}"
        )


async def scrape_tasks(*, persist_cache: bool = True) -> list[dict]:
    if not PASSWORD:
        raise FriendlyError("`ILEARNU_PASS` is missing from `.env`.")

    failed_responses: list[str] = []
    subject_items: list[dict] = []
    professors: dict[str, str] = {}
    schedule: list[dict[str, str]] = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=HEADLESS,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            )
        )
        page = await context.new_page()

        def on_response(response):
            if response.status >= 400:
                failed_responses.append(f"{response.status} {response.url}")

        page.on("response", on_response)

        try:
            await _ensure_logged_in(page, failed_responses)
            subject_items, professors = await scrape_subject_pages(page, context)
            try:
                schedule = await scrape_schedule(page)
            except Exception as e:
                print(f"Warning: failed to scrape schedule: {e}")
        finally:
            await browser.close()

    for slot in schedule:
        subj = slot.get("subject", "").strip()
        prof = slot.get("professor", "").strip()
        if not subj or not prof:
            continue
        matched_key = next((k for k in professors if subj.lower() in k.lower()), None)
        if matched_key:
            if not professors[matched_key]:
                professors[matched_key] = prof
        elif subj not in professors:
            professors[subj] = prof

    for item in subject_items:
        if not item.get("professor"):
            subj = item.get("subject", "")
            for k, v in professors.items():
                if v and (k.lower() in subj.lower() or subj.lower() in k.lower()):
                    item["professor"] = v
                    break

    deduped: dict[str, dict] = {}
    for item in subject_items:
        deduped[item["id"]] = item

    result = list(deduped.values())
    if persist_cache:
        if result:
            save_cached_tasks(result)
        if professors:
            save_professors(professors)
        if schedule:
            save_schedule(schedule)
    return result


if __name__ == "__main__":
    try:
        results = asyncio.run(scrape_tasks(persist_cache=True))
        print(f"Found {len(results)} item(s).")
        for t in results:
            print(f"- [{t['subject']}] {t['task_name']} (Deadline: {t['deadline']})")
    except FriendlyError as err:
        print(f"Setup issue: {err}")
    except Exception as err:
        print(f"Something went wrong while checking iLearnU: {err}")
