(() => {
  'use strict';

  const RYANAIR_ONEWAY_URL = 'https://www.ryanair.com/api/farfnd/v4/oneWayFares';
  const RYANAIR_LONDON_AIRPORTS = ['STN', 'LGW', 'LTN', 'SEN'];
  const LONDON_SET = new Set(['STN', 'LGW', 'LTN', 'SEN', 'LHR', 'LCY']);
  const GB_NAMES = new Set(['united kingdom', 'great britain', 'scotland']);

  const ALLOWED_COUNTRY_CODES = new Set([
    'AL', 'AD', 'AT', 'BA', 'BE', 'BG', 'CH', 'CY', 'CZ', 'DE', 'DK',
    'EE', 'EG', 'ES', 'FI', 'FR', 'GB', 'GR', 'HR', 'HU', 'IE', 'IL',
    'IS', 'IT', 'JO', 'LI', 'LT', 'LU', 'LV', 'MA', 'MC', 'MD', 'ME',
    'MK', 'MT', 'NL', 'NO', 'PL', 'PT', 'RO', 'RS', 'SE', 'SI', 'SK',
    'SM', 'TN', 'TR', 'UA', 'VA', 'XK',
  ]);

  const ALLOWED_COUNTRY_NAMES = new Set([
    'albania', 'andorra', 'austria', 'belgium', 'bosnia and herzegovina',
    'bulgaria', 'croatia', 'cyprus', 'czech republic', 'czechia', 'denmark',
    'egypt', 'estonia', 'finland', 'france', 'germany', 'greece', 'hungary',
    'iceland', 'ireland', 'israel', 'italy', 'jordan', 'kosovo', 'latvia',
    'liechtenstein', 'lithuania', 'luxembourg', 'malta', 'moldova', 'monaco',
    'montenegro', 'morocco', 'netherlands', 'north macedonia', 'norway',
    'poland', 'portugal', 'romania', 'san marino', 'serbia', 'slovakia',
    'slovenia', 'spain', 'sweden', 'switzerland', 'tunisia', 'turkey',
    'türkiye', 'ukraine', 'united kingdom', 'great britain', 'scotland',
  ]);

  const KNOWN_DISTANT_AIRPORTS = {
    BVA: ['Paris (Beauvais)', 85],
    XCR: ['Paris (Vatry)', 150],
    CRL: ['Brussels (Charleroi)', 55],
    HHN: ['Frankfurt (Hahn)', 120],
    NRN: ['Düsseldorf (Weeze)', 80],
    FMM: ['Munich (Memmingen)', 110],
    GRO: ['Barcelona (Girona)', 95],
    REU: ['Barcelona (Reus)', 100],
    BGY: ['Milan (Bergamo)', 50],
    TRN: ['Turin', 16],
    CIA: ['Rome (Ciampino)', 15],
    TSF: ['Venice (Treviso)', 40],
    NYO: ['Stockholm (Skavsta)', 100],
    VST: ['Stockholm (Västerås)', 105],
    TRF: ['Oslo (Torp/Sandefjord)', 115],
    KUN: ['Kaunas / Vilnius', 95],
    WMI: ['Warsaw (Modlin)', 40],
    RZE: ['Rzeszów', 10],
    CCF: ['Carcassonne', 5],
  };

  // DOM references
  const dataMeta = document.getElementById('data-meta');
  const filterSearch = document.getElementById('filter-search');
  const filterPrice = document.getElementById('filter-price');
  const filterPriceVal = document.getElementById('filter-price-val');
  const filterDistance = document.getElementById('filter-distance');
  const filterHours = document.getElementById('filter-hours');
  const filterGb = document.getElementById('filter-gb');
  const filterExact = document.getElementById('filter-exact');
  const statCount = document.getElementById('stat-count');
  const statMinPrice = document.getElementById('stat-min-price');
  const statDests = document.getElementById('stat-dests');
  const btnExport = document.getElementById('btn-export');
  const btnReset = document.getElementById('btn-reset-filters');
  const emptyState = document.getElementById('empty-state');
  const emptyMessage = document.getElementById('empty-message');
  const tableWrapper = document.getElementById('table-wrapper');
  const table = document.getElementById('trips-table');
  const tbody = document.getElementById('trips-tbody');
  const sortStatus = document.getElementById('sort-status');

  const scanForm = document.getElementById('live-scan-form');
  const scanStart = document.getElementById('scan-start');
  const scanDays = document.getElementById('scan-days');
  const scanMaxPrice = document.getElementById('scan-max-price');
  const scanMinHours = document.getElementById('scan-min-hours');
  const btnLiveScan = document.getElementById('btn-live-scan');
  const scanProgressRow = document.getElementById('scan-progress-row');
  const scanProgress = document.getElementById('scan-progress');
  const scanStatus = document.getElementById('scan-status');

  const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
  let allTrips = [];
  let rowEntries = [];
  let visibleTrips = [];

  function formatDateIso(d) {
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const day = String(d.getDate()).padStart(2, '0');
    return `${y}-${m}-${day}`;
  }

  function defaultTomorrowIso() {
    const d = new Date();
    d.setDate(d.getDate() + 1);
    return formatDateIso(d);
  }

  function buildBookingUrl(trip) {
    if (trip.booking_url) return trip.booking_url;
    const yy = trip.date.replaceAll('-', '').slice(2);
    return `https://www.skyscanner.net/transport/flights/${trip.outbound_origin.toLowerCase()}/${trip.dest_airport.toLowerCase()}/${yy}/${yy}/`;
  }

  function isExactTimeTrip(trip) {
    return trip.outbound_depart !== 'TBD' && trip.inbound_depart !== 'TBD';
  }

  function updateRangeProgressVar(slider) {
    if (!CSS.supports('accent-color', 'auto')) {
      const min = Number(slider.min) || 0;
      const max = Number(slider.max) || 100;
      const val = Number(slider.value);
      const pct = ((val - min) / (max - min)) * 100;
      slider.style.setProperty('--progress', `${pct}%`);
    }
  }

  function makeCell(text, label, options = {}) {
    const td = document.createElement('td');
    td.dataset.label = label;
    if (options.className) td.className = options.className;
    if (options.value !== undefined) td.dataset.value = String(options.value);
    if (text !== null && text !== undefined) td.textContent = text;
    return td;
  }

  function buildRow(trip) {
    const tr = document.createElement('tr');
    const route = `${trip.outbound_origin}-${trip.dest_airport}-${trip.inbound_dest}`;
    const exact = isExactTimeTrip(trip);
    const groundDisplay = exact ? `${Number(trip.ground_hours).toFixed(1)}h` : 'TBD';
    const distDisplay = trip.airport_city_km != null ? `~${trip.airport_city_km} km` : '—';
    const distSort = trip.airport_city_km != null ? trip.airport_city_km : -1;

    tr.appendChild(makeCell(trip.date, 'Date', { className: 'mono-num', value: trip.date }));
    tr.appendChild(
      makeCell(`£${Number(trip.total_price).toFixed(2)}`, 'Price', {
        className: 'col-num mono-num price-cell',
        value: Number(trip.total_price),
      })
    );
    tr.appendChild(
      makeCell(groundDisplay, 'Ground', {
        className: 'col-num mono-num',
        value: exact ? Number(trip.ground_hours) : -1,
      })
    );
    tr.appendChild(makeCell(route, 'Route', { className: 'mono-num', value: route }));
    tr.appendChild(makeCell(`${trip.outbound_depart}–${trip.outbound_arrive}`, 'Outbound', { className: 'mono-num' }));
    tr.appendChild(makeCell(`${trip.inbound_depart}–${trip.inbound_arrive}`, 'Inbound', { className: 'mono-num' }));

    const destTd = makeCell(null, 'Destination', {
      className: 'dest-cell',
      value: `${trip.city}, ${trip.country}`,
    });
    const citySpan = document.createElement('span');
    citySpan.className = 'dest-city';
    citySpan.textContent = trip.city;
    const countrySpan = document.createElement('span');
    countrySpan.className = 'dest-country';
    countrySpan.textContent = trip.country;
    destTd.append(citySpan, countrySpan);
    tr.appendChild(destTd);

    tr.appendChild(
      makeCell(distDisplay, 'Distance', {
        className: 'col-num mono-num',
        value: distSort,
      })
    );
    tr.appendChild(makeCell(trip.source, 'Carrier', { className: 'carrier-cell', value: trip.source }));

    const notesTd = makeCell(null, 'Notes', { className: 'notes-cell' });
    const flags = Array.isArray(trip.flags) ? trip.flags : [];
    if (flags.length === 0) {
      const ok = document.createElement('span');
      ok.className = 'badge badge-ok';
      ok.textContent = 'Verified';
      notesTd.appendChild(ok);
    } else {
      for (const flag of flags) {
        const badge = document.createElement('span');
        badge.className = 'badge badge-warn';
        badge.textContent = flag
          .replace('Verify Wizz Air flight times (timetable has daily prices only)', 'Verify Wizz time')
          .replace('Distant airport: ', '');
        notesTd.appendChild(badge);
      }
    }
    tr.appendChild(notesTd);

    const bookTd = makeCell(null, 'Book');
    const link = document.createElement('a');
    link.href = buildBookingUrl(trip);
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.className = 'btn-link';
    link.textContent = 'View';
    link.setAttribute('aria-label', `View ${trip.city} on ${trip.date}`);
    bookTd.appendChild(link);
    tr.appendChild(bookTd);

    const haystack = `${trip.city} ${trip.country} ${trip.dest_airport} ${trip.outbound_origin} ${trip.inbound_dest} ${trip.source} ${trip.date}`.toLowerCase();
    return { trip, tr, haystack, exact };
  }

  function renderDataset(trips) {
    allTrips = trips;
    const frag = document.createDocumentFragment();
    rowEntries = trips.map((trip) => {
      const entry = buildRow(trip);
      frag.appendChild(entry.tr);
      return entry;
    });
    tbody.replaceChildren(frag);

    // Ensure current aria-sort order is applied cleanly.
    const activeTh = table.tHead.querySelector('th[aria-sort]');
    if (activeTh) {
      const dir = activeTh.getAttribute('aria-sort');
      const ordered = sortRows(
        rowEntries.map((e) => e.tr),
        activeTh.cellIndex,
        activeTh.dataset.type,
        dir
      );
      reorderDom(tbody, ordered);
    }

    applyFilters();
  }

  function applyFilters() {
    const includeGb = filterGb.checked;
    const exactOnly = filterExact.checked;
    const maxPrice = Number(filterPrice.value);
    const maxDistVal = filterDistance.value;
    const maxDist = maxDistVal ? Number(maxDistVal) : null;
    const minHours = Number(filterHours.value);
    const query = filterSearch.value.trim().toLowerCase();

    filterPriceVal.textContent = `£${maxPrice}`;
    updateRangeProgressVar(filterPrice);

    visibleTrips = [];
    const airports = new Set();
    let minPrice = Infinity;

    for (const entry of rowEntries) {
      const t = entry.trip;
      let show = true;

      if (!includeGb && GB_NAMES.has((t.country || '').trim().toLowerCase())) {
        show = false;
      } else if (Number(t.total_price) > maxPrice) {
        show = false;
      } else if (exactOnly && !entry.exact) {
        show = false;
      } else if (entry.exact && Number(t.ground_hours) < minHours) {
        show = false;
      } else if (maxDist !== null && t.airport_city_km != null && Number(t.airport_city_km) > maxDist) {
        show = false;
      } else if (query && !entry.haystack.includes(query)) {
        show = false;
      }

      entry.tr.hidden = !show;
      if (show) {
        visibleTrips.push(t);
        airports.add(t.dest_airport);
        if (Number(t.total_price) < minPrice) minPrice = Number(t.total_price);
      }
    }

    statCount.textContent = String(visibleTrips.length);
    statMinPrice.textContent = visibleTrips.length ? `£${minPrice.toFixed(2)}` : '—';
    statDests.textContent = String(airports.size);

    const hasRows = visibleTrips.length > 0;
    emptyState.hidden = hasRows;
    tableWrapper.hidden = !hasRows;
    if (!hasRows && allTrips.length === 0) {
      emptyMessage.textContent = 'No flight data loaded yet. Run a live scan above.';
    } else if (!hasRows) {
      emptyMessage.textContent = 'No trips match your current filters.';
    }
  }

  // Sortable table (Modern Web Guidance pattern + fallbacks)
  function sortRows(rows, index, type, direction) {
    const factor = direction === 'ascending' ? 1 : -1;
    const decorated = rows.map((row) => ({
      row,
      val: row.cells[index].dataset.value ?? row.cells[index].textContent.trim(),
    }));
    decorated.sort((a, b) => {
      if (type === 'number') return factor * (Number(a.val) - Number(b.val));
      return factor * collator.compare(a.val, b.val);
    });
    return decorated.map((item) => item.row);
  }

  function reorderDom(container, orderedRows) {
    const canMoveBefore = typeof container.moveBefore === 'function';
    for (const row of orderedRows) {
      if (canMoveBefore) {
        container.moveBefore(row, null);
      } else {
        container.appendChild(row);
      }
    }
  }

  function sortBy(button) {
    const th = button.closest('th');
    const direction = th.getAttribute('aria-sort') === 'ascending' ? 'descending' : 'ascending';

    for (const header of table.tHead.rows[0].cells) {
      header.removeAttribute('aria-sort');
    }
    th.setAttribute('aria-sort', direction);

    const ordered = sortRows([...tbody.rows], th.cellIndex, th.dataset.type, direction);
    const apply = () => reorderDom(tbody, ordered);
    if (typeof table.startViewTransition === 'function') {
      table.startViewTransition(apply);
    } else {
      apply();
    }

    const visibleCount = ordered.filter((r) => !r.hidden).length;
    sortStatus.textContent = `Sorted by ${button.textContent.trim()}, ${direction}, ${visibleCount} trips shown`;
  }

  table.addEventListener('command', (event) => {
    if (event.command === '--sort') sortBy(event.source);
  });

  if (!('commandForElement' in HTMLButtonElement.prototype)) {
    for (const button of table.tHead.querySelectorAll('button[command="--sort"]')) {
      button.addEventListener('click', () => sortBy(button));
    }
  }

  // Export currently filtered trips to CSV
  function csvCell(val) {
    const s = String(val ?? '');
    return /[",\n\r]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
  }

  function exportCsv() {
    if (!visibleTrips.length) return;
    const cols = [
      'date',
      'total_price',
      'ground_hours',
      'outbound_origin',
      'dest_airport',
      'inbound_dest',
      'outbound_depart',
      'outbound_arrive',
      'inbound_depart',
      'inbound_arrive',
      'city',
      'country',
      'airport_city_km',
      'source',
      'flags',
      'booking_url',
    ];
    const lines = [cols.join(',')];
    for (const t of visibleTrips) {
      const row = cols.map((c) => {
        if (c === 'flags') return csvCell((t.flags || []).join(' | '));
        if (c === 'booking_url') return csvCell(buildBookingUrl(t));
        return csvCell(t[c]);
      });
      lines.push(row.join(','));
    }
    const blob = new Blob([lines.join('\r\n')], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `london-daytrips-${formatDateIso(new Date())}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  // Client-side live Ryanair scan (CORS-enabled public endpoint)
  function isAllowedCountry(name, code) {
    const c = (code || '').toUpperCase().trim();
    if (c) return ALLOWED_COUNTRY_CODES.has(c);
    return ALLOWED_COUNTRY_NAMES.has((name || '').toLowerCase().trim());
  }

  async function runWithConcurrency(items, limit, worker) {
    const results = new Array(items.length);
    let next = 0;
    const count = Math.min(limit, items.length);
    await Promise.all(
      Array.from({ length: count }, async () => {
        while (next < items.length) {
          const i = next++;
          results[i] = await worker(items[i], i);
        }
      })
    );
    return results;
  }

  async function fetchRyanair(params) {
    const url = `${RYANAIR_ONEWAY_URL}?${new URLSearchParams(params).toString()}`;
    try {
      const res = await fetch(url);
      if (!res.ok) return {};
      return await res.json();
    } catch {
      return {};
    }
  }

  async function handleLiveScan(event) {
    event.preventDefault();
    const startStr = scanStart.value;
    const numDays = Math.max(1, Math.min(45, Number(scanDays.value) || 30));
    const maxPrice = Math.max(15, Number(scanMaxPrice.value) || 50);
    const minHours = Math.max(1, Number(scanMinHours.value) || 6);

    if (!startStr) return;

    const dates = [];
    const baseDate = new Date(`${startStr}T00:00:00`);
    for (let i = 0; i < numDays; i++) {
      const d = new Date(baseDate);
      d.setDate(d.getDate() + i);
      dates.push(formatDateIso(d));
    }

    btnLiveScan.disabled = true;
    scanProgressRow.hidden = false;
    scanProgress.value = 0;
    scanStatus.textContent = `Stage 1/2: Checking ${dates.length * RYANAIR_LONDON_AIRPORTS.length} outbound pairs…`;

    const outboundJobs = [];
    for (const d of dates) {
      for (const lon of RYANAIR_LONDON_AIRPORTS) {
        outboundJobs.push({ d, lon });
      }
    }

    let done = 0;
    const outByKey = new Map();
    await runWithConcurrency(outboundJobs, 8, async ({ d, lon }) => {
      const payload = await fetchRyanair({
        departureAirportIataCode: lon,
        outboundDepartureDateFrom: d,
        outboundDepartureDateTo: d,
        outboundDepartureTimeFrom: '05:00',
        outboundDepartureTimeTo: '13:30',
        market: 'en-gb',
        adultPaxCount: '1',
        priceValueTo: String(Math.ceil(maxPrice)),
      });
      done++;
      scanProgress.value = Math.round((done / outboundJobs.length) * 50);
      scanStatus.textContent = `Stage 1/2: ${done}/${outboundJobs.length} outbound queries`;

      for (const item of payload.fares || []) {
        const leg = item.outbound;
        if (!leg || !leg.arrivalAirport || !leg.departureAirport || !leg.price) continue;
        const arr = leg.arrivalAirport;
        const dest = arr.iataCode;
        if (!dest || LONDON_SET.has(dest)) continue;
        const cityInfo = arr.city || {};
        if (!isAllowedCountry(arr.countryName, cityInfo.countryCode)) continue;
        const priceVal = Number(leg.price.value);
        if (!Number.isFinite(priceVal) || priceVal >= maxPrice) continue;

        const key = `${d}|${dest}`;
        if (!outByKey.has(key)) outByKey.set(key, []);
        outByKey.get(key).push({
          origin: leg.departureAirport.iataCode,
          dest,
          dest_name: arr.name || dest,
          city: cityInfo.name || arr.name || dest,
          country: arr.countryName || '',
          dep: leg.departureDate,
          arr: leg.arrivalDate,
          price: priceVal,
          flightNo: leg.flightNumber || '',
        });
      }
    });

    const candidateKeys = [...outByKey.keys()].sort();
    let done2 = 0;
    const found = [];
    scanStatus.textContent = `Stage 2/2: Checking ${candidateKeys.length} evening return pairs…`;

    await runWithConcurrency(candidateKeys, 8, async (key) => {
      const [d, dest] = key.split('|');
      const outs = outByKey.get(key);
      const minOut = Math.min(...outs.map((x) => x.price));
      const rem = Math.max(1, Math.ceil(maxPrice - minOut));

      const payload = await fetchRyanair({
        departureAirportIataCode: dest,
        arrivalAirportCountryCode: 'gb',
        outboundDepartureDateFrom: d,
        outboundDepartureDateTo: d,
        outboundDepartureTimeFrom: '16:00',
        outboundDepartureTimeTo: '23:59',
        market: 'en-gb',
        adultPaxCount: '1',
        priceValueTo: String(rem),
      });
      done2++;
      scanProgress.value = 50 + Math.round((done2 / Math.max(1, candidateKeys.length)) * 50);
      scanStatus.textContent = `Stage 2/2: ${done2}/${candidateKeys.length} return queries`;

      for (const item of payload.fares || []) {
        const leg = item.outbound;
        if (!leg || !leg.arrivalAirport || !leg.price) continue;
        const inDest = leg.arrivalAirport.iataCode;
        if (!LONDON_SET.has(inDest)) continue;
        const inPrice = Number(leg.price.value);
        const inDepDt = new Date(leg.departureDate);
        const inArrDt = new Date(leg.arrivalDate);

        for (const o of outs) {
          const total = Math.round((o.price + inPrice) * 100) / 100;
          if (total > maxPrice) continue;
          const outDepDt = new Date(o.dep);
          const outArrDt = new Date(o.arr);
          const groundHours = (inDepDt - outArrDt) / 3600000;
          if (groundHours < minHours) continue;
          if (outArrDt.getHours() > 15 || inDepDt.getHours() < 16) continue;

          const flags = [];
          const distInfo = KNOWN_DISTANT_AIRPORTS[dest];
          let airportCityKm = null;
          if (distInfo) {
            airportCityKm = distInfo[1];
            if (distInfo[1] >= 40) {
              flags.push(`Distant airport: ${distInfo[0]} (~${distInfo[1]} km from city center)`);
            }
          }
          if (outDepDt.getHours() < 6) flags.push('Very early departure (<06:00)');
          if (inArrDt.getHours() >= 23 || inArrDt.getDate() > outDepDt.getDate()) {
            flags.push('Late London arrival (>=23:00)');
          }

          found.push({
            date: d,
            country: o.country,
            city: o.city,
            dest_airport: dest,
            dest_airport_name: o.dest_name,
            outbound_origin: o.origin,
            outbound_depart: o.dep.slice(11, 16),
            outbound_arrive: o.arr.slice(11, 16),
            outbound_price: Math.round(o.price * 100) / 100,
            inbound_dest: inDest,
            inbound_depart: leg.departureDate.slice(11, 16),
            inbound_arrive: leg.arrivalDate.slice(11, 16),
            inbound_price: Math.round(inPrice * 100) / 100,
            total_price: total,
            ground_hours: Math.round(groundHours * 100) / 100,
            source: 'Ryanair Live',
            airport_city_km: airportCityKm,
            flight_numbers: [o.flightNo, leg.flightNumber || ''].filter(Boolean).join('/'),
            flags,
            booking_url: `https://www.ryanair.com/gb/en/trip/flights/select?adults=1&dateOut=${d}&dateIn=${d}&originIata=${o.origin}&destinationIata=${dest}&isReturn=true`,
          });
        }
      }
    });

    found.sort((a, b) => a.total_price - b.total_price || a.date.localeCompare(b.date) || b.ground_hours - a.ground_hours);

    // Sync filter controls to match the live scan ceiling
    if (maxPrice > Number(filterPrice.max)) filterPrice.max = String(Math.ceil(maxPrice));
    filterPrice.value = String(Math.min(Number(filterPrice.max), Math.ceil(maxPrice)));
    if (Number(filterHours.value) > minHours) {
      filterHours.value = String(Math.min(4, Math.floor(minHours)));
    }

    renderDataset(found);
    dataMeta.textContent = `Live Ryanair scan · ${dates[0]} to ${dates[dates.length - 1]}`;
    scanStatus.textContent = `Done — found ${found.length} valid trips.`;
    btnLiveScan.disabled = false;
  }

  async function loadInitialData() {
    try {
      const res = await fetch('./data/trips.json', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const trips = Array.isArray(data.trips) ? data.trips : [];
      if (data.max_price && Number(data.max_price) > Number(filterPrice.max)) {
        filterPrice.max = String(Math.ceil(Number(data.max_price)));
      }
      renderDataset(trips);

      const updated = data.generated_at
        ? new Date(data.generated_at).toLocaleString('en-GB', {
            dateStyle: 'medium',
            timeStyle: 'short',
          })
        : 'unknown time';
      dataMeta.textContent = `Snapshot updated ${updated} (${data.start_date} to ${data.end_date})`;
    } catch (err) {
      dataMeta.textContent = 'Snapshot unavailable — use Live Scan below';
      renderDataset([]);
      console.error('Failed to load trips.json:', err);
    }
  }

  // Event wiring
  filterSearch.addEventListener('input', applyFilters);
  filterPrice.addEventListener('input', applyFilters);
  filterDistance.addEventListener('change', applyFilters);
  filterHours.addEventListener('change', applyFilters);
  filterGb.addEventListener('change', applyFilters);
  filterExact.addEventListener('change', applyFilters);
  btnExport.addEventListener('click', exportCsv);
  btnReset.addEventListener('click', () => {
    filterSearch.value = '';
    filterPrice.value = '50';
    filterDistance.value = '';
    filterHours.value = '6';
    filterGb.checked = true;
    filterExact.checked = false;
    applyFilters();
  });
  scanForm.addEventListener('submit', handleLiveScan);

  scanStart.value = defaultTomorrowIso();
  updateRangeProgressVar(filterPrice);
  loadInitialData();
})();
