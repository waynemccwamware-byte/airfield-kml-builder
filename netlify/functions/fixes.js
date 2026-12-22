// Mexican Airstrips v1.74–v1.75 (16-Dec-2026, Wayne): runway fixes sent from the apps' "Send fix" pop-up, kept for Wayne's review.
// Used by the shared site/airstrip-checks.js (Mexican Airstrips and Planning Emergency Airstrips) and site/review/.
//
//   POST /.netlify/functions/fixes                      a pilot's proposed runway ends (JSON) -> { id }
//   GET  /.netlify/functions/fixes?op=corrections       the fixes Wayne approved (airstrip-checks.js merges them over data/corrections.json)
//   GET  /.netlify/functions/fixes?op=list&key=K        every submission, newest first (Wayne's review page)
//   POST /.netlify/functions/fixes?op=decide&key=K      { id, decision: 'approve' | 'reject', remark } (review page)
//
// K is the FIX_REVIEW_KEY environment variable (Netlify site settings); without it the review calls refuse.
// v1.75: each new fix emails Wayne (FIX_NOTIFY_TO, default waynemcc@wamware.com) through Resend with RESEND_API_KEY,
// the way Tracking Piston GA Accidents sends its pings (alerts.wamware.com is verified in Resend; sender
// fixes@alerts.wamware.com, or FIX_FROM). At most 20 emails a day (Resend's free plan allows 100 a day across the account).
// The email links to the review page without the key; a failed email never loses the fix (it stays on the review page).
// v1.76 (16-Dec-2026, Wayne: a stale list after Approve/Reject led to a wrong click): no hand-kept index or approved list.
// The review list is read straight from storage (every key fix-…, by the Blobs list call); the corrections the apps read
// are rebuilt from all fix-… records each time you decide; reads use Netlify's uncached URL when the function has it.
// A decided fix is locked: decide answers 409 unless the page sends change:true ("Change decision").
// Storage: Netlify Blobs over its REST interface, as pack.js does (no npm). Deploy previews use the store "fixes-test",
// so trying a preview never touches the public list. Nothing a pilot sends shows in the apps until Wayne approves it.

const MAX_BODY = 4000;
const HOWS = ['landed', 'imagery', 'photo', 'local', 'other'];
const cors = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Methods': 'GET, POST, OPTIONS', 'Access-Control-Allow-Headers': 'Content-Type' };
const json = (code, obj, extra) => ({ statusCode: code, headers: Object.assign({ 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' }, cors, extra || {}), body: JSON.stringify(obj) });

function blobsEnv(event, store){
  if (!event.blobs) throw new Error('Netlify Blobs not available to this function');
  const ctx = JSON.parse(Buffer.from(event.blobs, 'base64').toString('utf8'));
  const url = ctx.uncachedEdgeURL || ctx.url, token = ctx.token;
  const site = (event.headers || {})['x-nf-site-id'];
  if (!url || !token || !site) throw new Error('Netlify Blobs context incomplete');
  return { url, token, site, store };
}
const blobUrl = (env, key) => new URL(`/${env.site}/site:${env.store}/${encodeURIComponent(key)}`, env.url).toString();
async function bput(env, key, obj){
  const r = await fetch(blobUrl(env, key), { method: 'PUT', headers: { authorization: `Bearer ${env.token}` }, body: JSON.stringify(obj) });
  if (!r.ok) throw new Error('store failed: HTTP ' + r.status);
}
async function blist(env, prefix){   // keys in the store starting with prefix (Blobs list call, paged by cursor)
  const keys = []; let cursor = '';
  for (let n = 0; n < 50; n++){
    const u = new URL(`/${env.site}/site:${env.store}`, env.url); u.searchParams.set('prefix', prefix); if (cursor) u.searchParams.set('cursor', cursor);
    const r = await fetch(u.toString(), { headers: { authorization: `Bearer ${env.token}` } });
    if (!r.ok) throw new Error('list failed: HTTP ' + r.status);
    const j = await r.json();
    (j.blobs || []).forEach(b => keys.push(b.key));
    if (!j.next_cursor) break; cursor = j.next_cursor;
  }
  return keys;
}
async function allFixes(env){   // every fix-… record, newest first (ids start with the UTC time)
  const keys = (await blist(env, 'fix-')).sort().reverse().slice(0, 300), out = [];
  for (let i = 0; i < keys.length; i += 8){ (await Promise.all(keys.slice(i, i + 8).map(k => bget(env, k, null)))).forEach(x => x && out.push(x)); }
  return out.sort((a, b) => (b.at || '').localeCompare(a.at || '') || b.id.localeCompare(a.id));
}
function approvedEntry(s){
  const how = { landed: 'pilot landed there', imagery: 'satellite imagery', photo: 'photo', local: 'local knowledge', other: 'other' }[s.how] || s.how;
  const hw = { landed: 'el piloto aterrizó ahí', imagery: 'imagen de satélite', photo: 'foto', local: 'conocimiento local', other: 'otro' }[s.how] || s.how;
  return { file: s.file, des: s.des, name: s.name, kind: 'runway-ends', afac_before: s.afac, runway_ends: s.ends,
    summary_en: `Runway ends placed by a pilot in ${s.app || 'the app'}: about ${s.len_m.toLocaleString('en-US')} m on ${Math.round(s.hdg_true)}° true.` + (s.note ? ` "${s.note}"` : '') + (s.remark ? ` Reviewer: ${s.remark}` : ''),
    summary_es: `Extremos de pista colocados por un piloto en ${s.app || 'la app'}: unos ${s.len_m.toLocaleString('en-US')} m con rumbo ${Math.round(s.hdg_true)}° verdadero.` + (s.note ? ` "${s.note}"` : '') + (s.remark ? ` Revisor: ${s.remark}` : ''),
    basis: `Sent from the app (${how} / ${hw})${s.by ? ' by ' + s.by : ''}, ${s.at.slice(0, 10)}; reviewed`, confirmed_by: 'Wayne McClelland', date: (s.decided || '').slice(0, 10), source: 'app', fix_id: s.id };
}
async function bget(env, key, dflt){
  const r = await fetch(blobUrl(env, key), { headers: { authorization: `Bearer ${env.token}` } });
  if (r.status === 404) return dflt;
  if (!r.ok) throw new Error('read failed: HTTP ' + r.status);
  try { return JSON.parse(await r.text()); } catch (e){ return dflt; }
}

const R = 6371008.8, rad = d => d * Math.PI / 180;
const dist = (a, b) => { const [la1, lo1, la2, lo2] = [a[0], a[1], b[0], b[1]].map(rad); const h = Math.sin((la2 - la1) / 2) ** 2 + Math.cos(la1) * Math.cos(la2) * Math.sin((lo2 - lo1) / 2) ** 2; return 2 * R * Math.asin(Math.min(1, Math.sqrt(h))); };
const brg = (a, b) => { const [la1, lo1, la2, lo2] = [a[0], a[1], b[0], b[1]].map(rad); const y = Math.sin(lo2 - lo1) * Math.cos(la2), x = Math.cos(la1) * Math.sin(la2) - Math.sin(la1) * Math.cos(la2) * Math.cos(lo2 - lo1); return (Math.atan2(y, x) * 180 / Math.PI + 360) % 360; };
const str = (v, n) => String(v == null ? '' : v).replace(/[\u0000-\u001f]/g, ' ').trim().slice(0, n);
const okPt = p => Array.isArray(p) && p.length === 2 && p.every(v => typeof v === 'number' && isFinite(v)) && p[0] > 14 && p[0] < 33.5 && p[1] > -119 && p[1] < -86;
const today = () => new Date().toISOString().slice(0, 10);
const HOW_EN = { landed: 'landed there', imagery: 'satellite imagery', photo: 'photo or video', local: 'local knowledge', other: 'other' };
const dmy = iso => { const M = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'], m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || ''); return m ? `${m[3]}-${M[+m[2] - 1]}-${m[1]}` : ''; };
async function notify(s, host, test){
  const key = process.env.RESEND_API_KEY;
  if (!key) return 'not set up (RESEND_API_KEY)';
  const to = process.env.FIX_NOTIFY_TO || ['waynemcc', 'wamware.com'].join('@');
  const review = `https://${host}/review/`, open = `https://${host}/?afac=${encodeURIComponent(s.file)}&des=${encodeURIComponent(s.des)}&name=${encodeURIComponent(s.name)}`;
  const text = [`A runway fix was sent for review${test ? ' (deploy preview: test list)' : ''}.`, '',
    `Airstrip: ${s.des} ${s.name} (AFAC permit ${s.file})`,
    `Proposed: about ${s.len_m.toLocaleString('en-US')} m on ${Math.round(s.hdg_true)} deg true`,
    `Ends: ${s.ends.map(p => p[0].toFixed(6) + ', ' + p[1].toFixed(6)).join(' / ')}`,
    `AFAC lists: ${s.afac.lat != null ? s.afac.lat.toFixed(6) + ', ' + s.afac.lon.toFixed(6) : '-'}, RWY ${(s.afac.rwy || []).join('/') || '-'}, ${s.afac.len_m ?? '-'} m`,
    `How they know: ${HOW_EN[s.how] || s.how}`, s.note ? `Note: ${s.note}` : '', s.by ? `From: ${s.by}` : '', `App: ${s.app || '-'}, ${dmy(s.at)}`, '',
    `Review it (your review link with the key): ${review}`, `Open the airstrip: ${open}`, '', '--', 'Mexican Airstrips (GeezerGeek Pilot). Not for navigation.'].filter(l => l !== '').join('\n');
  try {
    const r = await fetch('https://api.resend.com/emails', { method: 'POST', headers: { Authorization: `Bearer ${key}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ from: process.env.FIX_FROM || 'Mexican Airstrips <fixes@alerts.wamware.com>', to: [to], subject: `${test ? '[preview] ' : ''}Runway fix to review: ${s.des} ${s.name}`.slice(0, 200), text }) });
    if (r.ok) return 'sent';
    let why = ''; try { why = (await r.json()).message || ''; } catch (e){}
    return `failed (HTTP ${r.status}${why ? ': ' + why : ''})`;
  } catch (e){ return 'failed (' + String(e && e.message || e) + ')'; }
}

exports.handler = async (event) => {
  if (event.httpMethod === 'OPTIONS') return { statusCode: 204, headers: cors, body: '' };
  const q = event.queryStringParameters || {}, host0 = (event.headers || {}).host || '',
    host = host0 === 'geezer-geek-pilot-control-panel.netlify.app' ? 'airfield-kml-builder.netlify.app' : host0;   // v1.92: passed through by the Control Panel (full screen); emails link to this app's own address
  const store = /^deploy-preview-|--/.test(host) ? 'fixes-test' : 'fixes';
  const keyOk = () => !!process.env.FIX_REVIEW_KEY && q.key === process.env.FIX_REVIEW_KEY;
  try {
    const env = blobsEnv(event, store);

    if (event.httpMethod === 'GET' && q.op === 'corrections'){   // only the approved fixes; the page merges them over data/corrections.json
      const approved = await bget(env, 'approved', []);
      return json(200, { version: 2, updated: today(), entries: approved }, { 'Cache-Control': 'public, max-age=60' });
    }

    if (event.httpMethod === 'GET' && q.op === 'list'){
      if (!keyOk()) return json(403, { error: 'review key missing or wrong' });
      return json(200, { store, items: await allFixes(env) });
    }

    if (event.httpMethod === 'POST' && q.op === 'decide'){
      if (!keyOk()) return json(403, { error: 'review key missing or wrong' });
      const b = JSON.parse(event.body || '{}'), id = str(b.id, 60);
      const s = await bget(env, 'fix-' + id, null); if (!s) return json(404, { error: 'no such submission' });
      if (!['approve', 'reject'].includes(b.decision)) return json(400, { error: 'decision must be approve or reject' });
      if (s.status !== 'pending' && !b.change) return json(409, { error: `already ${s.status} on ${s.decided ? s.decided.slice(0, 10) : '?'}; use Change decision to change it`, status: s.status, decided: s.decided, remark: s.remark || '' });
      s.status = b.decision === 'approve' ? 'approved' : 'rejected'; s.decided = new Date().toISOString(); s.remark = str(b.remark, 500);
      await bput(env, 'fix-' + id, s);
      // rebuild the approved list from every fix record (this one from memory): the newest approved fix per airstrip
      const all = (await allFixes(env)).map(x => x.id === s.id ? s : x), byFile = new Map();
      all.filter(x => x.status === 'approved').sort((p, q2) => (p.decided || '').localeCompare(q2.decided || '')).forEach(x => byFile.set(x.file, approvedEntry(x)));
      await bput(env, 'approved', [...byFile.values()]);
      return json(200, { ok: true, status: s.status });
    }

    if (event.httpMethod === 'POST'){
      if ((event.body || '').length > MAX_BODY) return json(413, { error: 'too large' });
      let b; try { b = JSON.parse(event.body || '{}'); } catch (e){ return json(400, { error: 'not JSON' }); }
      const file = str(b.file, 24), afac = b.afac || {};
      if (!file) return json(400, { error: 'no AFAC permit file' });
      if (!Array.isArray(b.ends) || b.ends.length !== 2 || !b.ends.every(okPt)) return json(400, { error: 'runway ends missing or outside Mexico' });
      const len = dist(b.ends[0], b.ends[1]);
      if (len < 100 || len > 5000) return json(400, { error: 'runway length out of range (100 m to 5 km)' });
      if (typeof afac.lat === 'number' && typeof afac.lon === 'number'){
        const mid = [(b.ends[0][0] + b.ends[1][0]) / 2, (b.ends[0][1] + b.ends[1][1]) / 2];
        if (dist(mid, [afac.lat, afac.lon]) > 25000) return json(400, { error: 'runway more than 25 km from AFAC\'s point' });
      }
      const id = new Date().toISOString().replace(/[-:.TZ]/g, '').slice(0, 14) + '-' + Math.random().toString(36).slice(2, 8);
      const s = { id, at: new Date().toISOString(), status: 'pending', file, des: str(b.des, 12), name: str(b.name, 120),
        afac: { lat: afac.lat ?? null, lon: afac.lon ?? null, rwy: Array.isArray(afac.rwy) ? afac.rwy.slice(0, 4).map(x => str(x, 6)) : [], len_m: typeof afac.len_m === 'number' ? afac.len_m : null },
        ends: b.ends, len_m: Math.round(len), hdg_true: Math.round(brg(b.ends[0], b.ends[1]) % 180 * 10) / 10,
        how: HOWS.includes(b.how) ? b.how : 'other', note: str(b.note, 1000), by: str(b.by, 120), app: str(b.app, 60) };
      await bput(env, 'fix-' + id, s);
      // v1.75: email Wayne (at most 20 a day; the fix is kept either way)
      const day = id.slice(0, 8), sentToday = (await blist(env, 'fix-' + day).catch(() => [])).length;
      s.emailed = sentToday <= 20 ? await notify(s, host, store !== 'fixes') : 'skipped (over 20 today)';
      await bput(env, 'fix-' + id, s);
      return json(200, { ok: true, id });
    }
    return json(405, { error: 'method not allowed' });
  } catch (e){
    return json(502, { error: String(e && e.message || e) });
  }
};
