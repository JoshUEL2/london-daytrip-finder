"""Shared data models, European country filters, airport proximity checks, and output formatters."""

from __future__ import annotations

import calendar
import csv
import json
import math
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterable

import airportsdata

# Load IATA airport database once (no network or AI required).
_IATA_AIRPORTS: dict[str, dict] = airportsdata.load("IATA")

LONDON_AIRPORTS = ("STN", "LGW", "LTN", "SEN", "LHR", "LCY")
RYANAIR_LONDON_AIRPORTS = ("STN", "LGW", "LTN", "SEN")
WIZZ_LONDON_AIRPORTS = ("LTN", "LGW")


def build_date_range(
    *,
    month_str: str | None = None,
    start_date_str: str | None = None,
    days: int = 30,
) -> list[date]:
    """Build a list of future dates to scan.

    - If start_date_str is given, starts on that exact date.
    - Otherwise defaults to tomorrow (date.today() + 1 day).
    - If month_str (YYYY-MM) is given, returns dates in that month >= start_date.
    - Otherwise returns `days` consecutive dates starting from start_date.
    """
    start = (
        date.fromisoformat(start_date_str)
        if start_date_str
        else date.today() + timedelta(days=1)
    )
    if month_str:
        year_s, month_s = month_str.split("-")
        year, month = int(year_s), int(month_s)
        _, num_days = calendar.monthrange(year, month)
        return [
            date(year, month, d)
            for d in range(1, num_days + 1)
            if date(year, month, d) >= start
        ]
    return [start + timedelta(days=i) for i in range(days)]

# European + GB + nearby short-haul (e.g. Morocco, Tunisia, Egypt, Jordan) country codes.
# Note: Canary Islands (ES) and Madeira/Azores (PT) are already covered by ES/PT.
EUROPEAN_COUNTRY_CODES: set[str] = {
    "AL", "AD", "AT", "BA", "BE", "BG", "CH", "CY", "CZ", "DE", "DK",
    "EE", "EG", "ES", "FI", "FR", "GB", "GR", "HR", "HU", "IE", "IL",
    "IS", "IT", "JO", "LI", "LT", "LU", "LV", "MA", "MC", "MD", "ME",
    "MK", "MT", "NL", "NO", "PL", "PT", "RO", "RS", "SE", "SI", "SK",
    "SM", "TN", "TR", "UA", "VA", "XK",
}

EUROPEAN_COUNTRY_NAMES: set[str] = {
    "albania", "andorra", "austria", "belgium", "bosnia and herzegovina",
    "bulgaria", "croatia", "cyprus", "czech republic", "czechia", "denmark",
    "egypt", "estonia", "finland", "france", "germany", "greece", "hungary",
    "iceland", "ireland", "israel", "italy", "jordan", "kosovo", "latvia",
    "liechtenstein", "lithuania", "luxembourg", "malta", "moldova", "monaco",
    "montenegro", "morocco", "netherlands", "north macedonia", "norway",
    "poland", "portugal", "romania", "san marino", "serbia", "slovakia",
    "slovenia", "spain", "sweden", "switzerland", "tunisia", "turkey",
    "türkiye", "ukraine", "united kingdom", "great britain", "scotland",
}

# Known distant secondary/budget airports relative to the main city they are marketed under.
# Useful even when a city's exact center coordinates aren't in a separate table.
KNOWN_DISTANT_AIRPORTS: dict[str, tuple[str, int]] = {
    "BVA": ("Paris (Beauvais)", 85),
    "XCR": ("Paris (Vatry)", 150),
    "CRL": ("Brussels (Charleroi)", 55),
    "HHN": ("Frankfurt (Hahn)", 120),
    "NRN": ("Düsseldorf (Weeze)", 80),
    "FMM": ("Munich (Memmingen)", 110),
    "GRO": ("Barcelona (Girona)", 95),
    "REU": ("Barcelona (Reus)", 100),
    "BGY": ("Milan (Bergamo)", 50),
    "TRN": ("Turin", 16),
    "CIA": ("Rome (Ciampino)", 15),
    "TSF": ("Venice (Treviso)", 40),
    "NYO": ("Stockholm (Skavsta)", 100),
    "VST": ("Stockholm (Västerås)", 105),
    "TRF": ("Oslo (Torp/Sandefjord)", 115),
    "KUN": ("Kaunas / Vilnius", 95),
    "WMI": ("Warsaw (Modlin)", 40),
    "RZE": ("Rzeszów", 10),
    "CCF": ("Carcassonne", 5),
}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return great-circle distance in kilometers between two lat/lon points."""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def get_airport_info(iata: str) -> dict | None:
    """Look up airport metadata by 3-letter IATA code."""
    return _IATA_AIRPORTS.get(iata.upper().strip())


def is_european_country(
    country_name: str = "",
    country_code: str = "",
    *,
    include_gb: bool = True,
) -> bool:
    """Return True if the country is in Europe, GB (if enabled), or nearby short-haul."""
    code = country_code.upper().strip()
    if code:
        if not include_gb and code == "GB":
            return False
        return code in EUROPEAN_COUNTRY_CODES
    name = country_name.lower().strip()
    if not include_gb and name in {"united kingdom", "great britain", "scotland"}:
        return False
    return name in EUROPEAN_COUNTRY_NAMES


def check_airport_proximity(iata: str) -> tuple[int | None, str]:
    """Return (approx_km_from_city, warning_note) using static known-distant airport data."""
    code = iata.upper().strip()
    if code in KNOWN_DISTANT_AIRPORTS:
        label, km = KNOWN_DISTANT_AIRPORTS[code]
        if km >= 40:
            return km, f"Distant airport: {label} (~{km} km from city center)"
        return km, ""
    return None, ""


@dataclass
class DayTripOption:
    date: str
    country: str
    city: str
    dest_airport: str
    dest_airport_name: str
    outbound_origin: str
    outbound_depart: str
    outbound_arrive: str
    outbound_price: float
    inbound_dest: str
    inbound_depart: str
    inbound_arrive: str
    inbound_price: float
    total_price: float
    ground_hours: float
    source: str
    currency: str = "GBP"
    airport_city_km: int | None = None
    flight_numbers: str = ""
    flags: list[str] = field(default_factory=list)
    booking_url: str = ""


def evaluate_day_trip(
    *,
    date: str,
    country: str,
    city: str,
    dest_airport: str,
    dest_airport_name: str,
    outbound_origin: str,
    outbound_depart_dt: datetime,
    outbound_arrive_dt: datetime,
    outbound_price: float,
    inbound_dest: str,
    inbound_depart_dt: datetime,
    inbound_arrive_dt: datetime,
    inbound_price: float,
    source: str,
    max_price: float = 50.0,
    min_ground_hours: float = 6.0,
    latest_outbound_arrival_hour: int = 15,
    earliest_inbound_depart_hour: int = 16,
    flight_numbers: str = "",
    booking_url: str = "",
) -> DayTripOption | None:
    """Validate whether an outbound + inbound pair is a viable same-day trip."""
    total_price = round(outbound_price + inbound_price, 2)
    if total_price > max_price:
        return None

    # Must be same calendar date for outbound departure and inbound departure.
    if outbound_depart_dt.date() != inbound_depart_dt.date():
        return None

    ground_hours = (inbound_depart_dt - outbound_arrive_dt).total_seconds() / 3600.0
    if ground_hours < min_ground_hours:
        return None

    # Practicality filter: avoid overnight-style waits where you land late afternoon and leave near midnight.
    if outbound_arrive_dt.hour > latest_outbound_arrival_hour:
        return None
    if inbound_depart_dt.hour < earliest_inbound_depart_hour:
        return None

    flags: list[str] = []
    airport_km, prox_warn = check_airport_proximity(dest_airport)
    if prox_warn:
        flags.append(prox_warn)

    if outbound_depart_dt.hour < 6:
        flags.append("Very early departure (<06:00)")
    if inbound_arrive_dt.hour >= 23 or inbound_arrive_dt.date() > outbound_depart_dt.date():
        flags.append("Late London arrival (>=23:00)")

    return DayTripOption(
        date=date,
        country=country,
        city=city,
        dest_airport=dest_airport.upper(),
        dest_airport_name=dest_airport_name,
        outbound_origin=outbound_origin.upper(),
        outbound_depart=outbound_depart_dt.strftime("%H:%M"),
        outbound_arrive=outbound_arrive_dt.strftime("%H:%M"),
        outbound_price=round(outbound_price, 2),
        inbound_dest=inbound_dest.upper(),
        inbound_depart=inbound_depart_dt.strftime("%H:%M"),
        inbound_arrive=inbound_arrive_dt.strftime("%H:%M"),
        inbound_price=round(inbound_price, 2),
        total_price=total_price,
        ground_hours=round(ground_hours, 2),
        source=source,
        airport_city_km=airport_km,
        flight_numbers=flight_numbers,
        flags=flags,
        booking_url=booking_url,
    )


def save_results(results: Iterable[DayTripOption], out_dir: Path, prefix: str) -> tuple[Path, Path]:
    """Save sorted results to JSON and CSV files."""
    out_dir.mkdir(parents=True, exist_ok=True)
    sorted_results = sorted(results, key=lambda r: (r.total_price, r.date, -r.ground_hours))

    json_path = out_dir / f"{prefix}.json"
    csv_path = out_dir / f"{prefix}.csv"

    with json_path.open("w", encoding="utf-8") as f:
        json.dump([asdict(r) for r in sorted_results], f, indent=2)

    fieldnames = [
        "date", "country", "city", "dest_airport", "dest_airport_name",
        "outbound_origin", "outbound_depart", "outbound_arrive", "outbound_price",
        "inbound_dest", "inbound_depart", "inbound_arrive", "inbound_price",
        "total_price", "ground_hours", "source", "flight_numbers", "flags", "booking_url",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in sorted_results:
            row = asdict(r)
            row["flags"] = " | ".join(r.flags)
            row.pop("currency", None)
            writer.writerow(row)

    return json_path, csv_path


def print_results_table(results: list[DayTripOption], limit: int = 50) -> None:
    """Print a compact summary table to stdout."""
    if not results:
        print("\nNo matching same-day trips found under the current criteria.")
        return

    sorted_results = sorted(results, key=lambda r: (r.total_price, r.date, -r.ground_hours))
    print(f"\nFound {len(sorted_results)} valid same-day trips (showing top {min(limit, len(sorted_results))}):\n")
    header = (
        f"{'Date':<10} | {'Price':>6} | {'Ground':>6} | {'Route':<11} | "
        f"{'Out':<11} | {'In':<11} | {'Destination':<24} | {'Notes'}"
    )
    print(header)
    print("-" * len(header))
    for r in sorted_results[:limit]:
        route = f"{r.outbound_origin}-{r.dest_airport}-{r.inbound_dest}"
        out_t = f"{r.outbound_depart}-{r.outbound_arrive}"
        in_t = f"{r.inbound_depart}-{r.inbound_arrive}"
        dest = f"{r.city}, {r.country}"[:24]
        notes = "; ".join(r.flags) if r.flags else "OK"
        print(
            f"{r.date:<10} | £{r.total_price:>5.2f} | {r.ground_hours:>5.1f}h | "
            f"{route:<11} | {out_t:<11} | {in_t:<11} | {dest:<24} | {notes}"
        )
