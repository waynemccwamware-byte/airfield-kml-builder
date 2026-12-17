#!/usr/bin/env python3
"""Mexican Airstrips v1.74: site/data/mx-airstrip-checks.json — the weekly bulk checks for every AFAC airstrip.

Read by the shared site/airstrip-checks.js (Mexican Airstrips and Planning Emergency Airstrips), which turns these
numbers into red / yellow flags and reasons; the thresholds live there, so they can change without a rebuild.
Per airstrip (keyed by AFAC permit file):
  oa  [metres from AFAC's point, OurAirports ident]       OurAirports airports.csv (public domain), matched by designator within 10 km
  osm [metres from AFAC's point to the nearest runway centerline, |heading difference| in degrees or null, runway length m]
                                                           OpenStreetMap aeroway=runway within 2.5 km (ODbL); heading difference =
                                                           OSM runway vs AFAC's lower runway number + WMM-2025 variation
  el  [AFAC elevation m, terrain model elevation m]        AWS Terrain Tiles (Terrarium, zoom 10, ~150 m pixels)
  sea 1 when the terrain model has AFAC's point below sea level by more than 2 m
  out 1 when AFAC's point is outside a box around Mexico

Weekly run: .github/workflows/airstrip-checks.yml (Geofabrik's Mexico extract filtered with osmium; AWS terrain tiles).
  python3 tools/checks/build_checks.py --afac <url|file> --oa <url|file> --osm-seq <geojsonseq of runways>
         --dem https://s3.amazonaws.com/elevation-tiles-prod/terrarium --out site/data/mx-airstrip-checks.json
First build (15/16-Dec-2026, in a Claude session): --osm-cache <dir of per-airstrip osm.js answers, 1.5 km boxes>
and --dem through the app's own netlify/functions/terrain.js (same tiles).
"""
import argparse, csv, io, json, math, os, subprocess, sys, datetime, urllib.request, struct, zlib

ap = argparse.ArgumentParser()
ap.add_argument('--afac', required=True); ap.add_argument('--oa', required=True)
ap.add_argument('--osm-seq'); ap.add_argument('--osm-cache')
ap.add_argument('--dem', required=True, help='Terrarium tile base: .../{z}/{x}/{y}.png, or a terrain.js URL ending in ?')
ap.add_argument('--tile-cache', default='/tmp/dem-cache'); ap.add_argument('--wmm', default='site/vendor/wmm.js')
ap.add_argument('--out', required=True)
ap.add_argument('--robrc', help="site/data/robrc-corrections.json: Roberto Carlos Arce Félix's corrections, applied as afac.js does")
A = ap.parse_args()

def get(src):
    if src.startswith('http'):
        req = urllib.request.Request(src, headers={'User-Agent': 'GeezerGeekPilot-AirstripChecks/1.0'})
        with urllib.request.urlopen(req, timeout=120) as r: return r.read()
    return open(src, 'rb').read()

R = 6371008.8
def dist(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2-la1)/2)**2 + math.cos(la1)*math.cos(la2)*math.sin((lo2-lo1)/2)**2
    return 2*R*math.asin(min(1, math.sqrt(h)))
def brg(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    y = math.sin(lo2-lo1)*math.cos(la2); x = math.cos(la1)*math.sin(la2) - math.sin(la1)*math.cos(la2)*math.cos(lo2-lo1)
    return (math.degrees(math.atan2(y, x)) + 360) % 360
def xy(o, p): return ((p[1]-o[1])*111320*math.cos(math.radians(o[0])), (p[0]-o[0])*110574)
def seg_dist(p, a, b):
    ax, ay = xy(p, a); bx, by = xy(p, b); dx, dy = bx-ax, by-ay; L2 = dx*dx + dy*dy or 1
    t = max(0, min(1, -(ax*dx + ay*dy)/L2)); return math.hypot(ax + t*dx, ay + t*dy)

recs = json.loads(get(A.afac))['records']
recs = [r for r in recs if r.get('file')]
print('AFAC records', len(recs))
# 17-Dec-2026: check the values the apps show — AFAC with Roberto's corrections (same rule as afac.js applyRobrc)
if A.robrc and os.path.exists(A.robrc):
    C = json.load(open(A.robrc, encoding='utf-8')).get('entries') or {}; n = 0
    def same(r, k, v):
        if k in ('lat', 'lon'): return r.get(k) is not None and abs(r[k] - v) < 2e-5
        if k == 'rwy': return [str(x) for x in (r.get('rwy') or [])] == [str(x) for x in (v or [])]
        return str(r.get(k) if r.get(k) is not None else '').strip() == str(v if v is not None else '').strip()
    for r in recs:
        e = C.get(str(r.get('file') or '').strip().upper())
        if e and all(same(r, k, v) for k, v in (e.get('before') or {}).items()):
            r.update(e['after']); n += 1
    print('robrc corrections applied', n)

# ---- OurAirports ----
oa = [r for r in csv.DictReader(io.StringIO(get(A.oa).decode('utf8'))) if r['iso_country'] == 'MX' and r['type'] != 'closed']
by = {}
for r in oa:
    for k in (r['local_code'], r['gps_code'], r['ident']):
        k = (k or '').strip().upper()
        if k: by.setdefault(k, []).append(r)

# ---- OpenStreetMap runways: list of (a, b) ----
runways = []
if A.osm_seq:
    for line in open(A.osm_seq, encoding='utf8'):
        line = line.strip().lstrip('\x1e')
        if not line: continue
        f = json.loads(line); g = f.get('geometry') or {}
        cs, t = g.get('coordinates') or [], g.get('type')
        if t == 'LineString': pass
        elif t == 'Polygon': cs = cs[0] if cs else []
        elif t == 'MultiLineString': cs = [c for part in cs for c in part]
        elif t == 'MultiPolygon': cs = [c for poly in cs for c in (poly[0] if poly else [])]
        else: continue   # points and anything else: not a runway shape
        pts = [(c[1], c[0]) for c in cs if isinstance(c, (list, tuple)) and len(c) >= 2]
        if len(pts) < 2: continue
        best = (0, pts[0], pts[-1])
        for i in range(len(pts)):
            for j in range(i+1, len(pts)):
                d = dist(pts[i], pts[j])
                if d > best[0]: best = (d, pts[i], pts[j])
        runways.append((best[1], best[2]))
elif A.osm_cache:
    seen = set()
    for fn in os.listdir(A.osm_cache):
        try: o = json.load(open(os.path.join(A.osm_cache, fn)))
        except Exception: continue
        for e in o.get('elements', []):
            if (e.get('tags') or {}).get('aeroway') != 'runway' or not e.get('geometry') or e.get('id') in seen: continue
            seen.add(e.get('id')); pts = [(g['lat'], g['lon']) for g in e['geometry']]
            if len(pts) < 2: continue
            best = (0, pts[0], pts[-1])
            for i in range(len(pts)):
                for j in range(i+1, len(pts)):
                    d = dist(pts[i], pts[j])
                    if d > best[0]: best = (d, pts[i], pts[j])
            runways.append((best[1], best[2]))
print('OSM runways', len(runways))
grid = {}
for rw in runways:
    k = (round(rw[0][0] * 20), round(rw[0][1] * 20))
    grid.setdefault(k, []).append(rw)
def near_runways(p):
    k0, k1 = round(p[0] * 20), round(p[1] * 20)
    for i in (-2, -1, 0, 1, 2):
        for j in (-2, -1, 0, 1, 2):
            yield from grid.get((k0 + i, k1 + j), [])

# ---- WMM-2025 variation via the app's own vendor/wmm.js (node) ----
pts = [(r['lat'], r['lon']) for r in recs if r.get('lat') is not None]
js = ("const fs=require('fs'),vm=require('vm');const c={window:{}};vm.createContext(c);vm.runInContext(fs.readFileSync(%s,'utf8'),c);"
      "const P=JSON.parse(fs.readFileSync(0,'utf8'));console.log(JSON.stringify(P.map(p=>{try{return c.window.WMM.declination(p[0],p[1],new Date())}catch(e){return null}})))") % json.dumps(os.path.abspath(A.wmm))
decl = json.loads(subprocess.run(['node', '-e', js], input=json.dumps(pts), capture_output=True, text=True, check=True).stdout)
DECL = {p: d for p, d in zip(pts, decl)}

# ---- terrain (Terrarium PNG, zoom 10) ----
os.makedirs(A.tile_cache, exist_ok=True)
Z = 10; N = 2 ** Z
def png_rgb(data):
    assert data[:8] == b'\x89PNG\r\n\x1a\n'
    i, idat, w, h, ct = 8, b'', 0, 0, 0
    while i < len(data):
        n = struct.unpack('>I', data[i:i+4])[0]; t = data[i+4:i+8]; d = data[i+8:i+8+n]; i += 12 + n
        if t == b'IHDR': w, h, bd, ct = struct.unpack('>IIBB', d[:10])
        elif t == b'IDAT': idat += d
    bpp = {2: 3, 6: 4}[ct]; raw = zlib.decompress(idat); stride = w * bpp; out = bytearray(); prev = bytearray(stride); p = 0
    for _ in range(h):
        f = raw[p]; line = bytearray(raw[p+1:p+1+stride]); p += 1 + stride
        for x in range(stride):
            a = line[x-bpp] if x >= bpp else 0; b = prev[x]; c = prev[x-bpp] if x >= bpp else 0
            if f == 1: line[x] = (line[x] + a) & 255
            elif f == 2: line[x] = (line[x] + b) & 255
            elif f == 3: line[x] = (line[x] + (a + b) // 2) & 255
            elif f == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2*c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        out += line; prev = line
    return w, bpp, out
TILES = {}
def elev(lat, lon):
    x = (lon + 180) / 360 * N; y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * N
    tx, ty = int(x), int(y)
    if (tx, ty) not in TILES:
        f = os.path.join(A.tile_cache, f'{Z}_{tx}_{ty}.png')
        if not os.path.exists(f) or os.path.getsize(f) < 200:
            url = (A.dem + f'z={Z}&x={tx}&y={ty}') if A.dem.endswith('?') else f'{A.dem}/{Z}/{tx}/{ty}.png'
            try: open(f, 'wb').write(get(url))
            except Exception as e: print('tile', tx, ty, e); TILES[(tx, ty)] = None; return None
        try: TILES[(tx, ty)] = png_rgb(open(f, 'rb').read())
        except Exception as e: print('png', f, e); TILES[(tx, ty)] = None
    t = TILES[(tx, ty)]
    if not t: return None
    w, bpp, px = t; i = (min(255, int((y - ty) * 256)) * w + min(255, int((x - tx) * 256))) * bpp
    return px[i] * 256 + px[i+1] + px[i+2] / 256 - 32768

rows = {}
for r in recs:
    lat, lon = r.get('lat'), r.get('lon'); row = {}
    if lat is None or lon is None: rows[r['file']] = {'nopos': 1}; continue
    P = (lat, lon)
    if not (14.3 < lat < 32.8 and -118.6 < lon < -86.5): row['out'] = 1
    des = (r.get('des') or '').strip().upper().split(' ')[0]
    best = None
    for c in by.get(des, []) + by.get('X' + des, []) if des else []:
        try: q = (float(c['latitude_deg']), float(c['longitude_deg']))
        except ValueError: continue
        d = dist(P, q)
        if d <= 10000 and (best is None or d < best[0]): best = (d, c['ident'])
    if best: row['oa'] = [round(best[0]), best[1]]
    bestr = None
    for a, b in near_runways(P):
        d = seg_dist(P, a, b)
        if d <= 2500 and (bestr is None or d < bestr[0]): bestr = (d, a, b)
    if bestr:
        d, a, b = bestr; h = brg(a, b) % 180; hd = None
        nums = [int(''.join(ch for ch in s if ch.isdigit())) for s in (r.get('rwy') or []) if any(ch.isdigit() for ch in s)]
        nums = [n for n in nums if 1 <= n <= 36]
        v = DECL.get(P)
        if nums and v is not None:
            t = (min(nums) * 10 + v) % 180; hd = round(abs(((h - t) + 90) % 180 - 90), 1)
        row['osm'] = [round(d), hd, round(dist(a, b))]
    e = elev(lat, lon)
    if e is not None:
        if r.get('elev_m') is not None: row['el'] = [r['elev_m'], round(e)]
        if e < -2: row['sea'] = 1
    rows[r['file']] = row

out = {'built': datetime.date.today().isoformat(), 'afac_records': len(recs), 'osm_runways': len(runways),
       'sources': 'AFAC list; OurAirports airports.csv (public domain); OpenStreetMap runways (ODbL); AWS Terrain Tiles; WMM-2025',
       'rows': rows}
os.makedirs(os.path.dirname(A.out) or '.', exist_ok=True)
json.dump(out, open(A.out, 'w'), separators=(',', ':'))
print('rows', len(rows), 'with OSM', sum('osm' in x for x in rows.values()), 'with OA', sum('oa' in x for x in rows.values()), 'bytes', os.path.getsize(A.out))
