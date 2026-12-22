# London Day-Trip Finder

Find cheap same-day return flights from London (`STN`, `LGW`, `LTN`, `SEN`) across Europe, Great Britain (Scotland & Northern Ireland), the Canary Islands, and nearby short-haul destinations (Morocco, Tunisia, Egypt, Jordan, Israel).

**Live web app:** https://joshuel2.github.io/london-daytrip-finder/

## What is in this repo

- **`docs/`** — Responsive, mobile-friendly static web app hosted on GitHub Pages. Loads a pre-scanned 30-day snapshot immediately and also supports running live Ryanair searches directly in the browser.
- **`scripts/generate_web_data.py`** — Generates `docs/data/trips.json` (30 days starting tomorrow, up to £80 return, ≥4h ground time) so the web app opens with results straight away.
- **`.github/workflows/refresh-data.yml`** — GitHub Actions workflow that refreshes `docs/data/trips.json` every 6 hours and commits changes automatically (also runnable manually via *workflow_dispatch*).
- **`daytrip_finder/carrier_daytrip_scanner.py`** — Fast async Python CLI scanner combining Ryanair (`farfnd/v4/oneWayFares`) and Wizz Air (`asset/map` + `search/timetable`), including mixed-carrier pairings (e.g. Ryanair out, Wizz Air back) and optional Amadeus Self-Service support (`--amadeus`).
- **`daytrip_finder/gui_app.py`** — Local Tkinter desktop GUI with live GB toggle, max airport-to-city-centre distance filter, price slider, sorting, and CSV/JSON export.
- **`daytrip_finder/skyscanner_daytrip_scanner.py`** — Optional coordinated headless Firefox (Playwright) Skyscanner scanner for checking carriers without public JSON APIs (such as easyJet). Stops gracefully if a human-verification page is served.

## How the web app works

### 1. Pre-scanned snapshot (instant load)
Every 6 hours, GitHub Actions runs `scripts/generate_web_data.py`, which scans the next 30 days (starting from tomorrow) across London airports:

- **Stage 1 (Outbound):** Queries morning/early-afternoon departures (`05:00–13:30`) from `STN`, `LGW`, `LTN`, and `SEN` on Ryanair, and queries Wizz Air's daily timetable for `LTN` and `LGW` routes across allowed countries.
- **Stage 2 (Return):** Deduplicates discovered `(date, destination)` pairs and fetches evening returns (`16:00–23:59`) back to any London airport (`STN`, `LGW`, `LTN`, `SEN`) within the remaining budget. Open-jaw London returns (e.g. out of `STN`, back into `LGW` or `LTN`) are allowed and clearly displayed per leg.
- **Stage 3 (Validation):** Pairs outbound and return legs — including cross-carrier combinations such as Ryanair + Wizz Air — enforcing the price cap and minimum ground time (`inbound_depart - outbound_arrive`).

Because Wizz Air's public `timetable` endpoint only returns daily prices without exact `HH:MM` departure/arrival times, any trip with a Wizz Air leg is tagged **Verify Wizz time**. Tick **Exact times only** in the web app to hide those and show only time-verified Ryanair options.

### 2. Custom live browser scan (Ryanair)
Because Ryanair's public `farfnd/v4/oneWayFares` endpoint allows cross-origin requests (`Access-Control-Allow-Origin: *`), the collapsible **Custom Live Browser Scan (Ryanair)** panel lets you query Ryanair directly from your phone or desktop browser for any custom start date, day count (1–45), price cap, or minimum ground time — no backend required.

### 3. Filters and day-trip checks
- **Include Great Britain (Scotland / NI):** Toggle `GB` destinations (Edinburgh, Glasgow, Belfast, etc.) on or off immediately. London airports are always excluded as destinations.
- **Max airport distance:** Uses a static lookup table of known distant secondary/budget airports (for example Paris Beauvais ~85 km, Frankfurt Hahn ~120 km, Barcelona Girona ~95 km, Brussels Charleroi ~55 km, Milan Bergamo ~50 km, Oslo Torp ~115 km, Stockholm Skavsta ~100 km) so you can filter out airports where transfers eat up your day.
- **Max price & min ground time:** Live client-side filtering without re-fetching.
- **Warnings:** Flags very early departures (`<06:00`), late London arrivals (`>=23:00`), distant airports, and unverified Wizz Air timetable legs.
- **Mobile & desktop layout:** Uses container queries so the sortable departure-board table automatically switches into stacked cards on narrow screens, adapts to light/dark OS themes, avoids hover-stickiness and iOS input zoom, and exports filtered rows to CSV.

### Covered regions
- Europe (excluding London as a destination)
- Great Britain (toggleable on/off)
- Canary Islands (`ES`), Madeira & Azores (`PT`)
- Nearby short-haul destinations: Morocco (`MA`), Tunisia (`TN`), Egypt (`EG`), Jordan (`JO`), Israel (`IL`)

## Running locally

### Install dependencies
```bash
python -m venv venv
# Windows PowerShell:
.\venv\Scripts\activate
# macOS / Linux:
source venv/bin/activate

pip install -r requirements.txt
```

### CLI scanner (Ryanair + Wizz Air)
```bash
# Default: 30 days starting tomorrow, max £50, min 6h on the ground
python -m daytrip_finder.carrier_daytrip_scanner

# Custom start date, Ryanair only (exact times verified), max £40
python -m daytrip_finder.carrier_daytrip_scanner --start-date 2027-01-10 --days 14 --max-price 40 --no-wizz

# Optional Amadeus Self-Service (full-service airlines; excludes Ryanair/easyJet/Wizz)
AMADEUS_CLIENT_ID=... AMADEUS_CLIENT_SECRET=... python -m daytrip_finder.carrier_daytrip_scanner --amadeus
```

### Desktop GUI
```bash
python -m daytrip_finder.gui_app
```

### Headless Firefox Skyscanner scanner (optional)
```bash
playwright install firefox
python -m daytrip_finder.skyscanner_daytrip_scanner --start-date 2027-01-10 --days 7 --workers 2 --max-price 50
```
Note: Skyscanner uses anti-bot verification. The scanner does not bypass CAPTCHAs; if a challenge page is detected, workers stop gracefully and save any results gathered so far.

### Serving the web app locally
```bash
python scripts/generate_web_data.py
python -m http.server 8765 --directory docs
# Open http://localhost:8765
```

## Notes
- Fares are indicative one-adult prices from public airline endpoints and change frequently.
- Luggage allowances are not included in base fares; verify baggage rules and flight times before booking.
- easyJet does not expose an unauthenticated JSON endpoint with flight times, so use the optional Skyscanner scanner if you want to check easyJet.
