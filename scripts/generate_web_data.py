"""Generate pre-scanned multi-carrier JSON data for the GitHub Pages web app.

Scans 30 days starting tomorrow with generous caps (max_price=80, min_ground_hours=4)
so the web app's default filters (£50 / 6h) and wider sliders respond instantaneously.
"""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daytrip_finder.carrier_daytrip_scanner import scan_carriers  # noqa: E402
from daytrip_finder.common import build_date_range  # noqa: E402

OUT_PATH = ROOT / "docs" / "data" / "trips.json"


async def main() -> None:
    max_price = 80.0
    min_ground_hours = 4.0
    dates = build_date_range(days=30)

    print(
        f"Scanning {len(dates)} days ({dates[0].isoformat()} to {dates[-1].isoformat()}) "
        f"up to £{max_price:.0f}, >= {min_ground_hours:.0f}h ground time..."
    )
    results = await scan_carriers(
        dates,
        max_price=max_price,
        min_ground_hours=min_ground_hours,
        concurrency=12,
        include_wizz=True,
    )

    sorted_results = sorted(
        results,
        key=lambda r: (r.total_price, r.date, -r.ground_hours),
    )

    # Deduplicate identical itineraries if any appear.
    seen: set[tuple] = set()
    unique_trips: list[dict] = []
    for r in sorted_results:
        key = (
            r.date,
            r.outbound_origin,
            r.dest_airport,
            r.inbound_dest,
            r.outbound_depart,
            r.inbound_depart,
            r.source,
        )
        if key in seen:
            continue
        seen.add(key)
        unique_trips.append(asdict(r))

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "start_date": dates[0].isoformat(),
        "end_date": dates[-1].isoformat(),
        "max_price": max_price,
        "min_ground_hours": min_ground_hours,
        "count": len(unique_trips),
        "trips": unique_trips,
    }
    OUT_PATH.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote {len(unique_trips)} unique trips to {OUT_PATH}")


if __name__ == "__main__":
    asyncio.run(main())
