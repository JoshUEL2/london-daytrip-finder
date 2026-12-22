"""Desktop GUI for London Same-Day Trip Finder.

Supports:
  - Fast multi-carrier API scan (Ryanair + Wizz Air) and optional Headless Firefox Skyscanner scan
  - Live toggle for Great Britain (Scotland / NI)
  - Live filter for Max Airport-to-City-Centre Distance (km)
  - Live filter for Max Price (£) and destination search
  - Sortable table + CSV/JSON export

Usage:
    python -m daytrip_finder.gui_app
"""

from __future__ import annotations

import asyncio
import threading
import tkinter as tk
import webbrowser
from datetime import date, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from daytrip_finder.carrier_daytrip_scanner import scan_carriers
from daytrip_finder.common import DayTripOption, build_date_range, save_results
from daytrip_finder.skyscanner_daytrip_scanner import run_skyscanner_scan

DISTANCE_OPTIONS: dict[str, int | None] = {
    "Any distance": None,
    "<= 30 km (City airports)": 30,
    "<= 50 km": 50,
    "<= 80 km": 80,
    "<= 100 km": 100,
}


def filter_options(
    options: list[DayTripOption],
    *,
    include_gb: bool,
    max_price: float,
    max_airport_km: int | None,
    search_text: str = "",
) -> list[DayTripOption]:
    """Filter DayTripOption list according to GUI controls."""
    query = search_text.strip().lower()
    filtered: list[DayTripOption] = []
    for opt in options:
        if not include_gb and opt.country.strip().lower() in {"united kingdom", "great britain", "scotland"}:
            continue
        if opt.total_price > max_price:
            continue
        if max_airport_km is not None and opt.airport_city_km is not None:
            if opt.airport_city_km > max_airport_km:
                continue
        if query:
            hay = f"{opt.city} {opt.country} {opt.dest_airport} {opt.outbound_origin} {opt.inbound_dest} {opt.source}".lower()
            if query not in hay:
                continue
        filtered.append(opt)
    return filtered


class DayTripGUI(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("London Same-Day Trip Finder")
        self.geometry("1220x740")
        self.minsize(980, 580)

        self.all_results: list[DayTripOption] = []
        self.displayed_results: list[DayTripOption] = []
        self._sort_col: str = "Price"
        self._sort_reverse: bool = False
        self._scanning: bool = False

        self._build_ui()

    def _build_ui(self) -> None:
        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")

        # --- Top: Scan Parameters ---
        scan_frame = ttk.LabelFrame(self, text="Scan Settings", padding=10)
        scan_frame.pack(fill="x", padx=10, pady=(10, 5))

        default_start = (date.today() + timedelta(days=1)).isoformat()
        self.var_start_date = tk.StringVar(value=default_start)
        self.var_days = tk.IntVar(value=30)
        self.var_scan_price = tk.DoubleVar(value=50.0)
        self.var_min_hours = tk.DoubleVar(value=6.0)
        self.var_include_wizz = tk.BooleanVar(value=True)
        self.var_include_skyscanner = tk.BooleanVar(value=False)

        ttk.Label(scan_frame, text="Start Date:").grid(row=0, column=0, sticky="w", padx=(0, 4))
        ttk.Entry(scan_frame, textvariable=self.var_start_date, width=12).grid(row=0, column=1, padx=(0, 12))

        ttk.Label(scan_frame, text="Days:").grid(row=0, column=2, sticky="w", padx=(0, 4))
        ttk.Spinbox(scan_frame, from_=1, to=90, textvariable=self.var_days, width=5).grid(row=0, column=3, padx=(0, 12))

        ttk.Label(scan_frame, text="Scan Max £:").grid(row=0, column=4, sticky="w", padx=(0, 4))
        ttk.Spinbox(scan_frame, from_=10, to=500, increment=5, textvariable=self.var_scan_price, width=6).grid(row=0, column=5, padx=(0, 12))

        ttk.Label(scan_frame, text="Min Ground (h):").grid(row=0, column=6, sticky="w", padx=(0, 4))
        ttk.Spinbox(scan_frame, from_=1.0, to=16.0, increment=0.5, textvariable=self.var_min_hours, width=5).grid(row=0, column=7, padx=(0, 12))

        ttk.Checkbutton(scan_frame, text="Include Wizz Air", variable=self.var_include_wizz).grid(row=0, column=8, padx=(0, 10))
        ttk.Checkbutton(scan_frame, text="Also run Skyscanner (Firefox)", variable=self.var_include_skyscanner).grid(row=0, column=9, padx=(0, 12))

        self.btn_scan = ttk.Button(scan_frame, text="Run Scan", command=self.start_scan)
        self.btn_scan.grid(row=0, column=10, padx=(4, 0))

        # --- Middle: Instant Live Filters ---
        filter_frame = ttk.LabelFrame(self, text="Live Filters (instant)", padding=10)
        filter_frame.pack(fill="x", padx=10, pady=5)

        self.var_include_gb = tk.BooleanVar(value=True)
        self.var_filter_price = tk.DoubleVar(value=50.0)
        self.var_distance = tk.StringVar(value="Any distance")
        self.var_search = tk.StringVar(value="")

        ttk.Checkbutton(
            filter_frame,
            text="Include Great Britain (Scotland / NI)",
            variable=self.var_include_gb,
            command=self.apply_filters,
        ).grid(row=0, column=0, padx=(0, 18))

        ttk.Label(filter_frame, text="Max Airport Distance:").grid(row=0, column=1, sticky="w", padx=(0, 4))
        dist_combo = ttk.Combobox(
            filter_frame,
            textvariable=self.var_distance,
            values=list(DISTANCE_OPTIONS.keys()),
            state="readonly",
            width=22,
        )
        dist_combo.grid(row=0, column=2, padx=(0, 18))
        dist_combo.bind("<<ComboboxSelected>>", lambda _e: self.apply_filters())

        ttk.Label(filter_frame, text="Filter Max £:").grid(row=0, column=3, sticky="w", padx=(0, 4))
        price_scale = ttk.Scale(
            filter_frame,
            from_=10,
            to=200,
            variable=self.var_filter_price,
            command=self._on_price_slider,
            length=150,
        )
        price_scale.grid(row=0, column=4, padx=(0, 6))
        self.lbl_filter_price = ttk.Label(filter_frame, text="£50.00", width=7)
        self.lbl_filter_price.grid(row=0, column=5, padx=(0, 16))

        ttk.Label(filter_frame, text="Search:").grid(row=0, column=6, sticky="w", padx=(0, 4))
        search_entry = ttk.Entry(filter_frame, textvariable=self.var_search, width=20)
        search_entry.grid(row=0, column=7, padx=(0, 12))
        search_entry.bind("<KeyRelease>", lambda _e: self.apply_filters())

        ttk.Button(filter_frame, text="Export CSV/JSON", command=self.export_results).grid(row=0, column=8)

        # --- Table ---
        table_frame = ttk.Frame(self, padding=(10, 5, 10, 5))
        table_frame.pack(fill="both", expand=True)

        columns = ("Date", "Price", "Ground", "Route", "Outbound", "Inbound", "Destination", "Source", "CityDist", "Notes")
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="browse")

        col_specs = [
            ("Date", 90, "center"),
            ("Price", 70, "e"),
            ("Ground", 65, "e"),
            ("Route", 105, "center"),
            ("Outbound", 95, "center"),
            ("Inbound", 95, "center"),
            ("Destination", 190, "w"),
            ("Source", 130, "w"),
            ("CityDist", 75, "e"),
            ("Notes", 270, "w"),
        ]
        for col, width, anchor in col_specs:
            self.tree.heading(col, text=col, command=lambda c=col: self.sort_by(c))
            self.tree.column(col, width=width, anchor=anchor)

        vsb = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(table_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)

        self.tree.bind("<Double-1>", self._on_row_double_click)

        # --- Status Bar ---
        status_frame = ttk.Frame(self, padding=(10, 2, 10, 8))
        status_frame.pack(fill="x")
        self.var_status = tk.StringVar(value="Ready. Click 'Run Scan' to search.")
        ttk.Label(status_frame, textvariable=self.var_status).pack(side="left")
        self.progress = ttk.Progressbar(status_frame, mode="indeterminate", length=180)
        self.progress.pack(side="right")

    def _on_price_slider(self, _val: str) -> None:
        val = round(self.var_filter_price.get(), 2)
        self.lbl_filter_price.config(text=f"£{val:.2f}")
        self.apply_filters()

    def start_scan(self) -> None:
        if self._scanning:
            return
        try:
            dates = build_date_range(
                start_date_str=self.var_start_date.get().strip(),
                days=int(self.var_days.get()),
            )
            scan_price = float(self.var_scan_price.get())
            min_hours = float(self.var_min_hours.get())
        except Exception as exc:
            messagebox.showerror("Invalid Input", f"Please check your scan settings:\n{exc}")
            return

        self._scanning = True
        self.btn_scan.config(state="disabled")
        self.var_filter_price.set(scan_price)
        self.lbl_filter_price.config(text=f"£{scan_price:.2f}")
        self.var_status.set(f"Scanning {len(dates)} days ({dates[0]} to {dates[-1]})...")
        self.progress.start(12)

        include_wizz = self.var_include_wizz.get()
        include_sky = self.var_include_skyscanner.get()

        def worker() -> None:
            try:
                async def run_all() -> tuple[list[DayTripOption], str]:
                    res = await scan_carriers(
                        dates,
                        max_price=scan_price,
                        min_ground_hours=min_hours,
                        include_wizz=include_wizz,
                    )
                    block_msg = ""
                    if include_sky:
                        sky_res, block_msg = await run_skyscanner_scan(
                            dates,
                            workers=2,
                            max_price=scan_price,
                            min_ground_hours=min_hours,
                        )
                        res.extend(sky_res)
                    return res, block_msg

                results, block_msg = asyncio.run(run_all())
                self.after(0, lambda: self._on_scan_complete(results, block_msg))
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_scan_error(e))

        threading.Thread(target=worker, daemon=True).start()

    def _on_scan_complete(self, results: list[DayTripOption], block_msg: str) -> None:
        self._scanning = False
        self.progress.stop()
        self.btn_scan.config(state="normal")
        self.all_results = results
        self.apply_filters()
        msg = f"Scan complete: {len(results)} total trips found ({len(self.displayed_results)} shown after filters)."
        if block_msg:
            msg += f" [Skyscanner stopped: {block_msg}]"
        self.var_status.set(msg)

    def _on_scan_error(self, exc: Exception) -> None:
        self._scanning = False
        self.progress.stop()
        self.btn_scan.config(state="normal")
        self.var_status.set(f"Scan error: {exc}")
        messagebox.showerror("Scan Error", str(exc))

    def apply_filters(self) -> None:
        max_km = DISTANCE_OPTIONS.get(self.var_distance.get())
        self.displayed_results = filter_options(
            self.all_results,
            include_gb=self.var_include_gb.get(),
            max_price=float(self.var_filter_price.get()),
            max_airport_km=max_km,
            search_text=self.var_search.get(),
        )
        self._render_table()
        if not self._scanning and self.all_results:
            self.var_status.set(
                f"Showing {len(self.displayed_results)} of {len(self.all_results)} trips."
            )

    def sort_by(self, col: str) -> None:
        if self._sort_col == col:
            self._sort_reverse = not self._sort_reverse
        else:
            self._sort_col = col
            self._sort_reverse = False
        self._render_table()

    def _render_table(self) -> None:
        key_map = {
            "Date": lambda r: r.date,
            "Price": lambda r: r.total_price,
            "Ground": lambda r: r.ground_hours,
            "Route": lambda r: f"{r.outbound_origin}-{r.dest_airport}-{r.inbound_dest}",
            "Outbound": lambda r: r.outbound_depart,
            "Inbound": lambda r: r.inbound_depart,
            "Destination": lambda r: f"{r.city}, {r.country}",
            "Source": lambda r: r.source,
            "CityDist": lambda r: r.airport_city_km if r.airport_city_km is not None else -1,
            "Notes": lambda r: "; ".join(r.flags),
        }
        key_fn = key_map.get(self._sort_col, lambda r: r.total_price)
        ordered = sorted(self.displayed_results, key=key_fn, reverse=self._sort_reverse)

        self.tree.delete(*self.tree.get_children())
        for idx, r in enumerate(ordered):
            dist_str = f"~{r.airport_city_km} km" if r.airport_city_km is not None else "-"
            notes = "; ".join(r.flags) if r.flags else "OK"
            self.tree.insert(
                "",
                "end",
                iid=str(idx),
                values=(
                    r.date,
                    f"£{r.total_price:.2f}",
                    f"{r.ground_hours:.1f}h",
                    f"{r.outbound_origin}-{r.dest_airport}-{r.inbound_dest}",
                    f"{r.outbound_depart}-{r.outbound_arrive}",
                    f"{r.inbound_depart}-{r.inbound_arrive}",
                    f"{r.city}, {r.country}",
                    r.source,
                    dist_str,
                    notes,
                ),
            )
        self._rendered_order = ordered

    def _on_row_double_click(self, _event: tk.Event) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        opt = self._rendered_order[int(sel[0])]
        if opt.booking_url:
            webbrowser.open(opt.booking_url)
        else:
            url = (
                f"https://www.skyscanner.net/transport/flights/{opt.outbound_origin.lower()}/"
                f"{opt.dest_airport.lower()}/{opt.date.replace('-', '')[2:]}/{opt.date.replace('-', '')[2:]}/"
            )
            webbrowser.open(url)

    def export_results(self) -> None:
        if not self.displayed_results:
            messagebox.showinfo("No Results", "No filtered results to export.")
            return
        folder = filedialog.askdirectory(initialdir=str(Path("daytrip_results").resolve()))
        if not folder:
            return
        json_p, csv_p = save_results(self.displayed_results, Path(folder), "gui_daytrips")
        messagebox.showinfo("Exported", f"Saved:\n{csv_p}\n{json_p}")


def main() -> None:
    app = DayTripGUI()
    app.mainloop()


if __name__ == "__main__":
    main()
