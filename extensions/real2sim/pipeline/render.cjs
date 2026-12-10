const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const crypto = require('node:crypto');
const { chromium } = require('playwright');
const hash = bytes => crypto.createHash('sha256').update(bytes).digest('hex');
const args = process.argv.slice(2);
const option = key => args[args.indexOf(key) + 1];

async function main() {
  const run = path.resolve(option('--run')), root = path.join(run, 'scene');
  const output = path.resolve(option('--output'));
  if (fs.existsSync(output)) throw new Error('Capture output must be new');
  const profile = JSON.parse(fs.readFileSync(path.join(root, 'profile.json')));
  const times = option('--times').split(',').map(Number);
  if (!times.length || times.some(t => !Number.isFinite(t) || t < 0 || t >= profile.duration_sec)) {
    throw new Error('Capture times must lie within the video timeline');
  }
  fs.mkdirSync(output, { recursive: true });
  const files = {};
  function walk(folder) {
    for (const entry of fs.readdirSync(folder, { withFileTypes: true })) {
      const file = path.join(folder, entry.name);
      if (entry.isSymbolicLink()) throw new Error('Scene assets must be regular files');
      if (entry.isDirectory()) walk(file);
      else files[path.relative(root, file).split(path.sep).join('/')] = hash(fs.readFileSync(file));
    }
  }
  walk(root);
  const errors = [], external = [], states = [];
  const mime = { '.js': 'text/javascript', '.html': 'text/html', '.json': 'application/json',
    '.png': 'image/png', '.jpg': 'image/jpeg', '.glb': 'model/gltf-binary' };
  const server = http.createServer((req, res) => {
    let file;
    try {
      const pathname = decodeURIComponent(new URL(req.url, 'http://localhost').pathname);
      file = path.resolve(root, '.' + (pathname === '/' ? '/index.html' : pathname));
      if (!file.startsWith(root + path.sep)) { res.writeHead(403); return res.end(); }
      if (pathname === '/favicon.ico') { res.writeHead(204); return res.end(); }
    } catch { res.writeHead(400); return res.end(); }
    fs.readFile(file, (error, data) => {
      res.writeHead(error ? 404 : 200, { 'Content-Type': mime[path.extname(file)] || 'application/octet-stream' });
      res.end(error ? 'Not found' : data);
    });
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const origin = `http://127.0.0.1:${server.address().port}`;
  let browser;
  try {
    browser = await chromium.launch({ headless: true,
      ...(process.env.CHROMIUM_EXECUTABLE ? { executablePath: process.env.CHROMIUM_EXECUTABLE } : {}),
      args: ['--no-sandbox', '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'] });
    const page = await browser.newPage({ viewport: { width: profile.width, height: profile.height }, deviceScaleFactor: 1 });
    page.on('pageerror', error => errors.push(String(error)));
    page.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
    await page.route('**/*', route => {
      const url = route.request().url();
      if (url.startsWith(origin + '/') || url.startsWith('data:') || url.startsWith('blob:')) return route.continue();
      external.push(url); return route.abort();
    });
    await page.goto(origin + '/?capture=1');
    await page.waitForFunction(() => window.sceneReady === true, null, { timeout: 60000 });
    await page.waitForLoadState('networkidle');
    for (const t of times) {
      states.push({ time_sec: t, ...await page.evaluate(t => window.renderAt(t), t) });
      await page.locator('canvas').screenshot({ path: path.join(output, `frame-${t}.png`) });
    }
    await page.evaluate(t => window.renderAt(t), times[0]);
    const first = await page.locator('canvas').screenshot();
    await page.evaluate(t => window.renderAt(t), times.at(-1));
    await page.evaluate(t => window.renderAt(t), times[0]);
    const repeatable = first.equals(await page.locator('canvas').screenshot());
    let count = 0;
    if (args.includes('--video')) {
      const frames = path.join(output, 'video-frames'); fs.mkdirSync(frames);
      for (let i = 0; i < profile.frame_count; i++) {
        await page.evaluate(t => window.renderAt(t), i / profile.fps);
        await page.locator('canvas').screenshot({ path: path.join(frames, `${String(i).padStart(6, '0')}.png`) });
        count++;
      }
    }
    const result = { files, errors, external_requests: external, repeatable, states, rendered_frames: count,
      ok: !errors.length && !external.length && repeatable && states.every(s => s.meshes > 0 && s.transforms_finite) };
    fs.writeFileSync(path.join(output, 'runtime.json'), JSON.stringify(result, null, 2));
    if (!result.ok) throw new Error('Scene runtime checks failed; see runtime.json');
  } finally {
    if (browser) await browser.close();
    await new Promise(resolve => server.close(resolve));
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
