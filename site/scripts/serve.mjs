// Serve dist/ as GitHub Pages will: under /Icebrewer/, with 404.html.
//     node scripts/serve.mjs [port]
import { createReadStream, statSync } from 'node:fs';
import { createServer } from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const BASE = '/Icebrewer/';
const dist = path.join(path.dirname(fileURLToPath(import.meta.url)), '../dist');
const TYPES = {
  '.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.json': 'application/json',
  '.xml': 'application/xml', '.txt': 'text/plain; charset=utf-8', '.svg': 'image/svg+xml', '.png': 'image/png',
  '.jpg': 'image/jpeg', '.webp': 'image/webp', '.woff2': 'font/woff2', '.woff': 'font/woff', '.mp4': 'video/mp4',
  '.vtt': 'text/vtt; charset=utf-8', '.wasm': 'application/wasm',
};
const size = (file) => {
  try {
    const found = statSync(file);
    return found.isFile() ? found.size : null;
  } catch {
    return null;
  }
};

createServer((request, response) => {
  let address;
  try {
    address = decodeURIComponent(new URL(request.url, 'http://x').pathname);
  } catch {
    address = '';
  }
  if (address === '/' || address === BASE.slice(0, -1)) {
    response.writeHead(301, { Location: BASE }).end();
    return;
  }
  let file = address.startsWith(BASE) ? path.join(dist, address.slice(BASE.length)) : null;
  if (file && file !== dist && !file.startsWith(dist + path.sep) && file !== dist + path.sep) file = null;
  if (file && address.endsWith('/')) file = path.join(file, 'index.html');
  let status = 200;
  let length = file && size(file);
  if (length === null) {
    status = 404;
    file = path.join(dist, '404.html');
    length = size(file) ?? 0;
  }
  const headers = { 'Content-Type': TYPES[path.extname(file)] ?? 'application/octet-stream', 'Accept-Ranges': 'bytes' };
  let part;
  // A video asks for parts of its file.
  // "bytes=0-1", "bytes=100-" and, for the last bytes, "bytes=-100".
  const range = status === 200 && /^bytes=(\d*)-(\d*)$/.exec(request.headers.range ?? '');
  const first = range && (range[1] ? Number(range[1]) : length - Math.min(Number(range[2]), length));
  if (range && (range[1] || Number(range[2])) && first < length) {
    part = { start: first, end: range[1] ? Math.min(Number(range[2] || length - 1), length - 1) : length - 1 };
    status = 206;
    headers['Content-Range'] = `bytes ${part.start}-${part.end}/${length}`;
    length = part.end - part.start + 1;
  }
  response.writeHead(status, { ...headers, 'Content-Length': length });
  if (request.method === 'HEAD' || !length) response.end();
  else createReadStream(file, part).on('error', () => response.destroy()).pipe(response);
}).listen(Number(process.argv[2] ?? 8791), '127.0.0.1', function () {
  console.log(`http://127.0.0.1:${this.address().port}${BASE}`);
});
