"""Write access to the user's own website, so RankScope can apply SEO fixes itself.

WordPress: REST API + an Application Password (+ the small RankScope Connector plugin for SEO fields & schema).
Shopify:   Admin GraphQL API (Dev Dashboard app client id/secret, or an existing shpat_ token).
Wix:       Wix REST API key (SEO APIs: item SEO tags for pages, products and blog posts).
"""
import json
import re
import time
from urllib.parse import urlparse

import httpx

from . import db, netsafe, secretbox

http = netsafe.client(timeout=40, follow_redirects=True, headers={"User-Agent": "RankScope/1.0"})


class CMSError(Exception):
    pass


def _raise(r: httpx.Response, what: str):
    if r.status_code in (401, 403):
        raise CMSError(f"{what}: the website refused the login ({r.status_code}). Check the details in Autopilot → Website connection.")
    if r.status_code >= 400:
        try:
            msg = r.json().get("message") or r.json().get("errors") or r.text[:200]
        except Exception:  # noqa: BLE001
            msg = r.text[:200]
        raise CMSError(f"{what}: {r.status_code} {msg}")


def detect(domain: str) -> str:
    try:
        r = http.get(f"https://{domain}/", timeout=20)
        html = r.text[:400000]
    except httpx.HTTPError:
        return "other"
    if re.search(r"wp-content|wp-includes|/wp-json/", html, re.I):
        return "wordpress"
    if re.search(r"cdn\.shopify\.com|Shopify\.theme|myshopify\.com", html, re.I):
        return "shopify"
    if re.search(r"wixstatic\.com|_wixCssImports|wix-warmup-data|X-Wix", html + str(r.headers), re.I):
        return "wix"
    return "other"


def get_conn(pid: int) -> dict | None:
    row = db.query_one("SELECT * FROM site_connections WHERE project_id=?", (pid,))
    if not row:
        return None
    return {**row, "data": secretbox.reveal_conn(json.loads(row["data"] or "{}"))}


def client(pid: int):
    c = get_conn(pid)
    if not c:
        return None
    return {"wordpress": WordPress, "shopify": Shopify, "wix": Wix}[c["platform"]](c["data"], pid)


def _path(url: str) -> str:
    return urlparse(url).path.rstrip("/") or "/"


# =============================================================================================
class WordPress:
    name = "WordPress"
    can = {"title", "description", "alt", "schema", "content"}

    def __init__(self, d: dict, pid: int | None = None):
        self.base = d["url"].rstrip("/")
        self.auth = (d["user"], d["password"].replace(" ", ""))
        self._plugin = None

    def _req(self, method, path, **kw):
        r = http.request(method, f"{self.base}/wp-json{path}", auth=self.auth, **kw)
        _raise(r, "WordPress")
        return r.json()

    def test(self) -> dict:
        me = self._req("GET", "/wp/v2/users/me", params={"context": "edit"})
        caps = me.get("capabilities") or {}
        if caps and not (caps.get("edit_pages") and caps.get("edit_posts")):
            raise CMSError("This WordPress user can't edit pages. Use an Administrator or Editor account.")
        return {"user": me.get("name"), "plugin": self.plugin()}

    def plugin(self) -> dict | None:
        if self._plugin is None:
            try:
                self._plugin = self._req("GET", "/rankscope/v1/info")
            except CMSError:
                self._plugin = {}
        return self._plugin or None

    def find(self, url: str) -> dict | None:
        p = _path(url)
        if p == "/":
            pid = (self.plugin() or {}).get("front_page")
            if pid:
                return self._get("pages", pid)
            h = (self.plugin() or {}).get("home") or {}
            return {"type": "home", "id": 0, "url": url, "title": h.get("title", ""), "description": h.get("description", ""), "schema": h.get("schema", "")}
        slug = p.rsplit("/", 1)[-1]
        for kind in ("pages", "posts", "product"):
            try:
                items = self._req("GET", f"/wp/v2/{kind}", params={"slug": slug, "context": "edit"})
            except CMSError:
                continue
            for it in items:
                if _path(it.get("link", "")) == p or len(items) == 1:
                    return self._norm(kind, it)
        return None

    def _get(self, kind, oid):
        return self._norm(kind, self._req("GET", f"/wp/v2/{kind}/{oid}", params={"context": "edit"}))

    def _norm(self, kind, it):
        meta = it.get("meta") or {}
        rs = it.get("rankscope") or {}
        return {"type": kind, "id": it["id"], "url": it.get("link"), "title": rs.get("seo_title") or (it.get("title") or {}).get("raw", ""),
                "description": rs.get("seo_description", ""), "schema": rs.get("schema", ""), "content": (it.get("content") or {}).get("raw", ""), "seo_plugin": rs.get("seo_plugin"),
                "meta": meta}

    def get_field(self, ref: dict, field: str) -> str:
        if field == "llms":
            self._plugin = None
            return (self.plugin() or {}).get("llms", "") or ""
        if not ref.get("id"):
            self._plugin = None
            return ((self.plugin() or {}).get("home") or {}).get(field, "") or ""
        cur = self._get(ref["type"], ref["id"])
        return cur.get({"title": "title", "description": "description", "content": "content", "schema": "schema"}[field], "") or ""

    def set_field(self, ref: dict, field: str, value: str) -> None:
        if field == "content":
            self._req("POST", f"/wp/v2/{ref['type']}/{ref['id']}", json={"content": value})
            return
        if field == "llms":
            if not self.plugin():
                raise CMSError("Install the RankScope Connector plugin on WordPress first.")
            self._req("POST", "/rankscope/v1/llms", json={"text": value})
            return
        if not self.plugin():
            raise CMSError("Install the free RankScope Connector plugin on WordPress so RankScope can edit SEO titles, descriptions and schema.")
        if not ref.get("id"):
            self._req("POST", "/rankscope/v1/home", json={field: value})
            return
        self._req("POST", f"/rankscope/v1/seo/{ref['id']}", json={field: value})

    # images
    def find_image(self, src: str) -> dict | None:
        name = re.sub(r"-\d+x\d+(?=\.\w+$)", "", src.rsplit("/", 1)[-1].split("?")[0])
        stem = name.rsplit(".", 1)[0]
        for m in self._req("GET", "/wp/v2/media", params={"search": stem, "per_page": 20, "context": "edit"}):
            if name in (m.get("source_url") or ""):
                return {"type": "media", "id": m["id"], "alt": m.get("alt_text", ""), "src": m.get("source_url")}
        return None

    def set_alt(self, img: dict, alt: str) -> None:
        self._req("POST", f"/wp/v2/media/{img['id']}", json={"alt_text": alt})

    def get_alt(self, img: dict) -> str:
        return self._req("GET", f"/wp/v2/media/{img['id']}", params={"context": "edit"}).get("alt_text", "")


# =============================================================================================
class Shopify:
    name = "Shopify"
    can = {"title", "description", "alt", "content"}

    def __init__(self, d: dict, pid: int | None = None):
        self.d, self.pid = d, pid
        shop = d["shop"].strip().replace("https://", "").replace("http://", "").strip("/")
        self.shop = shop if "." in shop else shop + ".myshopify.com"

    def _token(self) -> str:
        if self.d.get("token", "").startswith("shp"):
            return self.d["token"]
        if self.d.get("access") and self.d.get("expires", 0) > time.time() + 300:
            return self.d["access"]
        r = http.post(f"https://{self.shop}/admin/oauth/access_token",
                      data={"grant_type": "client_credentials", "client_id": self.d["client_id"], "client_secret": self.d["client_secret"]})
        _raise(r, "Shopify login")
        j = r.json()
        self.d["access"], self.d["expires"] = j["access_token"], time.time() + int(j.get("expires_in", 86399))
        if self.pid:
            db.execute("UPDATE site_connections SET data=? WHERE project_id=?", (json.dumps(secretbox.protect_conn(self.d)), self.pid))
        return self.d["access"]

    def gql(self, query: str, variables: dict | None = None) -> dict:
        r = http.post(f"https://{self.shop}/admin/api/2025-10/graphql.json", json={"query": query, "variables": variables or {}},
                      headers={"X-Shopify-Access-Token": self._token()})
        _raise(r, "Shopify")
        j = r.json()
        if j.get("errors"):
            raise CMSError(f"Shopify: {j['errors'][0].get('message') if isinstance(j['errors'], list) else j['errors']}")
        return j["data"]

    def test(self) -> dict:
        d = self.gql("{ shop { name primaryDomain { host } } }")
        return {"user": d["shop"]["name"]}

    SEO = "seo { title description }"

    def find(self, url: str) -> dict | None:
        p = _path(url)
        m = re.match(r"^(?:/[a-z]{2}(?:-[a-z]{2})?)?/(products|pages|collections|blogs/[^/]+)/([^/]+)$", p)
        if not m:
            return None
        kind, handle = m.group(1), m.group(2)
        if kind == "products":
            q = f'{{ productByIdentifier(identifier: {{handle: "{handle}"}}) {{ id title descriptionHtml {self.SEO} media(first: 50) {{ nodes {{ id alt ... on MediaImage {{ image {{ url }} }} }} }} }} }}'
            it = self.gql(q).get("productByIdentifier")
            if it:
                return {"type": "product", "id": it["id"], "url": url, "title": it["seo"]["title"] or it["title"],
                        "description": it["seo"]["description"] or "", "content": it["descriptionHtml"], "media": it["media"]["nodes"]}
        elif kind == "collections":
            it = self.gql(f'{{ collectionByIdentifier(identifier: {{handle: "{handle}"}}) {{ id title descriptionHtml {self.SEO} }} }}').get("collectionByIdentifier")
            if it:
                return {"type": "collection", "id": it["id"], "url": url, "title": it["seo"]["title"] or it["title"],
                        "description": it["seo"]["description"] or "", "content": it["descriptionHtml"]}
        else:
            root = "pages" if kind == "pages" else "articles"
            it = (self.gql(f'{{ {root}(first: 1, query: "handle:{handle}") {{ nodes {{ id title body '
                           'tt: metafield(namespace: "global", key: "title_tag") { value } dt: metafield(namespace: "global", key: "description_tag") { value } } } }')
                  [root]["nodes"] or [None])[0]
            if it:
                return {"type": root[:-1], "id": it["id"], "url": url, "title": (it.get("tt") or {}).get("value") or it["title"],
                        "description": (it.get("dt") or {}).get("value") or "", "content": it["body"]}
        return None

    def get_field(self, ref, field):
        cur = self.find(ref["url"]) or ref
        return cur.get(field, "") or ""

    def set_field(self, ref, field, value):
        if field in ("title", "description"):
            key = "title_tag" if field == "title" else "description_tag"
            d = self.gql("mutation($m: [MetafieldsSetInput!]!) { metafieldsSet(metafields: $m) { userErrors { message } } }",
                         {"m": [{"ownerId": ref["id"], "namespace": "global", "key": key, "type": "single_line_text_field" if field == "title" else "multi_line_text_field", "value": value}]})
            errs = d["metafieldsSet"]["userErrors"]
        elif field == "content":
            if ref["type"] == "product":
                d = self.gql("mutation($p: ProductUpdateInput!) { productUpdate(product: $p) { userErrors { message } } }", {"p": {"id": ref["id"], "descriptionHtml": value}})
                errs = d["productUpdate"]["userErrors"]
            elif ref["type"] == "page":
                d = self.gql("mutation($id: ID!, $p: PageUpdateInput!) { pageUpdate(id: $id, page: $p) { userErrors { message } } }", {"id": ref["id"], "p": {"body": value}})
                errs = d["pageUpdate"]["userErrors"]
            else:
                raise CMSError("RankScope can't edit this kind of Shopify content yet.")
        else:
            raise CMSError(f"Shopify: can't set {field}")
        if errs:
            raise CMSError("Shopify: " + errs[0]["message"])

    def find_image(self, src: str, ref: dict | None = None) -> dict | None:
        name = src.rsplit("/", 1)[-1].split("?")[0]
        name = re.sub(r"_\d+x\d*(?=\.)", "", name)
        for m in (ref or {}).get("media", []):
            if name.split(".")[0] in ((m.get("image") or {}).get("url") or ""):
                return {"type": "media", "id": m["id"], "alt": m.get("alt") or "", "src": (m.get("image") or {}).get("url")}
        return None

    def set_alt(self, img, alt):
        d = self.gql("mutation($f: [FileUpdateInput!]!) { fileUpdate(files: $f) { userErrors { message } } }", {"f": [{"id": img["id"], "alt": alt}]})
        if d["fileUpdate"]["userErrors"]:
            raise CMSError("Shopify: " + d["fileUpdate"]["userErrors"][0]["message"])

    def get_alt(self, img):
        return img.get("alt", "")


# =============================================================================================
class Wix:
    name = "Wix"
    can = {"title", "description", "schema"}
    BASE = "https://www.wixapis.com"

    def __init__(self, d: dict, pid: int | None = None):
        self.key, self.site = d["api_key"].strip(), d["site_id"].strip()

    def _req(self, method, path, **kw):
        r = http.request(method, self.BASE + path, headers={"Authorization": self.key, "wix-site-id": self.site}, **kw)
        _raise(r, "Wix")
        return r.json() if r.content else {}

    def test(self) -> dict:
        d = self._req("GET", "/promote/seo/v1/item-seo-tags/STATIC_PAGE", params={"paging.limit": 5})
        return {"user": f"{len(d.get('itemSeoTags', []))}+ pages found"}

    def _pages(self) -> list[dict]:
        out, cursor = [], None
        for _ in range(10):
            params = {"paging.limit": 100}
            if cursor:
                params["cursorPaging.cursor"] = cursor
            d = self._req("GET", "/promote/seo/v1/item-seo-tags/STATIC_PAGE", params=params)
            out += d.get("itemSeoTags", [])
            cursor = ((d.get("pagingMetadata") or {}).get("cursors") or {}).get("next")
            if not (d.get("pagingMetadata") or {}).get("hasNext") or not cursor:
                break
        return out

    @staticmethod
    def _tag(tags, field):
        for t in tags:
            tg = t.get("tag", t)
            if field == "title" and tg.get("type") == "title":
                return tg.get("children", "")
            if field == "description" and tg.get("type") == "meta" and (tg.get("props") or {}).get("name") == "description":
                return tg["props"].get("content", "")
            if field == "schema" and tg.get("type") == "script":
                return tg.get("children", "")
        return ""

    def find(self, url: str) -> dict | None:
        p = _path(url)
        page_title = None
        try:
            r = http.get(url, timeout=20)
            m = re.search(r"<title[^>]*>(.*?)</title>", r.text, re.S | re.I)
            page_title = m.group(1).strip() if m else None
        except httpx.HTTPError:
            pass
        m = re.match(r"^/(?:product-page|post)/([^/]+)$", p)
        if m:
            itype = "STORES_PRODUCT" if "product-page" in p else "BLOG_POST"
            if itype == "STORES_PRODUCT":
                prods = self._req("POST", "/stores/v3/products/search", json={"search": {"search": {"expression": m.group(1).replace("-", " ")}}}).get("products", [])
                iid = next((x["id"] for x in prods if x.get("slug") == m.group(1)), prods[0]["id"] if prods else None)
            else:
                posts = self._req("GET", f"/blog/v3/posts/slugs/{m.group(1)}").get("post") or {}
                iid = posts.get("id")
            if iid:
                return self._load(itype, iid, url)
        for it in self._pages():
            if page_title and self._tag(it.get("resolvedTags", []), "title") == page_title:
                return self._load("STATIC_PAGE", it["itemId"], url)
        return None

    def _load(self, itype, iid, url):
        d = self._req("GET", f"/promote/seo/v1/item-seo-tags/{itype}/{iid}")["itemSeoTags"]
        res = d.get("resolvedTags", [])
        return {"type": itype, "id": iid, "url": url, "tags": d.get("tags", []), "title": self._tag(res, "title"),
                "description": self._tag(res, "description")}

    def get_field(self, ref, field):
        d = self._req("GET", f"/promote/seo/v1/item-seo-tags/{ref['type']}/{ref['id']}")["itemSeoTags"]
        return self._tag(d.get("resolvedTags", []), field)

    def set_field(self, ref, field, value):
        if field == "content":
            raise CMSError("Wix doesn't allow page text to be edited through its API — copy the AI text into the Wix editor.")
        cur = self._req("GET", f"/promote/seo/v1/item-seo-tags/{ref['type']}/{ref['id']}")["itemSeoTags"].get("tags", [])  # always read before write
        keep = [t for t in cur if not ((field == "title" and t.get("type") == "title")
                                       or (field == "description" and t.get("type") == "meta" and (t.get("props") or {}).get("name") == "description")
                                       or (field == "schema" and t.get("type") == "script"))]
        if value:
            if field == "title":
                keep.append({"type": "title", "children": value})
            elif field == "description":
                keep.append({"type": "meta", "props": {"name": "description", "content": value}})
            else:
                code = re.sub(r"</?script[^>]*>", "", value).strip()
                keep.append({"type": "script", "props": {"type": "application/ld+json"}, "children": code})
        body = {"itemSeoTags": {"tags": keep}, "fieldMask": "tags"}
        if ref["type"] == "STATIC_PAGE":
            body["publish"] = True
        self._req("PATCH", f"/promote/seo/v1/item-seo-tags/{ref['type']}/{ref['id']}", json=body)
