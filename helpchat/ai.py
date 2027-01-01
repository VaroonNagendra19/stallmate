"""Talks to a person's own AI company: one question with what was said before, and tools the AI may ask for.

The AI never gets a way to write. It can only name a tool from the list it was given, and `look` decides what it gets back.
When `look` gives None the answer went straight to the person, and the AI is not told what it was.
A company's text and errors are never logged, because they can repeat part of a key or of the question."""
import http.client
import json
import re
import time
import urllib.error
import urllib.request

WHOLE, ROUNDS, CALLS, MAX_OUT = 80, 4, 4, 4000  # seconds for one question; goes at looking things up; look-ups in one go; longest answer


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):  # a key must not travel on to another address
        return None


def send(url, headers, body, wait):
    """One call. Returns (status, text). Tests put a stand-in here."""
    request = urllib.request.Request(url, None if body is None else json.dumps(body).encode(), headers)
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=wait) as response:
            return response.status, response.read(4_000_000).decode(errors="replace")
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.read(2000).decode(errors="replace")


def headers(p, key):
    own = {"messages": {"x-api-key": key, "anthropic-version": "2023-06-01"}, "gemini": {"x-goog-api-key": key}}
    return {"content-type": "application/json", "user-agent": "StallMate", **own.get(p["shape"], {"authorization": f"Bearer {key}"})}


def sort_trouble(status, body, p):
    """Reads the refusal only to sort it: key, credit, busy or down."""
    if re.search(r'api.?key[^"]{0,20}(not valid|invalid|expired)|API_KEY_INVALID', body, re.I):
        return "key"
    # Free keys: their speed limit is called a "quota" or points to billing. Waiting is enough.
    if status == 429 and p["id"] in ("gemini", "groq"):
        return "busy"
    if status == 402 or re.search(r"credit|quota|billing|payment|spending|balance", body, re.I):
        return "credit"
    if status == 401 or re.search(r'(incorrect|invalid)[^"]{0,20}api.?key', body, re.I):
        return "key"
    return "busy" if status == 429 else "down"


def test_key(p, key):
    """Asks for the list of models, which costs nothing, to see whether the key works."""
    try:
        status, text = send(f"{p['host']}/models", headers(p, key), None, 20)
    except (OSError, http.client.HTTPException, ValueError):
        return "down"
    # 403: a real key that may ask but not list models.
    return None if 200 <= status < 300 or status == 403 else sort_trouble(status, text[:2000], p)


def parse(value):
    if not isinstance(value, str):
        return value or {}
    try:
        return json.loads(value or "{}")
    except ValueError:
        return {}


def request_for(p, model, system, said, tools, last):
    """The path and the body, in this company's own shape."""
    shape = p["shape"]
    if shape == "messages":
        more = {"tools": [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools],
                **({"tool_choice": {"type": "none"}} if last else {})} if tools else {}
        return "messages", {"model": model, "max_tokens": MAX_OUT, "output_config": {"effort": "low"}, "system": system, "messages": said, **more}
    if shape == "responses":
        # store: false asks the company not to keep it; its own notes then come back to us, locked, to be handed over again.
        more = {"include": ["reasoning.encrypted_content"], "tool_choice": "none" if last else "auto",
                "tools": [{"type": "function", "name": t["name"], "description": t["description"], "parameters": t["parameters"], "strict": False} for t in tools]} if tools else {}
        return "responses", {"model": model, "store": False, "max_output_tokens": MAX_OUT, "input": [{"role": "system", "content": system}, *said], **more}
    if shape == "gemini":
        more = {"tools": [{"functionDeclarations": [{"name": t["name"], "description": t["description"], "parametersJsonSchema": t["parameters"]} for t in tools]}],
                "toolConfig": {"functionCallingConfig": {"mode": "NONE" if last else "AUTO"}}} if tools else {}
        return f"models/{model}:generateContent", {"systemInstruction": {"parts": [{"text": system}]}, "contents": said,
                                                   "generationConfig": {"maxOutputTokens": MAX_OUT, "thinkingConfig": {"thinkingLevel": "low"}}, **more}
    groq = p["id"] == "groq"
    more = {"tools": [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["parameters"]}} for t in tools],
            "tool_choice": "none" if last else "auto"} if tools else {}
    return "chat/completions", {"model": model, "max_tokens": 1500 if groq else MAX_OUT, **({"reasoning_effort": "low"} if groq else {}),
                                "messages": [{"role": "system", "content": system}, *said], **more}


def read_answer(p, data, said):
    """(text, calls). When the AI asks for look-ups, its own words are added to `said` as it gave them. None: it would not answer."""
    shape = p["shape"]
    if shape == "messages":
        if data.get("stop_reason") == "refusal":
            return None
        parts = data.get("content") or []
        text = "".join(c["text"] for c in parts if c["type"] == "text")
        calls = [(c["id"], c["name"], c["input"]) for c in parts if c["type"] == "tool_use"]
        if calls:
            said.append({"role": "assistant", "content": parts})
    elif shape == "responses":
        out = data.get("output") or []
        text = "".join(c["text"] for x in out if x["type"] == "message" for c in x.get("content") or [] if c["type"] == "output_text")
        calls = [(x["call_id"], x["name"], parse(x.get("arguments"))) for x in out if x["type"] == "function_call"]
        if calls:
            said.extend(out)
    elif shape == "gemini":
        parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
        text = "".join(c.get("text", "") for c in parts if not c.get("thought"))
        calls = [(c["functionCall"].get("id"), c["functionCall"]["name"], c["functionCall"].get("args")) for c in parts if c.get("functionCall")]
        if calls:
            said.append({"role": "model", "parts": parts})  # whole, with its own locked notes
    else:
        message = (data.get("choices") or [{}])[0].get("message") or {}
        content = message.get("content")
        text = content if isinstance(content, str) else "".join(c["text"] for c in content or [] if c["type"] == "text")
        calls = [(c["id"], (c.get("function") or {}).get("name"), parse((c.get("function") or {}).get("arguments"))) for c in message.get("tool_calls") or []]
        if calls:
            said.append({"role": "assistant", "content": content or "", "tool_calls": message["tool_calls"]})
    return text, calls


def give_back(p, calls, got, said):
    shape = p["shape"]
    if shape == "gemini":
        said.append({"role": "user", "parts": [{"functionResponse": {**({"id": id_} if id_ else {}), "name": name, "response": {"result": result}}}
                                               for (id_, name, _), result in zip(calls, got)]})
    elif shape == "messages":
        said.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": id_, "content": result} for (id_, _, _), result in zip(calls, got)]})
    elif shape == "responses":
        said.extend({"type": "function_call_output", "call_id": id_, "output": result} for (id_, _, _), result in zip(calls, got))
    else:
        said.extend({"role": "tool", "tool_call_id": id_, "content": result} for (id_, _, _), result in zip(calls, got))


def ask(p, key, system, turns, tools, look, note=lambda line: None):
    """Returns {"text": …} or {"trouble": "key" | "credit" | "busy" | "refused" | "down"}. `turns` are (who, text)."""
    if p["shape"] == "gemini":
        said = [{"role": "model" if who == "ai" else "user", "parts": [{"text": text}]} for who, text in turns]
    else:
        said = [{"role": "assistant" if who == "ai" else "user", "content": text} for who, text in turns]
    names, until, model, again, turn = {t["name"] for t in tools}, time.monotonic() + WHOLE, p["model"], 1, 0
    try:
        while turn <= ROUNDS:
            last, left = turn == ROUNDS, until - time.monotonic()
            if left <= 0:
                return {"trouble": "down"}
            path, body = request_for(p, model, system, said, tools, last)
            status, text = send(f"{p['host']}/{path}", headers(p, key), body, left)
            if not 200 <= status < 300:
                text, tripped = text[:2000], "tool_use_failed" in text[:2000]
                # One more try when a free model is at its limit or trips over its own look-up.
                if again and p.get("spare") and (status in (429, 413) or tripped):
                    again = 0
                    if not tripped:
                        model = p["spare"]
                    continue
                trouble = "busy" if status == 413 and p.get("spare") else sort_trouble(status, text, p)
                note(f"own AI {p['id']}: {status} {trouble}")
                return {"trouble": trouble}
            found = read_answer(p, json.loads(text), said)
            if found is None:
                return {"trouble": "refused"}
            text, calls = found
            if not calls or last or not tools:
                return {"text": text.strip()} if text.strip() else {"trouble": "refused"}
            got = []
            for number, (_, name, args) in enumerate(calls):
                got.append("Too many look-ups at once. Ask for this one again if you still need it." if number >= CALLS
                           else "There is no such look-up." if name not in names else look(name, args if isinstance(args, dict) else {}))
            if all(result is None for result in got):
                return {"text": text.strip()}
            give_back(p, calls, ["This is now shown to the person as a card. Do not do it again, and do not say that it is saved." if result is None else result
                                 for result in got], said)
            turn += 1
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
        note(f"own AI {p['id']}: {type(error).__name__}")
    return {"trouble": "down"}
