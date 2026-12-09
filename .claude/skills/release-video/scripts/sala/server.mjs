// Local room server (127.0.0.1 only): node sala/server.mjs  ->  http://127.0.0.1:4173
import http from 'http'; import fs from 'fs'; import path from 'path'; import { fileURLToPath } from 'url';
const dir = path.dirname(fileURLToPath(import.meta.url));
const statusFile = path.join(dir, 'status.json');
const port = process.env.PORT || 4173;
const read = () => { try { return fs.readFileSync(statusFile, 'utf8'); } catch { return '{"agents":{},"log":[]}'; } };
http.createServer((req, res) => {
  if (req.url.startsWith('/api/status')) { res.setHeader('Content-Type', 'application/json'); res.setHeader('Cache-Control', 'no-store'); return res.end(read()); }
  res.setHeader('Content-Type', 'text/html; charset=utf-8'); res.end(fs.readFileSync(path.join(dir, 'index.html')));
}).listen(port, '127.0.0.1', () => console.log(`Sala en http://127.0.0.1:${port}`));
