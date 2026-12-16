#!/usr/bin/env python3
"""Mexican Airstrips v1.72: site/data/mx-oa-points.json — OurAirports' position for each AFAC airstrip.

Matches AFAC's list (the app's own netlify/functions/afac.js output) to OurAirports airports.csv (public domain,
github.com/davidmegginson/ourairports-data) by AFAC designator = OurAirports local_code / gps_code / ident
(also with an X prefix), Mexico only, nearest within 10 km. Used by the shared site/airstrip-checks.js for the
"OurAirports puts it N m away" alert. Rebuild now and then:
  python3 tools/checks/build_oa_points.py <afac.json> <airports.csv> site/data/mx-oa-points.json
"""
import csv, json, math, sys, datetime
afac, oa_csv, out = sys.argv[1:4]
recs = json.load(open(afac))['records']
oa = [r for r in csv.DictReader(open(oa_csv, encoding='utf8')) if r['iso_country'] == 'MX' and r['type'] != 'closed']
by = {}
for r in oa:
    for k in (r['local_code'], r['gps_code'], r['ident']):
        k = (k or '').strip().upper()
        if k: by.setdefault(k, []).append(r)
def d(a, b, c, e):
    return math.hypot((e - b) * 111320 * math.cos(math.radians(a)), (c - a) * 110574)
rows = {}
for r in recs:
    des = (r.get('des') or '').strip().upper().split(' ')[0]
    if not des or r.get('lat') is None: continue
    cands = by.get(des, []) + by.get('X' + des, [])
    best = None
    for c in cands:
        try: la, lo = float(c['latitude_deg']), float(c['longitude_deg'])
        except ValueError: continue
        m = d(r['lat'], r['lon'], la, lo)
        if m <= 10000 and (best is None or m < best[0]): best = (m, la, lo, c['ident'])
    if best: rows[r['file']] = [round(best[1], 6), round(best[2], 6), best[3]]
json.dump({'built': datetime.date.today().isoformat(), 'source': 'OurAirports airports.csv (public domain), matched by AFAC designator within 10 km',
           'rows': rows}, open(out, 'w'), separators=(',', ':'))
print(len(rows), 'of', len(recs))
