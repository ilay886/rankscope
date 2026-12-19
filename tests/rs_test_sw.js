// Checks the service worker's caching rules with a pretend browser (no network).  Run:  node tests/rs_test_sw.js
const fs = require("fs"), path = require("path"), vm = require("vm"), assert = require("assert");

const origin = "http://app.test";
const handlers = {};
const store = new Map();   // cache name -> Map(url -> body)
let network = {};          // url -> body ("" = offline for that url)
let fetched = [];

const resp = (body, ok = true) => ({ ok, body, clone() { return resp(body, ok); } });
const cacheOf = (name) => {
  if (!store.has(name)) store.set(name, new Map());
  const m = store.get(name);
  return {
    async put(req, r) { m.set(req.url, r.body); },
    async keys(url, opts) {
      const base = url && url.split("?")[0];
      return [...m.keys()].filter((k) => !url || (opts && opts.ignoreSearch ? k.split("?")[0] === base : k === url)).map((k) => ({ url: k }));
    },
    async delete(req) { return m.delete(req.url); },
  };
};
const sandbox = {
  URL, Promise, console,
  location: { origin },
  self: { addEventListener: (n, f) => (handlers[n] = f), skipWaiting() {}, clients: { claim: async () => {} } },
  caches: {
    open: async (n) => cacheOf(n),
    keys: async () => [...store.keys()],
    delete: async (n) => store.delete(n),
    match: async (req) => { for (const m of store.values()) if (m.has(req.url)) return resp(m.get(req.url)); },
  },
  fetch: async (req) => {
    fetched.push(req.url);
    if (!(req.url in network)) throw new Error("offline");
    return network[req.url] === 404 ? resp("", false) : resp(network[req.url]);
  },
};
vm.runInNewContext(fs.readFileSync(path.join(__dirname, "..", "static", "sw.js"), "utf8"), sandbox);

async function get(url, method = "GET") {
  let answer;
  handlers.fetch({ request: { url, method }, respondWith: (p) => (answer = p) });
  if (answer === undefined) return undefined;   // the service worker left it to the browser
  const r = await answer;
  await new Promise((r) => setTimeout(r, 5));   // let the save finish
  return r;
}

(async () => {
  const v1 = origin + "/static/app.js?v=aaa", v2 = origin + "/static/app.js?v=bbb", plain = origin + "/static/vendor/images/marker-icon.png";
  store.set("rankscope-v2", new Map([["x", "old"]]));
  const waits = [];
  handlers.activate({ waitUntil: (p) => waits.push(p) });
  await Promise.all(waits);
  assert.deepStrictEqual([...store.keys()].filter((k) => k === "rankscope-v2"), [], "old caches are dropped on activate");

  assert.strictEqual(await get(origin + "/api/home"), undefined, "API calls are never touched");
  assert.strictEqual(await get(origin + "/"), undefined, "the page itself is never touched");
  assert.strictEqual(await get(v1, "POST"), undefined, "only GET is handled");
  assert.strictEqual(await get("https://fonts.googleapis.com/static/x?v=1"), undefined, "other sites are never touched");

  network = { [v1]: "one", [v2]: "two", [plain]: "img" };
  assert.strictEqual((await get(v1)).body, "one");
  fetched = [];
  assert.strictEqual((await get(v1)).body, "one", "a versioned file comes from the saved copy");
  assert.deepStrictEqual(fetched, [], "…without asking the server again");

  assert.strictEqual((await get(v2)).body, "two", "a new version is fetched");
  const saved = [...[...store.values()][0].keys()];
  assert.ok(saved.includes(v2) && !saved.includes(v1), "the old version of the same file is removed: " + saved);

  assert.strictEqual((await get(plain)).body, "img");
  network[plain] = "img2";
  assert.strictEqual((await get(plain)).body, "img2", "a file without a version is fetched fresh each time");
  delete network[plain];
  assert.strictEqual((await get(plain)).body, "img2", "…and comes from the saved copy when offline");

  network[origin + "/static/gone.js?v=1"] = 404;
  assert.strictEqual((await get(origin + "/static/gone.js?v=1")).ok, false);
  assert.ok(![...[...store.values()][0].keys()].some((k) => k.includes("gone.js")), "a failed answer is not saved");
  console.log("service worker: all checks passed");
})().catch((e) => { console.error("FAIL:", e.message); process.exit(1); });
