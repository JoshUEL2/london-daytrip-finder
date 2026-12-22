"""Parallel headless Firefox Skyscanner day-trip scanner.

Launches N headless Firefox browser contexts that share a coordinated asyncio task queue
and deduplicated visited sets so workers never overlap on the same dates, countries, or cities.

Pipeline per date in the target month:
  1. Everywhere scan: /transport/flights-from/lond/{YYMMDD}/{YYMMDD}/?preferdirects=true
     -> Filters European countries with prices <= max_price.
  2. Country deep dive: extracts cities with prices <= max_price.
  3. City flight deep dive: extracts direct outbound/return times, airports, and prices,
     validating >= 6 hours on the ground via common.evaluate_day_trip().

Note: Skyscanner uses PerimeterX / HUMAN anti-bot protection. This script does NOT attempt
to solve or bypass CAPTCHAs or human-verification challenges. If a challenge page is
detected, workers stop gracefully and save any results collected so far.

Usage:
    python -m daytrip_finder.skyscanner_daytrip_scanner --month 2027-01 --workers 2 --max-price 50
"""

from __future__ import annotations

import argparse
import asyncio
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urljoin

from playwright.async_api import Browser, BrowserContext, Page, TimeoutError as PlaywrightTimeout, async_playwright

from daytrip_finder.common import (
    DayTripOption,
    build_date_range,
    evaluate_day_trip,
    is_european_country,
    print_results_table,
    save_results,
)

BASE_URL = "https://www.skyscanner.net"
PRICE_RE = re.compile(r"£\s*(\d+(?:\.\d{1,2})?)")
TIME_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
IATA_RE = re.compile(r"\b([A-Z]{3})\b")

ANTI_BOT_MARKERS = (
    "px-captcha",
    "press & hold",
    "press and hold",
    "verify you are human",
    "are you a human",
    "captcha",
    "access denied",
)


@dataclass(frozen=True)
class ScanTask:
    stage: Literal["everywhere", "country", "city"]
    date_iso: str
    yymmdd: str
    url: str
    country: str = ""
    city: str = ""


class Coordinator:
    """Thread-safe / async-safe coordinator so Firefox workers never duplicate work."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[ScanTask] = asyncio.Queue()
        self._lock = asyncio.Lock()
        self.claimed_keys: set[tuple[str, str, str]] = set()
        self.results: list[DayTripOption] = []
        self.blocked = asyncio.Event()
        self.block_reason: str = ""

    async def enqueue_unique(self, task: ScanTask) -> bool:
        """Add task to the shared queue only if no worker has claimed it yet."""
        key = (task.stage, task.date_iso, task.url)
        async with self._lock:
            if key in self.claimed_keys:
                return False
            self.claimed_keys.add(key)
        await self.queue.put(task)
        return True

    async def add_result(self, option: DayTripOption) -> None:
        async with self._lock:
            self.results.append(option)

    def mark_blocked(self, reason: str) -> None:
        if not self.blocked.is_set():
            self.block_reason = reason
            self.blocked.set()


def parse_price_gbp(text: str) -> float | None:
    m = PRICE_RE.search(text.replace(",", ""))
    return float(m.group(1)) if m else None


async def is_anti_bot_page(page: Page) -> bool:
    """Detect whether Skyscanner served a human-verification / CAPTCHA gate."""
    try:
        title = (await page.title()).lower()
        body_text = (await page.locator("body").inner_text(timeout=3000)).lower()
        combined = f"{title}\n{body_text[:2000]}"
        return any(marker in combined for marker in ANTI_BOT_MARKERS)
    except Exception:
        return False


async def dismiss_cookie_banner(page: Page) -> None:
    """Dismiss Skyscanner's cookie consent dialog if present."""
    for selector in ("#acceptCookieButton", "button:has-text('Accept all')", "button:has-text('OK')"):
        try:
            btn = page.locator(selector).first
            if await btn.is_visible(timeout=1500):
                await btn.click(timeout=1500)
                return
        except Exception:
            continue


async def extract_browse_cards(page: Page) -> list[tuple[str, float, str]]:
    """Extract (label, price_gbp, href) pairs from Skyscanner Everywhere / Country browse cards."""
    cards = page.locator("a[href*='/transport/flights']")
    count = await cards.count()
    items: list[tuple[str, float, str]] = []
    seen_hrefs: set[str] = set()

    for idx in range(count):
        el = cards.nth(idx)
        try:
            href = await el.get_attribute("href")
            if not href or href in seen_hrefs:
                continue
            text = (await el.inner_text(timeout=1000)).strip()
            price = parse_price_gbp(text)
            if price is None:
                continue
            # First non-empty line without £ is typically the country or city name.
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            label = next((ln for ln in lines if "£" not in ln and not ln.lower().startswith("from")), "")
            if not label:
                continue
            seen_hrefs.add(href)
            items.append((label, price, urljoin(BASE_URL, href)))
        except Exception:
            continue

    return items


async def extract_city_flights(
    page: Page,
    task: ScanTask,
    max_price: float,
    min_ground_hours: float,
) -> list[DayTripOption]:
    """Extract direct same-day round-trip flight itineraries from a Skyscanner city results page."""
    found: list[DayTripOption] = []
    # Wait briefly for itinerary cards to settle.
    try:
        await page.wait_for_selector("[class*='EcoTicket'], [data-testid='itinerary']", timeout=12000)
    except PlaywrightTimeout:
        return found

    cards = page.locator("[data-testid='itinerary'], [class*='BpkTicket_bpk-ticket']")
    count = min(await cards.count(), 25)
    base_date = datetime.strptime(task.date_iso, "%Y-%m-%d").date()

    for idx in range(count):
        try:
            text = await cards.nth(idx).inner_text(timeout=1500)
        except Exception:
            continue

        # Skip multi-stop itineraries.
        lower = text.lower()
        if "1 stop" in lower or "2 stops" in lower or "stops" in lower:
            continue

        price = parse_price_gbp(text)
        if price is None or price > max_price:
            continue

        times = [f"{h.zfill(2)}:{m}" for h, m in TIME_RE.findall(text)]
        iatas = IATA_RE.findall(text)
        if len(times) < 4 or len(iatas) < 4:
            continue

        # Typical card order: out_dep, out_arr, in_dep, in_arr
        out_dep_t = datetime.combine(base_date, datetime.strptime(times[0], "%H:%M").time())
        out_arr_t = datetime.combine(base_date, datetime.strptime(times[1], "%H:%M").time())
        in_dep_t = datetime.combine(base_date, datetime.strptime(times[2], "%H:%M").time())
        in_arr_t = datetime.combine(base_date, datetime.strptime(times[3], "%H:%M").time())

        # Note: Skyscanner displays total return price on the card; split 50/50 for schema parity.
        half_price = round(price / 2.0, 2)
        option = evaluate_day_trip(
            date=task.date_iso,
            country=task.country,
            city=task.city,
            dest_airport=iatas[1],
            dest_airport_name=task.city,
            outbound_origin=iatas[0],
            outbound_depart_dt=out_dep_t,
            outbound_arrive_dt=out_arr_t,
            outbound_price=half_price,
            inbound_dest=iatas[3],
            inbound_depart_dt=in_dep_t,
            inbound_arrive_dt=in_arr_t,
            inbound_price=round(price - half_price, 2),
            source="Skyscanner (Firefox)",
            max_price=max_price,
            min_ground_hours=min_ground_hours,
            booking_url=task.url,
        )
        if option is not None:
            found.append(option)

    return found


async def worker_loop(
    worker_id: int,
    browser: Browser,
    coordinator: Coordinator,
    max_price: float,
    min_ground_hours: float,
    request_delay: float,
) -> None:
    """Single headless Firefox worker pulling non-overlapping tasks from Coordinator."""
    context: BrowserContext = await browser.new_context(
        locale="en-GB",
        timezone_id="Europe/London",
        viewport={"width": 1366, "height": 900},
    )
    page = await context.new_page()
    cookies_handled = False

    try:
        while not coordinator.blocked.is_set():
            try:
                task = await asyncio.wait_for(coordinator.queue.get(), timeout=2.0)
            except asyncio.TimeoutError:
                if coordinator.queue.empty():
                    break
                continue

            try:
                if coordinator.blocked.is_set():
                    continue

                print(f"[Worker {worker_id}] {task.stage.upper():<10} | {task.date_iso} | {task.country or 'Everywhere'} {task.city}")
                await page.goto(task.url, wait_until="domcontentloaded", timeout=25000)

                if not cookies_handled:
                    await dismiss_cookie_banner(page)
                    cookies_handled = True

                await page.wait_for_timeout(1500)
                if await is_anti_bot_page(page):
                    coordinator.mark_blocked(
                        f"Worker {worker_id} encountered Skyscanner human-verification / anti-bot page at {task.url}"
                    )
                    continue

                if task.stage == "everywhere":
                    cards = await extract_browse_cards(page)
                    for country_name, price, href in cards:
                        if price <= max_price and is_european_country(country_name=country_name):
                            await coordinator.enqueue_unique(
                                ScanTask(
                                    stage="country",
                                    date_iso=task.date_iso,
                                    yymmdd=task.yymmdd,
                                    url=href,
                                    country=country_name,
                                )
                            )

                elif task.stage == "country":
                    cards = await extract_browse_cards(page)
                    for city_name, price, href in cards:
                        if price <= max_price:
                            # Ensure direct flights filter is kept on city deep-dive URL.
                            sep = "&" if "?" in href else "?"
                            city_url = href if "preferdirects=" in href else f"{href}{sep}preferdirects=true"
                            await coordinator.enqueue_unique(
                                ScanTask(
                                    stage="city",
                                    date_iso=task.date_iso,
                                    yymmdd=task.yymmdd,
                                    url=city_url,
                                    country=task.country,
                                    city=city_name,
                                )
                            )

                elif task.stage == "city":
                    matches = await extract_city_flights(page, task, max_price, min_ground_hours)
                    for m in matches:
                        await coordinator.add_result(m)

                if request_delay > 0:
                    await asyncio.sleep(request_delay)

            except PlaywrightTimeout:
                print(f"[Worker {worker_id}] Timeout on {task.url}")
            except Exception as exc:
                print(f"[Worker {worker_id}] Error on {task.url}: {exc}")
            finally:
                coordinator.queue.task_done()
    finally:
        await context.close()


async def run_skyscanner_scan(
    dates: list[date],
    *,
    workers: int = 2,
    max_price: float = 50.0,
    min_ground_hours: float = 6.0,
    request_delay: float = 1.5,
) -> tuple[list[DayTripOption], str]:
    """Run coordinated headless Firefox workers across all target dates."""
    if not dates:
        return [], ""

    coordinator = Coordinator()
    for d in dates:
        yymmdd = d.strftime("%y%m%d")
        url = (
            f"{BASE_URL}/transport/flights-from/lond/{yymmdd}/{yymmdd}/"
            f"?adultsv2=1&cabinclass=economy&rtn=1&preferdirects=true"
        )
        await coordinator.enqueue_unique(
            ScanTask(stage="everywhere", date_iso=d.isoformat(), yymmdd=yymmdd, url=url)
        )

    async with async_playwright() as p:
        browser = await p.firefox.launch(headless=True)
        worker_tasks = [
            asyncio.create_task(
                worker_loop(i + 1, browser, coordinator, max_price, min_ground_hours, request_delay)
            )
            for i in range(workers)
        ]
        await asyncio.gather(*worker_tasks)
        await browser.close()

    return coordinator.results, coordinator.block_reason


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Coordinated headless Firefox Skyscanner day-trip scanner.")
    parser.add_argument("--month", default=None, help="Optional target month in YYYY-MM format")
    parser.add_argument("--start-date", default=None, help="Start date YYYY-MM-DD (default: tomorrow)")
    parser.add_argument("--days", type=int, default=30, help="Number of days to scan if --month is omitted (default: 30)")
    parser.add_argument("--workers", type=int, default=2, help="Concurrent headless Firefox contexts (default: 2)")
    parser.add_argument("--max-price", type=float, default=50.0, help="Max total return price in GBP (default: 50)")
    parser.add_argument("--min-hours", type=float, default=6.0, help="Minimum hours on the ground (default: 6)")
    parser.add_argument("--delay", type=float, default=1.5, help="Delay between requests per worker in seconds")
    parser.add_argument("--out-dir", type=Path, default=Path("daytrip_results"), help="Output directory")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    dates = build_date_range(month_str=args.month, start_date_str=args.start_date, days=args.days)
    label = args.month or f"{dates[0].isoformat()}_to_{dates[-1].isoformat()}" if dates else "empty"

    results, block_reason = asyncio.run(
        run_skyscanner_scan(
            dates,
            workers=args.workers,
            max_price=args.max_price,
            min_ground_hours=args.min_hours,
            request_delay=args.delay,
        )
    )
    if block_reason:
        print(f"\n[STOPPED] {block_reason}")
        print("Skyscanner anti-bot verification was triggered; saving any results gathered before the block.")

    print_results_table(results)
    json_path, csv_path = save_results(results, args.out_dir, f"skyscanner_{label}")
    print(f"\nSaved JSON: {json_path}")
    print(f"Saved CSV:  {csv_path}")


if __name__ == "__main__":
    main()
