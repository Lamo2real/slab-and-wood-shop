// Runs before every request, on every address. Tells the function which host and path the visitor used,
// and proves with a secret that the request came through CloudFront.
import cf from 'cloudfront';
const kvs = cf.kvs();
async function handler(event) {
  const r = event.request, h = r.headers, n = h['content-length'];
  // A picture above this size never reaches the function (Lambda's own limit), so answer here in plain Swedish.
  if (r.uri === '/api/upload' && n && Number(n.value) > 4400000)
    return { statusCode: 413, statusDescription: 'Payload Too Large',
      headers: { 'content-type': { value: 'application/json' }, 'cache-control': { value: 'no-store' } },
      body: '{"error":"Filen är för stor"}' };
  delete h['x-origin-verify']; // a visitor's own value must never get through
  h['x-viewer-host'] = { value: h.host.value };
  h['x-viewer-uri'] = { value: r.uri };
  // Missing before the first deploy is finished: the function then answers 403.
  try { h['x-origin-verify'] = { value: await kvs.get('origin') }; } catch (e) {}
  return r;
}
