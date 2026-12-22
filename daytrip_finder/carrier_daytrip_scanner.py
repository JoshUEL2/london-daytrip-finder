"""Fast, zero-signup multi-carrier API day-trip scanner (Ryanair + Wizz Air + mixed-carrier).

Searches from tomorrow (or --start-date / --month) across all London airports
(Ryanair: STN, LGW, LTN, SEN; Wizz Air: LTN, LGW) to all European destinations under a
GBP price cap, and mixes carriers (e.g. Ryanair out + Wizz Air back) when cheaper.

Usage:
    python -m daytrip_finder.carrier_daytrip_scanner
    python -m daytrip_finder.carrier_daytrip_scanner --start-date 2026-12-06 --days 30 --max-price 50
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

import httpx

from daytrip_finder.common import (
    LONDON_AIRPORTS,
    RYANAIR_LONDON_AIRPORTS,
    WIZZ_LONDON_AIRPORTS,
    DayTripOption,
    build_date_range,
    check_airport_proximity,
    evaluate_day_trip,
    get_airport_info,
    is_european_country,
    print_results_table,
    save_results,
)

RYANAIR_ONEWAY_URL = "https://www.ryanair.com/api/farfnd/v4/oneWayFares"
WIZZ_HOME_URL = "https://www.wizzair.com/en-gb"
DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
    "Accept": "application/json",
}


async def fetch_ryanair_json(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    params: dict[str, str | int],
    retries: int = 2,
) -> dict:
    """Fetch JSON from Ryanair fare-finder with concurrency limit and light retry."""
    async with sem:
        for attempt in range(retries + 1):
            try:
                resp = await client.get(RYANAIR_ONEWAY_URL, params=params, timeout=15.0)
                if resp.status_code == 200:
                    return resp.json()
                if resp.status_code in (429, 503) and attempt < retries:
                    await asyncio.sleep(1.0 * (attempt + 1))
                    continue
                return {}
            except httpx.HTTPError:
                if attempt < retries:
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue
                return {}
    return {}


async def discover_wizz_build(client: httpx.AsyncClient) -> str | None:
    """Discover Wizz Air's current backend API build number from its homepage."""
    try:
        resp = await client.get(WIZZ_HOME_URL, timeout=15.0, follow_redirects=True)
        if resp.status_code != 200:
            return None
        match = re.search(r"be\.wizzair\.com/([0-9]+\.[0-9]+\.[0-9]+)", resp.text)
        return match.group(1) if match else None
    except httpx.HTTPError:
        return None


async def fetch_wizz_routes_and_fares(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    dates: list[date],
    max_price: float,
) -> tuple[
    dict[tuple[str, str], list[dict]],
    dict[tuple[str, str], list[dict]],
]:
    """Fetch Wizz Air daily GBP fares from/to LTN and LGW across the date range.

    Note: Wizz Air's public timetable endpoint returns daily cheapest fares without exact
    HH:MM departure/arrival times, so Wizz legs are flagged for schedule verification.
    """
    outbound_by_date_dest: dict[tuple[str, str], list[dict]] = defaultdict(list)
    inbound_by_date_dest: dict[tuple[str, str], list[dict]] = defaultdict(list)

    build = await discover_wizz_build(client)
    if not build:
        print("[Wizz Air] Could not discover API build number; skipping Wizz Air.")
        return outbound_by_date_dest, inbound_by_date_dest

    map_url = f"https://be.wizzair.com/{build}/Api/asset/map?languageCode=en-gb"
    timetable_url = f"https://be.wizzair.com/{build}/Api/search/timetable"

    try:
        map_resp = await client.get(map_url, timeout=20.0)
        if map_resp.status_code != 200:
            print(f"[Wizz Air] Route map returned {map_resp.status_code}; skipping Wizz Air.")
            return outbound_by_date_dest, inbound_by_date_dest
        cities_data = map_resp.json().get("cities", [])
    except Exception:
        print("[Wizz Air] Failed to load route map; skipping Wizz Air.")
        return outbound_by_date_dest, inbound_by_date_dest

    city_lookup = {c["iata"]: c for c in cities_data if c.get("iata")}
    route_pairs: list[tuple[str, str, dict]] = []
    for lon in WIZZ_LONDON_AIRPORTS:
        lon_city = city_lookup.get(lon)
        if not lon_city:
            continue
        for conn in lon_city.get("connections", []):
            dest_iata = conn.get("iata", "")
            if dest_iata in LONDON_AIRPORTS:
                continue
            dest_city = city_lookup.get(dest_iata)
            if not dest_city:
                continue
            if not is_european_country(
                country_name=dest_city.get("countryName", ""),
                country_code=dest_city.get("countryCode", ""),
            ):
                continue
            route_pairs.append((lon, dest_iata, dest_city))

    date_from = dates[0].isoformat()
    date_to = dates[-1].isoformat()
    target_dates = {d.isoformat() for d in dates}

    print(f"[Wizz Air] Querying {len(route_pairs)} London European routes ({date_from}..{date_to})...")

    async def query_pair(lon: str, dest_iata: str, dest_city: dict) -> None:
        payload = {
            "flightList": [
                {"departureStation": lon, "arrivalStation": dest_iata, "from": date_from, "to": date_to},
                {"departureStation": dest_iata, "arrivalStation": lon, "from": date_from, "to": date_to},
            ],
            "priceType": "regular",
            "adultCount": 1,
            "childCount": 0,
            "infantCount": 0,
        }
        async with sem:
            try:
                resp = await client.post(timetable_url, json=payload, timeout=15.0)
                if resp.status_code != 200:
                    return
                data = resp.json()
            except Exception:
                return

        for f in data.get("outboundFlights", []):
            dep_str = (f.get("departureDate") or "")[:10]
            if dep_str not in target_dates:
                continue
            price_info = f.get("price") or {}
            if price_info.get("currencyCode") != "GBP":
                continue
            amount = price_info.get("amount")
            if amount is None or float(amount) <= 0 or float(amount) >= max_price:
                continue
            city_name = (dest_city.get("shortName") or dest_iata).strip()
            outbound_by_date_dest[(dep_str, dest_iata)].append({
                "carrier": "Wizz Air",
                "origin": lon,
                "dest": dest_iata,
                "dest_name": city_name,
                "city": city_name,
                "country": (dest_city.get("countryName") or "").strip(),
                "price": float(amount),
                "has_times": False,
            })

        for f in data.get("returnFlights", []):
            dep_str = (f.get("departureDate") or "")[:10]
            if dep_str not in target_dates:
                continue
            price_info = f.get("price") or {}
            if price_info.get("currencyCode") != "GBP":
                continue
            amount = price_info.get("amount")
            if amount is None or float(amount) <= 0 or float(amount) >= max_price:
                continue
            inbound_by_date_dest[(dep_str, dest_iata)].append({
                "carrier": "Wizz Air",
                "dest": lon,
                "price": float(amount),
                "has_times": False,
            })

    await asyncio.gather(*(query_pair(lon, dest, info) for lon, dest, info in route_pairs))
    return outbound_by_date_dest, inbound_by_date_dest


async def scan_carriers(
    dates: list[date],
    *,
    max_price: float = 50.0,
    min_ground_hours: float = 6.0,
    concurrency: int = 12,
    include_wizz: bool = True,
    outbound_window: tuple[str, str] = ("05:00", "13:30"),
    inbound_window: tuple[str, str] = ("16:00", "23:59"),
) -> list[DayTripOption]:
    """Scan Ryanair (+ Wizz Air and Ryanair+Wizz mixed pairs) across the given dates."""
    if not dates:
        print("No future dates in the requested range.")
        return []

    date_strs = [d.isoformat() for d in dates]
    sem = asyncio.Semaphore(concurrency)
    ryanair_out: dict[tuple[str, str], list[dict]] = defaultdict(list)
    ryanair_in: dict[tuple[str, str], list[dict]] = defaultdict(list)

    async with httpx.AsyncClient(headers=DEFAULT_HEADERS, http2=False) as client:
        # 1. Ryanair Outbound (morning/early-afternoon)
        stage1_tasks = []
        stage1_meta = []
        for d in date_strs:
            for lon in RYANAIR_LONDON_AIRPORTS:
                params = {
                    "departureAirportIataCode": lon,
                    "outboundDepartureDateFrom": d,
                    "outboundDepartureDateTo": d,
                    "outboundDepartureTimeFrom": outbound_window[0],
                    "outboundDepartureTimeTo": outbound_window[1],
                    "market": "en-gb",
                    "adultPaxCount": 1,
                    "priceValueTo": int(max_price),
                }
                stage1_tasks.append(fetch_ryanair_json(client, sem, params))
                stage1_meta.append((d, lon))

        print(f"[Ryanair Stage 1] Querying {len(stage1_tasks)} London outbound date/airport pairs...")
        wizz_task = (
            asyncio.create_task(fetch_wizz_routes_and_fares(client, sem, dates, max_price))
            if include_wizz
            else None
        )
        stage1_responses = await asyncio.gather(*stage1_tasks)

        for (d, _lon), payload in zip(stage1_meta, stage1_responses):
            for item in payload.get("fares", []):
                leg = item.get("outbound") or {}
                arr = leg.get("arrivalAirport") or {}
                dep = leg.get("departureAirport") or {}
                city_info = arr.get("city") or {}
                country_code = city_info.get("countryCode", "")
                country_name = arr.get("countryName", "")
                if not is_european_country(country_name=country_name, country_code=country_code):
                    continue
                price_val = (leg.get("price") or {}).get("value")
                if price_val is None or float(price_val) >= max_price:
                    continue
                dest_iata = arr.get("iataCode", "")
                if not dest_iata or dest_iata in LONDON_AIRPORTS:
                    continue
                ryanair_out[(d, dest_iata)].append({
                    "carrier": "Ryanair",
                    "origin": dep.get("iataCode", ""),
                    "dest": dest_iata,
                    "dest_name": arr.get("name", dest_iata),
                    "city": city_info.get("name", arr.get("name", dest_iata)),
                    "country": country_name,
                    "depart_dt": datetime.fromisoformat(leg["departureDate"]),
                    "arrive_dt": datetime.fromisoformat(leg["arrivalDate"]),
                    "price": float(price_val),
                    "flight_no": leg.get("flightNumber", ""),
                    "has_times": True,
                })

        wizz_out, wizz_in = await wizz_task if wizz_task else ({}, {})

        # 2. Ryanair Inbound (evening) for every (date, dest_iata) discovered by Ryanair OR Wizz Air outbound
        candidate_keys = sorted(set(ryanair_out.keys()) | set(wizz_out.keys()))
        print(f"[Ryanair Stage 2] Fetching evening returns for {len(candidate_keys)} candidate (date, destination) pairs...")

        stage2_tasks = []
        for d, dest_iata in candidate_keys:
            out_prices = [x["price"] for x in ryanair_out.get((d, dest_iata), [])] + [
                x["price"] for x in wizz_out.get((d, dest_iata), [])
            ]
            remaining_budget = max(1, int(max_price - min(out_prices)))
            params = {
                "departureAirportIataCode": dest_iata,
                "arrivalAirportCountryCode": "gb",
                "outboundDepartureDateFrom": d,
                "outboundDepartureDateTo": d,
                "outboundDepartureTimeFrom": inbound_window[0],
                "outboundDepartureTimeTo": inbound_window[1],
                "market": "en-gb",
                "adultPaxCount": 1,
                "priceValueTo": remaining_budget,
            }
            stage2_tasks.append(fetch_ryanair_json(client, sem, params))

        stage2_responses = await asyncio.gather(*stage2_tasks)
        london_set = set(RYANAIR_LONDON_AIRPORTS)

        for (d, dest_iata), payload in zip(candidate_keys, stage2_responses):
            for item in payload.get("fares", []):
                leg = item.get("outbound") or {}
                arr = leg.get("arrivalAirport") or {}
                arr_iata = arr.get("iataCode", "")
                if arr_iata not in london_set:
                    continue
                price_val = (leg.get("price") or {}).get("value")
                if price_val is None:
                    continue
                ryanair_in[(d, dest_iata)].append({
                    "carrier": "Ryanair",
                    "dest": arr_iata,
                    "depart_dt": datetime.fromisoformat(leg["departureDate"]),
                    "arrive_dt": datetime.fromisoformat(leg["arrivalDate"]),
                    "price": float(price_val),
                    "flight_no": leg.get("flightNumber", ""),
                    "has_times": True,
                })

    # 3. Combine all outbound + inbound legs (same-carrier AND mixed-carrier)
    results: list[DayTripOption] = []
    all_keys = sorted(set(ryanair_out.keys()) | set(wizz_out.keys()))

    for d, dest_iata in all_keys:
        out_legs = ryanair_out.get((d, dest_iata), []) + wizz_out.get((d, dest_iata), [])
        in_legs = ryanair_in.get((d, dest_iata), []) + wizz_in.get((d, dest_iata), [])

        for out_leg in out_legs:
            for in_leg in in_legs:
                total_price = round(out_leg["price"] + in_leg["price"], 2)
                if total_price > max_price:
                    continue

                source = (
                    out_leg["carrier"]
                    if out_leg["carrier"] == in_leg["carrier"]
                    else f"{out_leg['carrier']} + {in_leg['carrier']}"
                )

                if out_leg["has_times"] and in_leg["has_times"]:
                    flight_nums = "/".join(
                        fn for fn in (out_leg["flight_no"], in_leg["flight_no"]) if fn
                    )
                    option = evaluate_day_trip(
                        date=d,
                        country=out_leg["country"],
                        city=out_leg["city"],
                        dest_airport=dest_iata,
                        dest_airport_name=out_leg["dest_name"],
                        outbound_origin=out_leg["origin"],
                        outbound_depart_dt=out_leg["depart_dt"],
                        outbound_arrive_dt=out_leg["arrive_dt"],
                        outbound_price=out_leg["price"],
                        inbound_dest=in_leg["dest"],
                        inbound_depart_dt=in_leg["depart_dt"],
                        inbound_arrive_dt=in_leg["arrive_dt"],
                        inbound_price=in_leg["price"],
                        source=source,
                        max_price=max_price,
                        min_ground_hours=min_ground_hours,
                        flight_numbers=flight_nums,
                    )
                    if option is not None:
                        results.append(option)
                else:
                    # Mixed or Wizz-only candidate where Wizz timetable lacks exact HH:MM.
                    flags = ["Verify Wizz Air flight times (timetable has daily prices only)"]
                    airport_km, prox_warn = check_airport_proximity(dest_iata)
                    if prox_warn:
                        flags.append(prox_warn)

                    out_dep_s = out_leg["depart_dt"].strftime("%H:%M") if out_leg["has_times"] else "TBD"
                    out_arr_s = out_leg["arrive_dt"].strftime("%H:%M") if out_leg["has_times"] else "TBD"
                    in_dep_s = in_leg["depart_dt"].strftime("%H:%M") if in_leg["has_times"] else "TBD"
                    in_arr_s = in_leg["arrive_dt"].strftime("%H:%M") if in_leg["has_times"] else "TBD"

                    # Estimate conservative ground hours = 0.0 when one side is TBD so user sees it needs time check.
                    results.append(
                        DayTripOption(
                            date=d,
                            country=out_leg["country"],
                            city=out_leg["city"],
                            dest_airport=dest_iata,
                            dest_airport_name=out_leg["dest_name"],
                            outbound_origin=out_leg["origin"],
                            outbound_depart=out_dep_s,
                            outbound_arrive=out_arr_s,
                            outbound_price=round(out_leg["price"], 2),
                            inbound_dest=in_leg["dest"],
                            inbound_depart=in_dep_s,
                            inbound_arrive=in_arr_s,
                            inbound_price=round(in_leg["price"], 2),
                            total_price=total_price,
                            ground_hours=0.0,
                            source=source,
                            airport_city_km=airport_km,
                            flags=flags,
                        )
                    )

    return results


async def scan_amadeus(
    dates: list[date],
    *,
    max_price: float = 50.0,
    min_ground_hours: float = 6.0,
    use_prod: bool = False,
) -> list[DayTripOption]:
    """Optional Amadeus Self-Service Flight Inspiration + Offers Search.

    Requires free API credentials in AMADEUS_CLIENT_ID and AMADEUS_CLIENT_SECRET.
    Note: Amadeus primarily covers full-service carriers (BA, Lufthansa, Iberia, etc.)
    and does not include Ryanair, easyJet, or Wizz Air.
    """
    client_id = os.getenv("AMADEUS_CLIENT_ID", "").strip()
    client_secret = os.getenv("AMADEUS_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        print("[Amadeus] Skipped: set AMADEUS_CLIENT_ID and AMADEUS_CLIENT_SECRET env vars to enable.")
        return []

    base = "https://api.amadeus.com" if use_prod else "https://test.api.amadeus.com"
    results: list[DayTripOption] = []

    async with httpx.AsyncClient(timeout=20.0) as client:
        tok_resp = await client.post(
            f"{base}/v1/security/oauth2/token",
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
            },
        )
        if tok_resp.status_code != 200:
            print(f"[Amadeus] Auth failed ({tok_resp.status_code}); skipping.")
            return []
        token = tok_resp.json().get("access_token", "")
        headers = {"Authorization": f"Bearer {token}"}

        # Discover cheap same-day destinations from LON
        insp_resp = await client.get(
            f"{base}/v1/shopping/flight-destinations",
            headers=headers,
            params={
                "origin": "LON",
                "oneWay": "false",
                "duration": "0",
                "nonStop": "true",
                "maxPrice": int(max_price),
                "currency": "GBP",
            },
        )
        if insp_resp.status_code != 200:
            print(f"[Amadeus] Inspiration search returned {insp_resp.status_code}; skipping.")
            return []

        target_dates = {d.isoformat() for d in dates}
        candidates: list[tuple[str, str]] = []
        for item in insp_resp.json().get("data", []):
            dep_d = item.get("departureDate", "")
            ret_d = item.get("returnDate", "")
            dest = item.get("destination", "")
            if dep_d == ret_d and dep_d in target_dates and dest and dest not in LONDON_AIRPORTS:
                candidates.append((dep_d, dest))

        print(f"[Amadeus] Checking {len(candidates)} same-day offer candidates...")
        sem = asyncio.Semaphore(5)

        async def fetch_offer(dep_d: str, dest: str) -> None:
            async with sem:
                r = await client.get(
                    f"{base}/v2/shopping/flight-offers",
                    headers=headers,
                    params={
                        "originLocationCode": "LON",
                        "destinationLocationCode": dest,
                        "departureDate": dep_d,
                        "returnDate": dep_d,
                        "adults": 1,
                        "nonStop": "true",
                        "currencyCode": "GBP",
                        "maxPrice": int(max_price),
                        "max": 5,
                    },
                )
            if r.status_code != 200:
                return
            info = get_airport_info(dest) or {}
            country = info.get("country", "")
            city = info.get("city", dest) or dest
            if country and not is_european_country(country_code=country):
                return
            for offer in r.json().get("data", []):
                price_total = float((offer.get("price") or {}).get("total", 9999))
                itins = offer.get("itineraries", [])
                if len(itins) != 2:
                    continue
                out_segs = itins[0].get("segments", [])
                in_segs = itins[1].get("segments", [])
                if len(out_segs) != 1 or len(in_segs) != 1:
                    continue
                o, i = out_segs[0], in_segs[0]
                half = round(price_total / 2.0, 2)
                opt = evaluate_day_trip(
                    date=dep_d,
                    country=country,
                    city=city,
                    dest_airport=dest,
                    dest_airport_name=info.get("name", dest),
                    outbound_origin=o["departure"]["iataCode"],
                    outbound_depart_dt=datetime.fromisoformat(o["departure"]["at"]),
                    outbound_arrive_dt=datetime.fromisoformat(o["arrival"]["at"]),
                    outbound_price=half,
                    inbound_dest=i["arrival"]["iataCode"],
                    inbound_depart_dt=datetime.fromisoformat(i["departure"]["at"]),
                    inbound_arrive_dt=datetime.fromisoformat(i["arrival"]["at"]),
                    inbound_price=round(price_total - half, 2),
                    source="Amadeus API",
                    max_price=max_price,
                    min_ground_hours=min_ground_hours,
                    flight_numbers=f"{o.get('carrierCode','')}{o.get('number','')}/{i.get('carrierCode','')}{i.get('number','')}",
                )
                if opt is not None:
                    results.append(opt)

        await asyncio.gather(*(fetch_offer(d, dest) for d, dest in candidates[:40]))

    return results


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fast multi-carrier London European day-trip scanner (Ryanair + Wizz Air).")
    parser.add_argument("--month", default=None, help="Optional target month in YYYY-MM format")
    parser.add_argument("--start-date", default=None, help="Start date YYYY-MM-DD (default: tomorrow)")
    parser.add_argument("--days", type=int, default=30, help="Number of days to scan if --month is omitted (default: 30)")
    parser.add_argument("--max-price", type=float, default=50.0, help="Max total return price in GBP (default: 50)")
    parser.add_argument("--min-hours", type=float, default=6.0, help="Minimum hours on the ground (default: 6)")
    parser.add_argument("--concurrency", type=int, default=12, help="Max concurrent HTTP requests (default: 12)")
    parser.add_argument("--no-wizz", action="store_true", help="Disable Wizz Air (Ryanair only, exact times only)")
    parser.add_argument("--amadeus", action="store_true", help="Also query Amadeus Self-Service (needs AMADEUS_CLIENT_ID/SECRET)")
    parser.add_argument("--amadeus-prod", action="store_true", help="Use Amadeus production endpoint instead of test")
    parser.add_argument("--out-dir", type=Path, default=Path("daytrip_results"), help="Output directory")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    dates = build_date_range(month_str=args.month, start_date_str=args.start_date, days=args.days)
    label = args.month or (f"{dates[0].isoformat()}_to_{dates[-1].isoformat()}" if dates else "empty")

    async def run_all() -> list[DayTripOption]:
        res = await scan_carriers(
            dates,
            max_price=args.max_price,
            min_ground_hours=args.min_hours,
            concurrency=args.concurrency,
            include_wizz=not args.no_wizz,
        )
        if args.amadeus:
            res.extend(
                await scan_amadeus(
                    dates,
                    max_price=args.max_price,
                    min_ground_hours=args.min_hours,
                    use_prod=args.amadeus_prod,
                )
            )
        return res

    results = asyncio.run(run_all())
    print_results_table(results)
    json_path, csv_path = save_results(results, args.out_dir, f"carriers_{label}")
    print(f"\nSaved JSON: {json_path}")
    print(f"Saved CSV:  {csv_path}")


if __name__ == "__main__":
    main()
