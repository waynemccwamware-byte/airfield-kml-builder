#!/usr/bin/env python3
"""Roberto Carlos Arce Félix's corrections to AFAC's aerodrome list (airports.robrc.net), for Mexican Airstrips and
Planning Emergency Airstrips. Run weekly by .github/workflows/airstrip-checks.yml (one read of his file a week, as he
agreed on 17-Dec-2026; users' browsers never call his site).

His airports.json is AFAC's list with his manual corrections applied, but it doesn't say which values he changed. So
this compares it with AFAC's own file (this app's afac function, ?raw=1 = without these corrections) for the same
edition (28-Dec-2026: that edition is taken from tools/afac/editions/, because his file can be an edition behind; before,
AFAC's own updates to SMA, CPQ and SP 847 were taken for his corrections): where a position, elevation, runway length, runway numbers or designator differ, that's one of his
corrections, kept only while AFAC's newest list still has the value he corrected. Whitespace-only differences are ignored. Output: site/data/robrc-corrections.json, keyed by AFAC permit.

  python3 tools/robrc/build_robrc.py --robrc <url|file> --afac <url|file> --out site/data/robrc-corrections.json
"""
import argparse, glob, json, math, os, re, sys, datetime, urllib.request

ap = argparse.ArgumentParser()
ap.add_argument('--robrc', required=True); ap.add_argument('--afac', required=True); ap.add_argument('--out', required=True)
A = ap.parse_args()

def get(src):
    if re.match(r'https?://', src):
        req = urllib.request.Request(src, headers={'User-Agent': 'GeezerGeekPilot-MexicanAirstrips (weekly; with permission)'})
        with urllib.request.urlopen(req, timeout=180) as r: return r.read()
    return open(src, 'rb').read()

def num(x):
    try: return float(str(x).replace(',', '.').strip())
    except Exception: return None

def dms(g, m, s, neg):
    g, m, s = num(g), num(m), num(s)
    if g is None: return None
    v = abs(g) + (m or 0) / 60 + (s or 0) / 3600
    return -v if neg else v

def dist(a, b):
    R = 6371008.8; p1, l1, p2, l2 = map(math.radians, [a[0], a[1], b[0], b[1]])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin((l2 - l1) / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))

rj = json.loads(get(A.robrc))
af = json.loads(get(A.afac))
AF = {str(r.get('file') or '').strip().upper(): r for r in af['records']}
# AFAC's list in the edition his file was built from ("…pub-280926…" = 28-Sep-2026)
fkey = lambda s: re.sub(r'[\s-]+', ' ', str(s or '')).strip().upper()
name = next((s.get('filename') or s.get('source_url') or '' for s in (rj.get('metadata') or {}).get('sources') or [] if s.get('key') == 'afac'), '')
m = re.search(r'pub-(\d{2})(\d{2})(\d{2})', name); his = f'20{m[3]}-{m[2]}-{m[1]}' if m else ''
eds = {os.path.basename(p)[:-5]: p for p in glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), '../afac/editions/*.json'))}
if his not in eds: sys.exit(f"No copy of AFAC's {his or 'unknown'} edition, which his file is built from; last week's corrections kept")
BASE = json.load(open(eds[his], encoding='utf-8'))['records']
same = lambda x, y: x == y or (isinstance(x, (int, float)) and isinstance(y, (int, float)) and abs(x - y) < 2e-5) or str(x if x is not None else '').strip() == str(y if y is not None else '').strip()
recs = rj.get('records') or []
if len(recs) < 1000: sys.exit(f'robrc file looks wrong: {len(recs)} records')   # keep last week's file

entries = {}
for r in recs:
    f = r.get('fields') or {}
    fid = str(f.get('expediente') or '').strip().upper(); a = AF.get(fid)
    base = BASE.get(fkey(fid))
    if not a or not base: continue
    now, a = a, base   # compare with his edition; 'now' is AFAC's newest
    before, after, kinds = {}, {}, []
    lat = dms(f.get('latitud_grados'), f.get('latitud_minutos'), f.get('latitud_segundos'), False)
    lon = dms(f.get('longitud_grados'), f.get('longitud_minutos'), f.get('longitud_segundos'), True)
    dm = None
    if lat is not None and lon is not None and a.get('lat') is not None and a.get('lon') is not None:
        dm = dist((lat, lon), (a['lat'], a['lon']))
        if dm > 30 and -90 <= lat <= 90 and 12 <= lat <= 34 and -120 <= lon <= -85:
            before.update(lat=a['lat'], lon=a['lon']); after.update(lat=round(lat, 6), lon=round(lon, 6)); kinds.append('position')
        else: dm = None
    E = num(f.get('elevacion_m'))
    if E is not None and a.get('elev_m') is not None and abs(E - a['elev_m']) > 1:
        before['elev_m'] = a['elev_m']; after['elev_m'] = round(E, 1); kinds.append('elevation')
    L = num(f.get('longitud_pista_a'))
    if L and a.get('len_m') and abs(L - a['len_m']) > 1:
        before['len_m'] = a['len_m']; after['len_m'] = round(L); kinds.append('length')
    o = sorted(int(num(x)) for x in [f.get('orientacion_1a'), f.get('orientacion_2a')] if num(x) is not None and 1 <= num(x) <= 36)
    ar = [x for x in (a.get('rwy') or []) if str(x).strip().isdigit()]
    if len(o) == 2 and ar and sorted(int(x) for x in ar) != o:
        before['rwy'] = a['rwy']; after['rwy'] = [str(x) for x in o]; kinds.append('runway numbers')
    d1, d0 = str(f.get('designador') or '').strip(), str(a.get('des') or '').strip()
    if d1 and d1 != d0 and re.fullmatch(r'[A-Z0-9]{3,4}', d1):
        before['des'] = a.get('des') or ''; after['des'] = d1; kinds.append('designator')
    for ks, kind in ((('lat', 'lon'), 'position'), (('elev_m',), 'elevation'), (('len_m',), 'length'), (('rwy',), 'runway numbers'), (('des',), 'designator')):
        if kind in kinds and not all(same(now.get(k), before[k]) for k in ks):   # AFAC has changed it since
            kinds.remove(kind)
            for k in ks: before.pop(k); after.pop(k)
    if kinds:
        entries[fid] = {'des': after.get('des') or d0, 'name': (a.get('name') or '').strip(), 'kinds': kinds, 'before': before, 'after': after,
                        **({'dist_m': round(dm)} if 'position' in kinds else {})}

md = rj.get('metadata') or {}
out = {'about': "Roberto Carlos Arce Félix's corrections to AFAC's aerodrome list (airports.robrc.net), used with his permission "
                 "(17-Dec-2026). Found by comparing his airports.json with AFAC's own file; applied by netlify/functions/afac.js only "
                 "while AFAC still lists the 'before' values. GeezerGeek Pilot's own reviewed runway ends (corrections.json and "
                 "approved fixes) take precedence. Not for navigation.",
       'source': 'https://airports.robrc.net/data/airports.json', 'credit': 'airports.robrc.net (Roberto Carlos Arce Félix)',
       'read': datetime.date.today().isoformat(), 'robrc_generated': md.get('generated_at'),
       'robrc_edition': his, 'afac_edition': (af.get('source') or {}).get('edition'), 'count': len(entries), 'entries': entries}
open(A.out, 'w', encoding='utf-8').write(json.dumps(out, ensure_ascii=False, indent=1) + '\n')
print(f'{len(entries)} corrections from airports.robrc.net:', ', '.join(f"{v['des']}({'/'.join(k[0] for k in v['kinds'])})" for v in entries.values()))
