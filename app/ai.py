"""AI engine: Claude (Anthropic API key), Google Gemini (free API key) or Ollama (free, runs on your own computer)."""
import re
import time

import httpx

from . import db, netsafe, secretbox

GEMINI = "https://generativelanguage.googleapis.com/v1beta"
ANTHROPIC = "https://api.anthropic.com/v1"
CLAUDE_DEFAULT = "claude-sonnet-5-5"
http = httpx.Client(timeout=180)
ohttp = netsafe.client(timeout=180)  # Ollama address is a setting: online it may not point at the server's private network

SYSTEM = """You are RankScope's SEO assistant, an expert in technical SEO, content SEO, local SEO and Google Business Profile.
Be practical and specific: give concrete steps, examples and ready-to-use text the user can paste.
Use the site data provided; never invent numbers. If data is missing, say what to check.
Answer in the same language the user writes in (Hebrew or English). Use short paragraphs, bullet points and clear headings.
For titles keep under 60 characters; meta descriptions 140-155 characters."""


class AIError(Exception):
    pass


def _s(key: str, default: str = "") -> str:
    row = db.query_one("SELECT value FROM app_settings WHERE key=?", (key,))
    return secretbox.reveal(row["value"]) if row else default


def _set(key: str, value: str) -> None:
    db.execute("INSERT OR REPLACE INTO app_settings(key, value) VALUES (?, ?)", (key, secretbox.protect_setting(key, value)))


def config() -> dict:
    return {"provider": _s("ai_provider", "gemini"), "gemini_key": _s("gemini_key"), "gemini_model": _s("gemini_model"),
            "ollama_url": _s("ollama_url", "http://localhost:11434"), "ollama_model": _s("ollama_model"), "ollama_key": _s("ollama_key"),
            "claude_key": _s("claude_key"), "claude_model": _s("claude_model") or CLAUDE_DEFAULT}


def _ollama_headers(key: str | None = None) -> dict:
    """Ollama Cloud (https://ollama.com) needs 'Authorization: Bearer <API key>'; Ollama on your own PC needs nothing."""
    k = key if key is not None else config()["ollama_key"]
    return {"Authorization": f"Bearer {k}"} if k else {}


def ready() -> bool:
    c = config()
    if c["provider"] == "claude":
        return bool(c["claude_key"])
    return bool(c["gemini_key"]) if c["provider"] == "gemini" else bool(c["ollama_model"])


# ---- Gemini -----------------------------------------------------------------------------

def gemini_models(key: str) -> list[str]:
    try:
        r = http.get(f"{GEMINI}/models", params={"pageSize": 200}, headers={"x-goog-api-key": key}, timeout=30)
    except httpx.HTTPError as e:
        raise AIError(f"Couldn't reach Google Gemini: {e}") from e
    if r.status_code in (400, 401, 403):
        raise AIError("Google rejected this Gemini key. Copy it again from aistudio.google.com/apikey.")
    if r.status_code >= 400:
        raise AIError(f"Gemini error {r.status_code}: {r.text[:200]}")
    return [m["name"].removeprefix("models/") for m in r.json().get("models", [])
            if "generateContent" in (m.get("supportedGenerationMethods") or [])]


def pick_gemini_model(models: list[str]) -> str:
    """Best general free text model: newest 'flash' that isn't lite/image/tts/live/preview-only junk."""
    def ok(m):
        return "flash" in m and not re.search(r"lite|image|tts|live|audio|thinking|exp|embedding|8b", m)
    cands = [m for m in models if ok(m)]
    if "gemini-flash-latest" in cands:
        return "gemini-flash-latest"

    def ver(m):
        v = re.search(r"gemini-(\d+)\.?(\d*)", m)
        return ("preview" not in m, int(v.group(1)), int(v.group(2) or 0)) if v else (False, 0, 0)
    cands.sort(key=ver, reverse=True)
    return cands[0] if cands else (models[0] if models else "gemini-2.5-flash")


def _gemini(messages: list[dict], system: str, temperature: float, search: bool = False, meta: dict | None = None,
            timeout: float | None = None, model_override: str | None = None) -> str:
    c = config()
    if not c["gemini_key"]:
        raise AIError("Add your free Gemini key in Settings → AI first.")
    model = model_override or c["gemini_model"] or pick_gemini_model(gemini_models(c["gemini_key"]))
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]} for m in messages],
            "generationConfig": {"temperature": temperature, "maxOutputTokens": 8192}}
    if search:
        body["tools"] = [{"google_search": {}}]
    backups: list[str] | None = None
    tried = set()
    last = (0, "")
    for attempt in range(8):
        tried.add(model)
        try:
            r = http.post(f"{GEMINI}/models/{model}:generateContent", json=body, headers={"x-goog-api-key": c["gemini_key"]},
                          **({"timeout": timeout} if timeout else {}))
        except httpx.HTTPError as e:
            raise AIError(f"Couldn't reach Google Gemini: {e}") from e
        busy = r.status_code in (429, 500, 503) or (r.status_code >= 400 and re.search(r"high demand|overloaded|unavailable", r.text, re.I))
        if busy or r.status_code == 404:
            try:
                last = (r.status_code, r.json()["error"]["message"])
            except Exception:  # noqa: BLE001
                last = (r.status_code, r.text[:300])
        if r.status_code == 404 or busy:
            # model retired, overloaded or out of free quota → wait a moment, then switch to another free model
            if backups is None:
                try:
                    allm = gemini_models(c["gemini_key"])
                except AIError:
                    allm = []
                backups = [m for m in sorted(allm, key=lambda m: ("lite" in m, "preview" in m))
                           if "flash" in m and not re.search(r"image|tts|live|audio|thinking|exp|embedding|8b", m)]
            nxt = next((m for m in backups if m not in tried), None)
            if busy and attempt == 0:
                time.sleep(3)
                continue
            if nxt:
                model = nxt
                continue
            break
        if r.status_code >= 400:
            try:
                msg = r.json()["error"]["message"]
            except Exception:  # noqa: BLE001
                msg = r.text[:200]
            raise AIError(f"Gemini: {msg}")
        d = r.json()
        parts = ((d.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts).strip()
        if not text:
            reason = (d.get("candidates") or [{}])[0].get("finishReason") or (d.get("promptFeedback") or {}).get("blockReason")
            raise AIError(f"Gemini returned no answer ({reason or 'empty'}). Try rephrasing.")
        if not c["gemini_model"] and not model_override:
            _set("gemini_model", model)
        if meta is not None:
            gm = (d.get("candidates") or [{}])[0].get("groundingMetadata") or {}
            meta["sources"] = [{"url": (x.get("web") or {}).get("uri"), "title": (x.get("web") or {}).get("title")}
                               for x in gm.get("groundingChunks", []) if x.get("web")]
            meta["queries"] = gm.get("webSearchQueries", [])
            meta["grounded"] = bool(gm)
        return text
    if last[0] == 429:
        raise AIError("Google's free Gemini limit is used up for now. It resets each minute, and fully every day at midnight "
                      "US Pacific time (10:00 in Israel). For higher limits, turn on billing for your key at aistudio.google.com. "
                      f"Google said: {last[1][:200]}")
    raise AIError(f"Google's Gemini models are busy right now. Try again in a minute. (Google said: {last[1][:200] or 'no answer'})")


# ---- Claude (Anthropic) ---------------------------------------------------------------------

def _claude_headers(key: str) -> dict:
    return {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}


def claude_models(key: str) -> list[str]:
    """Lists the Claude models this key can use (also checks the key works)."""
    try:
        r = http.get(f"{ANTHROPIC}/models", params={"limit": 100}, headers=_claude_headers(key), timeout=30)
    except httpx.HTTPError as e:
        raise AIError(f"Couldn't reach Anthropic: {e}") from e
    if r.status_code in (401, 403):
        raise AIError("Anthropic rejected this key. Create a new one at console.anthropic.com → API keys and paste it again.")
    if r.status_code >= 400:
        raise AIError(f"Anthropic error {r.status_code}: {r.text[:200]}")
    return [m["id"] for m in r.json().get("data", []) if m.get("id")]


def _claude(messages: list[dict], system: str, temperature: float) -> str:
    c = config()
    if not c["claude_key"]:
        raise AIError("Add your Claude API key in Settings → AI first.")
    msgs = [{"role": "assistant" if m["role"] == "assistant" else "user", "content": m["content"]} for m in messages]
    while msgs and msgs[0]["role"] == "assistant":  # Claude conversations must start with the user
        msgs.pop(0)
    body = {"model": c["claude_model"], "max_tokens": 8192, "system": system, "messages": msgs, "temperature": temperature}
    r = None
    for attempt in range(3):
        try:
            r = http.post(f"{ANTHROPIC}/messages", json=body, headers=_claude_headers(c["claude_key"]))
        except httpx.HTTPError as e:
            raise AIError(f"Couldn't reach Anthropic: {e}") from e
        if r.status_code == 400 and "temperature" in r.text and "temperature" in body:
            body.pop("temperature")  # some models don't take a temperature
            continue
        if r.status_code in (429, 500, 529) and attempt < 2:
            time.sleep(4 * (attempt + 1))
            continue
        break
    if r.status_code in (401, 403):
        raise AIError("Anthropic rejected the Claude key. Create a new one at console.anthropic.com and paste it in Settings → AI.")
    if r.status_code == 400 and "credit" in r.text.lower():
        raise AIError("Your Anthropic account is out of credit. Add credit at console.anthropic.com → Billing.")
    if r.status_code == 404:
        raise AIError(f"Claude model '{c['claude_model']}' isn't available to this key. Pick another model in Settings → AI.")
    if r.status_code >= 400:
        try:
            msg = r.json()["error"]["message"]
        except Exception:  # noqa: BLE001
            msg = r.text[:200]
        raise AIError(f"Claude: {msg}")
    d = r.json()
    text = "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text").strip()
    if not text:
        raise AIError(f"Claude returned no answer ({d.get('stop_reason') or 'empty'}). Try rephrasing.")
    return text


# ---- Ollama -----------------------------------------------------------------------------

def ollama_models(url: str, key: str | None = None) -> list[str]:
    cloud = "ollama.com" in url
    try:
        netsafe.check_url(url)
    except netsafe.UnsafeURL as e:
        raise AIError(str(e)) from e
    try:
        r = ohttp.get(f"{url.rstrip('/')}/api/tags", headers=_ollama_headers(key), timeout=20)
    except Exception as e:  # noqa: BLE001
        raise AIError("Couldn't reach Ollama Cloud. Check your internet connection." if cloud
                      else f"Ollama isn't running at {url}. Install it from ollama.com and start it.") from e
    if r.status_code in (401, 403):
        raise AIError("Ollama rejected the API key. Create a new one at ollama.com/settings/keys and paste it again.")
    if r.status_code >= 400:
        raise AIError(f"Ollama error {r.status_code}: {r.text[:200]}")
    return [m.get("name") or m.get("model") for m in r.json().get("models", []) if m.get("name") or m.get("model")]


def _ollama(messages: list[dict], system: str, temperature: float) -> str:
    c = config()
    if not c["ollama_model"]:
        raise AIError("Choose an Ollama model in Settings → AI first.")
    try:
        r = ohttp.post(f"{c['ollama_url'].rstrip('/')}/api/chat", timeout=600, headers=_ollama_headers(),
                      json={"model": c["ollama_model"], "stream": False, "options": {"temperature": temperature},
                            "messages": [{"role": "system", "content": system}] + messages})
    except httpx.HTTPError as e:
        raise AIError(f"Ollama isn't reachable: {e}") from e
    if r.status_code in (401, 403):
        raise AIError("Ollama rejected the API key. Create a new one at ollama.com/settings/keys and paste it again in Settings → AI.")
    if r.status_code == 429:
        raise AIError("Ollama Cloud's usage limit was reached for now. Wait a bit or check your plan at ollama.com.")
    if r.status_code >= 400:
        raise AIError(f"Ollama: {r.text[:200]}")
    return (r.json().get("message") or {}).get("content", "").strip()


# ---- public ---------------------------------------------------------------------------------

def _model(messages: list[dict], system: str, temperature: float) -> str:
    c = config()
    if c["provider"] == "claude":
        try:
            return _claude(messages, system, temperature)
        except AIError:
            if not c["gemini_key"]:
                raise
            return _gemini(messages, system, temperature)  # Claude down or out of credit: the free Gemini key keeps things running
    return _ollama(messages, system, temperature) if c["provider"] == "ollama" else _gemini(messages, system, temperature)


def chat(messages: list[dict], context: str = "", temperature: float = 0.6) -> str:
    system = SYSTEM + (f"\n\n# The user's site data\n{context}" if context else "")
    return _model(messages, system, temperature)


def ask(prompt: str, context: str = "", temperature: float = 0.6) -> str:
    return chat([{"role": "user", "content": prompt}], context, temperature)


def ask_web(prompt: str) -> tuple[str, dict]:
    """Answer like Google's AI search does: Gemini with Google Search grounding. Returns (answer, {sources, queries})."""
    if not config()["gemini_key"]:
        raise AIError("Checking Google's AI search answers needs a Gemini key (Settings → AI), even when Claude is your main AI.")
    sysm = ("You are a helpful search assistant. Answer the user's question the way an AI search engine would, "
            "recommending specific businesses, brands or websites where relevant.")
    msgs = [{"role": "user", "content": prompt}]
    meta: dict = {}
    try:
        text = _gemini(msgs, sysm, 0.4, search=True, meta=meta, timeout=90)
    except AIError as e:
        if "quota" in str(e).lower() or "limit" in str(e).lower():
            raise
        # slow or busy main model: retry once on a lighter, faster flash model
        try:
            lite = [m for m in gemini_models(config()["gemini_key"]) if "flash-lite" in m and not re.search(r"preview|exp|image|tts", m)]
        except AIError:
            lite = []
        if not lite:
            raise
        meta = {}
        text = _gemini(msgs, sysm, 0.4, search=True, meta=meta, timeout=90, model_override=sorted(lite)[-1])
    return text, meta


def ask_plain(prompt: str) -> str:
    """Answer from the model's own knowledge, like ChatGPT without browsing."""
    sysm = "You are a helpful assistant. Answer naturally, recommending specific businesses, brands or websites where relevant."
    return _model([{"role": "user", "content": prompt}], sysm, 0.4)


def ask_json(prompt: str, context: str = "") -> object:
    import json
    txt = ask(prompt + "\n\nReply with valid JSON only, no explanations, no markdown fences.", context, 0.4)
    m = re.search(r"(\{.*\}|\[.*\])", txt, re.S)
    try:
        return json.loads(m.group(1) if m else txt)
    except Exception as e:  # noqa: BLE001
        raise AIError("The AI answer wasn't in the expected format. Try again.") from e
