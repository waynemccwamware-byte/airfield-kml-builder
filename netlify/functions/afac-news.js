// Mexican Airstrips (28-Dec-2026, Wayne): emails the weekly AFAC edition report once.
// The report is site/data/afac-changes.json, written by tools/afac/compare_editions.py in the weekly airstrip-checks
// Action and bundled with this function on each deploy. The caller supplies nothing but the report's id, so nobody can
// make this send other text, or send a report twice.
//
//   GET  /.netlify/functions/afac-news                  { id, subject, sent }: is this report out yet?
//   POST /.netlify/functions/afac-news?id=ID            email it if it hasn't been (409 while an older deploy is still up)
//   GET  /.netlify/functions/afac-news?send=1           deploy previews only: email it once, marked [preview], to Wayne only
//
// Env vars (Netlify site settings): RESEND_API_KEY (already set for fixes.js); AFAC_NOTIFY_TO, optional, comma-separated
// recipients (default Wayne); FIX_FROM, optional sender. Each recipient gets a separate email, so addresses aren't shared.
// Storage: Netlify Blobs as in fixes.js; store "afac-news" ("afac-news-test" on previews), one key per report and recipient.
const crypto = require('crypto');
let NEWS = null;
try { NEWS = require('../../site/data/afac-changes.json'); } catch (e) { NEWS = null; }
const WAYNE = ['waynemcc', 'wamware.com'].join('@');
const json = (code, obj) => ({ statusCode: code, headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' }, body: JSON.stringify(obj) });

function blobsEnv(event, store){
  if (!event.blobs) throw new Error('Netlify Blobs not available to this function');
  const ctx = JSON.parse(Buffer.from(event.blobs, 'base64').toString('utf8')), url = ctx.uncachedEdgeURL || ctx.url, site = (event.headers || {})['x-nf-site-id'];
  if (!url || !ctx.token || !site) throw new Error('Netlify Blobs context incomplete');
  return { url, token: ctx.token, site, store };
}
const blobUrl = (env, key) => new URL(`/${env.site}/site:${env.store}/${encodeURIComponent(key)}`, env.url).toString();
async function has(env, key){
  const r = await fetch(blobUrl(env, key), { headers: { authorization: `Bearer ${env.token}` } });
  if (r.status === 404) return false;
  if (!r.ok) throw new Error('read failed: HTTP ' + r.status);
  return true;
}
async function put(env, key, obj){
  const r = await fetch(blobUrl(env, key), { method: 'PUT', headers: { authorization: `Bearer ${env.token}` }, body: JSON.stringify(obj) });
  if (!r.ok) throw new Error('store failed: HTTP ' + r.status);
}

exports.handler = async (event) => {
  const q = event.queryStringParameters || {}, host = (event.headers || {}).host || '', preview = /^deploy-preview-|--/.test(host);
  try {
    if (!NEWS || !NEWS.id) return json(200, { id: null, sent: true, note: 'no report yet' });
    const env = blobsEnv(event, preview ? 'afac-news-test' : 'afac-news');
    const to = preview ? [WAYNE] : [...new Set((process.env.AFAC_NOTIFY_TO || WAYNE).split(',').map(s => s.trim()).filter(Boolean))];
    const keyOf = a => `${NEWS.id}-${crypto.createHash('sha256').update(a.toLowerCase()).digest('hex').slice(0, 12)}`;
    const left = []; for (const a of to) if (!await has(env, keyOf(a))) left.push(a);
    const post = event.httpMethod === 'POST';
    if (!post && !(event.httpMethod === 'GET' && preview && q.send === '1')) return json(200, { id: NEWS.id, subject: NEWS.subject, sent: !left.length });
    if (post && q.id !== NEWS.id) return json(409, { error: 'this deploy has another report', id: NEWS.id });
    if (!left.length) return json(200, { id: NEWS.id, sent: true, note: 'already sent' });
    const key = process.env.RESEND_API_KEY;
    if (!key) return json(502, { error: 'RESEND_API_KEY is not set' });
    for (const a of left){
      const r = await fetch('https://api.resend.com/emails', { method: 'POST',
        headers: { Authorization: `Bearer ${key}`, 'Content-Type': 'application/json', 'Idempotency-Key': (preview ? 'preview-' : '') + keyOf(a) },
        body: JSON.stringify({ from: process.env.FIX_FROM || 'Mexican Airstrips <fixes@alerts.wamware.com>', to: [a], subject: (preview ? '[preview] ' : '') + NEWS.subject, text: NEWS.text }) });
      if (!r.ok) return json(502, { error: 'email failed: HTTP ' + r.status });
      await put(env, keyOf(a), { at: new Date().toISOString() });
    }
    return json(200, { id: NEWS.id, sent: true, emails: left.length });
  } catch (e){ return json(502, { error: String(e && e.message || e) }); }
};
