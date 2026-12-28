import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const PUBLIC_DIR = path.join(__dirname, "public");
const DATA_PATH = path.join(__dirname, "data", "dashboard.json");
const PORT = Number(process.env.PORT || 8790);
const HOST = process.env.HOST || "127.0.0.1";
const cache = { data: null, at: 0, ttl: 30_000 };

function loadDashboard(force = false) {
  const now = Date.now();
  if (!force && cache.data && now - cache.at < cache.ttl) return cache.data;
  if (!fs.existsSync(DATA_PATH)) return null;
  try {
    const data = JSON.parse(fs.readFileSync(DATA_PATH, "utf8"));
    if (data && data.mode === "live" && Array.isArray(data.baskets) && data.baskets.length > 0) {
      cache.data = data;
      cache.at = now;
      return data;
    }
  } catch (err) {
    console.warn("[theme-radar] dashboard unreadable:", err.message);
  }
  return null;
}

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".ico": "image/x-icon",
  ".woff2": "font/woff2",
};

function sendJson(res, status, obj) {
  const body = JSON.stringify(obj);
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
    "Content-Length": Buffer.byteLength(body),
    "X-Content-Type-Options": "nosniff",
  });
  res.end(body);
}

function serveIndex(res) {
  const data = loadDashboard();
  if (!data) {
    res.writeHead(503, { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" });
    res.end("dashboard.json is missing or invalid. Run the pipeline first.");
    return;
  }
  let html = fs.readFileSync(path.join(PUBLIC_DIR, "index.html"), "utf8");
  const payload = JSON.stringify(data).replace(/</g, "\\u003c");
  html = html.replace("__INITIAL_DATA__", payload);
  res.writeHead(200, {
    "Content-Type": "text/html; charset=utf-8",
    "Cache-Control": "no-cache, no-store, must-revalidate",
    "Content-Length": Buffer.byteLength(html),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
  });
  res.end(html);
}

function serveStatic(req, res, pathname) {
  let rel;
  try {
    rel = decodeURIComponent(pathname);
  } catch {
    res.writeHead(400);
    res.end("Bad request");
    return;
  }
  if (rel === "/") rel = "/index.html";
  const filePath = path.resolve(PUBLIC_DIR, `.${rel}`);
  if (!filePath.startsWith(PUBLIC_DIR + path.sep) && filePath !== PUBLIC_DIR) {
    res.writeHead(403);
    res.end("Forbidden");
    return;
  }
  fs.stat(filePath, (err, stat) => {
    if (err || !stat.isFile()) {
      res.writeHead(404, { "Content-Type": "text/plain; charset=utf-8" });
      res.end("Not found");
      return;
    }
    const ext = path.extname(filePath).toLowerCase();
    res.writeHead(200, {
      "Content-Type": MIME[ext] || "application/octet-stream",
      "Cache-Control": ext === ".html" ? "no-cache" : "public, max-age=60",
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
    });
    if (req.method === "HEAD") {
      res.end();
      return;
    }
    fs.createReadStream(filePath).pipe(res);
  });
}

const server = http.createServer((req, res) => {
  try {
    const url = new URL(req.url || "/", `http://${req.headers.host || "localhost"}`);
    const pathname = url.pathname;
    if (pathname === "/api/health") {
      const data = loadDashboard();
      return sendJson(res, data ? 200 : 503, {
        ok: Boolean(data),
        mode: data?.mode || null,
        asOf: data?.asOf || null,
        generatedAt: data?.generatedAt || null,
        version: data?.version || null,
        baskets: data?.baskets?.length || 0,
      });
    }
    if (pathname === "/api/dashboard") {
      const data = loadDashboard();
      return data ? sendJson(res, 200, data) : sendJson(res, 503, { ok: false, message: "dashboard.json is missing or invalid" });
    }
    if (pathname === "/api/refresh") {
      if (req.method !== "POST") return sendJson(res, 405, { ok: false, message: "Use POST" });
      const data = loadDashboard(true);
      if (!data) return sendJson(res, 503, { ok: false, message: "dashboard.json 不可读；请先运行数据管线" });
      return sendJson(res, 200, { ok: true, message: "已重新读取 dashboard.json；重新抓取数据请运行 pipeline 脚本", asOf: data.asOf, generatedAt: data.generatedAt });
    }
    if (pathname.startsWith("/api/")) return sendJson(res, 404, { ok: false, message: "Not found" });
    if (req.method !== "GET" && req.method !== "HEAD") {
      res.writeHead(405, { "Content-Type": "text/plain; charset=utf-8" });
      res.end("Method not allowed");
      return;
    }
    if (pathname === "/" || pathname === "/index.html") return serveIndex(res);
    return serveStatic(req, res, pathname);
  } catch (err) {
    console.error("[theme-radar] server error", err);
    sendJson(res, 500, { ok: false, message: "Internal server error" });
  }
});

server.listen(PORT, HOST, () => {
  console.log(`[theme-radar] http://${HOST}:${PORT}`);
  console.log(`[theme-radar] data: ${DATA_PATH}`);
});

process.on("SIGINT", () => {
  server.close(() => process.exit(0));
});
process.on("SIGTERM", () => {
  server.close(() => process.exit(0));
});
