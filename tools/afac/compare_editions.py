#!/usr/bin/env python3
"""AFAC edition changes (Mexican Airstrips, 28-Dec-2026, Wayne). Run weekly by .github/workflows/airstrip-checks.yml.

Compares AFAC's list as published now (this app's afac function, ?raw=1) with the last edition kept in
tools/afac/editions/, and when something a pilot cares about changed writes:
  site/data/afac-changes.json        the report, emailed once by netlify/functions/afac-news.js
  tools/afac/editions/YYYY-MM-DD.json  this edition (one airstrip per line); build_robrc.py also uses these
  site/data/afac-latest.json         link of the newest edition: both apps' fallback when AFAC's page can't be read
Heliports are not included (the app leaves them out). Nothing is written when nothing changed.

  python3 tools/afac/compare_editions.py --afac <url|file> [--root .]
Exit 1 (nothing written) when the list can't be trusted: AFAC's page wasn't read (fallback), or the list shrank by over 10%.
"""
import argparse, datetime, glob, hashlib, json, math, os, re, sys, urllib.request

KEEP = 6   # editions kept
FIELDS = ['des', 'name', 'type', 'state', 'muni', 'svc', 'current', 'status', 'issued', 'expires', 'rwy', 'len_m', 'wid_m', 'surf', 'elev_m', 'lat', 'lon']
APP = 'https://airfield-kml-builder.netlify.app/'
MON = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()

fid = lambda s: re.sub(r'[\s-]+', ' ', str(s or '')).strip().upper()
norm = lambda s: re.sub(r'\s+', ' ', str(s if s is not None else '')).strip().upper()

def iso(edition):          # '16-Dec-2026' -> '2026-12-16'
    m = re.fullmatch(r'(\d{2})-([A-Z][a-z]{2})-(\d{4})', edition or '')
    return f'{m[3]}-{MON.index(m[2]) + 1:02d}-{m[1]}' if m and m[2] in MON else ''
def dmy(d):                # '2026-12-16' -> '16-Dec-2026'; anything else as AFAC wrote it
    m = re.fullmatch(r'(\d{4})-(\d{2})-(\d{2})', str(d or ''))
    return f'{m[3]}-{MON[int(m[2]) - 1]}-{m[1]}' if m else ('no authorization' if norm(d).startswith('SIN AUTORIZACI') else str(d or '').strip().lower() or 'not given')

def snapshot(records):
    return {fid(r['file']): {k: r.get(k) for k in FIELDS} for r in records if fid(r.get('file'))}
def save(path, meta, recs):
    with open(path, 'w', encoding='utf-8') as f:
        f.write('{"meta": ' + json.dumps(meta, ensure_ascii=False) + ',\n"records": {\n')
        f.write(',\n'.join(json.dumps(k) + ': ' + json.dumps(v, ensure_ascii=False) for k, v in recs.items()) + '\n}}\n')
def load_editions(root):   # [(iso date, data)], oldest first
    return [(os.path.basename(p)[:-5], json.load(open(p, encoding='utf-8')))
            for p in sorted(glob.glob(os.path.join(root, 'tools/afac/editions/*.json')))]

SVC = {'SERVICIO PARTICULAR': 'private use', 'SERVICIO PARTICULAR Y A TERCEROS': 'private and third-party use'}
STATUS = {'VIGENTE': 'current', 'EN TRAMITE': 'in process', 'INOPERATIVO': 'not operating', 'MILITAR': 'military'}
def surf(v):
    n = norm(v)
    if re.match(r'TERRA(C?ER)', n): return 'dirt'
    return {'ASFALTO': 'asphalt', 'CONCRETO': 'concrete', 'PASTO': 'grass', 'GRAVA': 'gravel'}.get(n, n.lower() or 'not given')
def status(r):
    s = norm(r.get('status')); base = re.sub(r'\s*\(.*', '', s)
    t = 'third-party permit in process' if 'TERCEROS' in s and 'TRAMITE' in s else STATUS.get(base, s.lower() or 'not given')
    if 'RENUNCIA' in s: t += ' (holder gave up the permit)'
    if 'FALLECIMIENTO' in s: t += ' (holder deceased)'
    c = norm(r.get('current'))
    return t + (', permit valid' if c == 'SI' else ', permit not valid' if c == 'NO' else '')
def dist(a, b):
    p1, l1, p2, l2 = map(math.radians, [a[0], a[1], b[0], b[1]])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin((l2 - l1) / 2) ** 2
    return 2 * 6371008.8 * math.asin(math.sqrt(h))
m_ft = lambda v: 'not given' if v is None else f'{v:,.10g} m ({v * 3.28084:,.0f} ft)'
rw = lambda r: '/'.join(str(x).strip().zfill(2) for x in (r.get('rwy') or []) if re.fullmatch(r'\d+', str(x).strip()))

def compare(old, new):
    G = {k: [] for k in ['third_added', 'third_removed', 'service_other', 'permit', 'runway', 'identity', 'added', 'removed']}
    who = lambda k, r: {'file': k, 'des': norm(r.get('des')), 'name': re.sub(r'\s+', ' ', r.get('name') or '').strip(), 'state': r.get('state') or ''}
    for k, b in new.items():
        a = old.get(k)
        if a is None:
            G['added'].append({**who(k, b), 'what': [SVC.get(norm(b['svc']), norm(b['svc']).lower()), status(b)]}); continue
        if norm(a['svc']) != norm(b['svc']):
            t0, t1 = 'TERCEROS' in norm(a['svc']), 'TERCEROS' in norm(b['svc'])
            g = 'third_added' if t1 and not t0 else 'third_removed' if t0 and not t1 else 'service_other'
            G[g].append({**who(k, b), 'what': [] if g != 'service_other' else [f"{norm(a['svc']).lower()} -> {norm(b['svc']).lower()}"]})
        w = []
        if norm(a['status']) != norm(b['status']) or norm(a['current']) != norm(b['current']): w.append(f'{status(a)} -> {status(b)}')
        for f, t in (('issued', 'issued'), ('expires', 'expires')):
            if norm(a[f]) != norm(b[f]): w.append(f'{t} {dmy(a[f])} -> {dmy(b[f])}')
        if w: G['permit'].append({**who(k, b), 'what': w})
        w = []
        if rw(a) != rw(b): w.append(f"runway {rw(a) or 'not given'} -> {rw(b) or 'not given'}")
        for f, t, tol in (('len_m', 'length', .5), ('wid_m', 'width', .5), ('elev_m', 'elevation', .5)):
            x, y = a[f], b[f]
            if (x is None) != (y is None) or (x is not None and abs(x - y) > tol): w.append(f'{t} {m_ft(x)} -> {m_ft(y)}')
        if surf(a['surf']) != surf(b['surf']): w.append(f"surface {surf(a['surf'])} -> {surf(b['surf'])}")
        P = [(r['lat'], r['lon']) for r in (a, b)]
        if all(v is not None for p in P for v in p):
            d = dist(*P)
            if d > 30: w.append(f"position moved {d:,.0f} m" if d < 1000 else f'position moved {d / 1000:,.1f} km')
        elif any((x is None) != (y is None) for x, y in zip(*P)): w.append('position added or removed')
        if w: G['runway'].append({**who(k, b), 'what': w})
        w = []
        if norm(a['des']) != norm(b['des']): w.append(f"designator {norm(a['des']) or 'none'} -> {norm(b['des']) or 'none'}")
        if re.sub(r'\(.*?\)', '', norm(a['name'])).strip() != re.sub(r'\(.*?\)', '', norm(b['name'])).strip(): w.append(f"name was {norm(a['name'])}")
        if w: G['identity'].append({**who(k, b), 'what': w})
    for k, a in old.items():
        if k not in new: G['removed'].append({**who(k, a), 'what': []})
    return {k: v for k, v in G.items() if v}

TITLES = [('third_added', 'Third-party service added (was private use only)'), ('third_removed', 'Third-party service removed (now private use only)'),
          ('service_other', 'Other service type changes'), ('permit', 'Permit status or dates'), ('runway', 'Runway, elevation or position'),
          ('identity', 'Designator or name'), ('added', 'New on the list'), ('removed', 'No longer on the list')]
def report(G, frm, to, note):
    L = [f'AFAC\'s aerodrome list changed: {frm} -> {to} edition.' if frm != to else f'AFAC\'s aerodrome list changed within its {to} edition.']
    if note: L += ['', note]
    for key, title in TITLES:
        if key not in G: continue
        L += ['', f'{title} ({len(G[key])})']
        for e in G[key][:80]:
            L.append(f"- {e['des'] or '(no designator)'} {e['name']}, {e['state'].title()} (permit {e['file']})" + (': ' + '; '.join(e['what']) if e['what'] else ''))
        if len(G[key]) > 80: L.append(f'- and {len(G[key]) - 80} more')
    L += ['', 'Third-party service means the permit holder may serve others by agreement; it does not make the airstrip open to the public.',
          '', f'Mexican Airstrips: {APP}', 'Values are AFAC\'s as published, before any corrections. Heliports are not included.',
          '', '--', 'Mexican Airstrips (GeezerGeek Pilot). Not for navigation.']
    return '\n'.join(L)

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--afac', required=True); ap.add_argument('--root', default='.'); A = ap.parse_args()
    if re.match(r'https?://', A.afac):
        with urllib.request.urlopen(urllib.request.Request(A.afac, headers={'User-Agent': 'GeezerGeekPilot-MexicanAirstrips (weekly)'}), timeout=180) as r: d = json.load(r)
    else: d = json.load(open(A.afac, encoding='utf-8'))
    src, new = d['source'], snapshot(d['records'])
    if not src.get('found'): sys.exit("AFAC's page wasn't read: the app is on its fallback list. Nothing compared.")
    day = iso(src.get('edition'))
    if not day: sys.exit(f"No edition date in {src.get('url')}")
    eds = load_editions(A.root)
    if not eds: sys.exit('No earlier edition in tools/afac/editions')
    last_day, last = eds[-1]
    if day < last_day: sys.exit(f'AFAC list went back from {last_day} to {day}. Nothing compared.')
    if len(new) < .9 * len(last['records']): sys.exit(f"List shrank from {len(last['records'])} to {len(new)}. Nothing written.")
    path = lambda p: os.path.join(A.root, p)
    if new == last['records'] and day == last_day: print(f"No change ({src['edition']}, {len(new)} airstrips)"); return
    G = compare(last['records'], new)
    save(path(f'tools/afac/editions/{day}.json'), {'edition': src['edition'], 'url': src['url'], 'count': len(new)}, new)
    for p in sorted(glob.glob(path('tools/afac/editions/*.json')))[:-KEEP]: os.remove(p)
    json.dump({'about': 'Newest AFAC edition seen by the weekly check; the apps\' fallback when AFAC\'s page can\'t be read.', 'url': src['url'],
               'edition': src['edition']}, open(path('site/data/afac-latest.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    if not G: print(f"New edition {src['edition']}, nothing a pilot would notice changed"); return
    text = report(G, last['meta']['edition'], src['edition'], last['meta'].get('note', ''))
    n = len({e['file'] for v in G.values() for e in v})
    out = {'id': day + '-' + hashlib.sha256(text.encode()).hexdigest()[:10], 'from': last['meta']['edition'], 'to': src['edition'],
           'made': datetime.date.today().isoformat(), 'airstrips': n, 'subject': f"AFAC list {src['edition']}: {n} airstrip{'s' if n != 1 else ''} changed",
           'text': text, 'changes': G}
    json.dump(out, open(path('site/data/afac-changes.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(text)

if __name__ == '__main__': main()
