"""Step-by-step action planner & executor for songs, videos, and web searches.

Builds explicit multi-step plans (e.g. Open platform -> Wait for load ->
Search -> Wait for results -> Play / Summarize), executes one step at a time
with adaptive readiness polling between steps, and streams live progress to
both the top overlay pill and Delilah Hub's Live Action Trace.
"""
from dataclasses import dataclass
import json
import re
import subprocess
import time
import urllib.parse

import browser_client
import config
import media
import screen_control


@dataclass
class PlanStep:
    label: str
    fn: callable
    settle_sec: float = 0.0


def _render_plan(title: str, labels: list[str], current_idx: int, note: str = "") -> str:
    lines = [f"Plan: {title}"]
    for i, lbl in enumerate(labels):
        mark = "✓" if i < current_idx else ("▶" if i == current_idx else "○")
        suffix = f" ({note})" if (i == current_idx and note) else ""
        lines.append(f"{mark} {i + 1}. {lbl}{suffix}")
    return "\n".join(lines)


def execute_steps(title: str, steps: list[PlanStep], emit=None, cancel_ev=None) -> tuple[bool, str]:
    """Run each PlanStep sequentially, waiting for completion + settle_sec before the next."""
    labels = [s.label for s in steps]
    last_msg = "Done."

    for idx, step in enumerate(steps):
        if cancel_ev is not None and cancel_ev.is_set():
            return False, "Stopped."
        if emit:
            emit("searching", _render_plan(title, labels, idx))
        trace_steps = [
            f"{'✓' if i < idx else ('●' if i == idx else '○')} {lbl}"
            for i, lbl in enumerate(labels)
        ]
        browser_client.push_trace("searching", title, step.label, trace_steps)

        ok, msg = step.fn(lambda wait_note, i=idx: emit and emit("searching", _render_plan(title, labels, i, wait_note)))
        if msg:
            last_msg = msg
        if not ok:
            if emit:
                emit("error", last_msg)
            browser_client.push_trace("error", title, last_msg, trace_steps)
            return False, last_msg

        if step.settle_sec > 0:
            if emit:
                emit("searching", _render_plan(title, labels, idx, "loading…"))
            end_t = time.time() + step.settle_sec
            while time.time() < end_t:
                if cancel_ev is not None and cancel_ev.is_set():
                    return False, "Stopped."
                time.sleep(min(0.2, end_t - time.time()))

    done_trace = [f"✓ {lbl}" for lbl in labels]
    browser_client.push_trace("done", title, last_msg, done_trace)
    return True, last_msg


# ------------------------------------------------------------------ Helpers for DOM & MPRIS polling
def _wait_for_dom(js_check: str, timeout_sec: float = 7.0, poll_sec: float = 0.45) -> dict:
    """Poll `eval_in_browser(js_check)` until it returns `{ready: true, ...}` or times out."""
    deadline = time.time() + timeout_sec
    last = {}
    while time.time() < deadline:
        res = browser_client.eval_in_browser(js_check, timeout_ms=2500)
        if isinstance(res, dict):
            inner = res.get("result") if "result" in res and isinstance(res["result"], dict) else res
            last = inner
            if inner.get("ready"):
                return inner
        time.sleep(poll_sec)
    return last


def _spotify_status() -> tuple[bool, str]:
    """Return (is_playing, track_description) from Spotify MPRIS."""
    try:
        st = subprocess.check_output(
            ["gdbus", "call", "--session", "--dest", "org.mpris.MediaPlayer2.spotify",
             "--object-path", "/org/mpris/MediaPlayer2",
             "--method", "org.freedesktop.DBus.Properties.Get",
             "org.mpris.MediaPlayer2.Player", "PlaybackStatus"],
            text=True, timeout=1.5, stderr=subprocess.DEVNULL,
        )
        playing = "'Playing'" in st
        _, desc = media.control("now_playing")
        return playing, desc
    except Exception:
        return False, ""


def _spotify_window_geom() -> tuple[str, int, int, int, int] | None:
    try:
        wids = subprocess.check_output(["xdotool", "search", "--class", "spotify"], text=True, timeout=2).split()
        for w in wids:
            g = subprocess.check_output(["xdotool", "getwindowgeometry", "--shell", w], text=True, timeout=2)
            kv = dict(re.findall(r"(\w+)=(\S+)", g))
            ww, wh = int(kv.get("WIDTH", 0)), int(kv.get("HEIGHT", 0))
            if ww > 400 and wh > 300:
                return w, int(kv.get("X", 0)), int(kv.get("Y", 0)), ww, wh
    except Exception:
        pass
    return None


# ------------------------------------------------------------------ 1) YouTube Video / Music Plan
def run_youtube_plan(query: str, music_mode: bool = False, emit=None, cancel_ev=None) -> tuple[bool, str]:
    q = query.strip()
    plat_name = "YouTube Music" if music_mode else "YouTube"
    base_url = "https://music.youtube.com" if music_mode else "https://www.youtube.com"
    search_url = (
        f"https://music.youtube.com/search?q={urllib.parse.quote_plus(q)}"
        if music_mode
        else f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}"
    )
    state = {"video_title": q, "video_url": ""}

    def step_open(note):
        note("opening page…")
        res = browser_client.open_url(base_url)
        if not res.get("ok"):
            return False, f"Couldn't open {plat_name}."
        note("waiting for page…")
        _wait_for_dom("({ready: document.readyState === 'complete'})", timeout_sec=5.0)
        return True, f"Opened {plat_name}."

    def step_search(note):
        note("loading results…")
        res = browser_client.open_url(search_url)
        if not res.get("ok"):
            return False, f"Couldn't search {plat_name} for {q}."
        note("waiting for results…")
        check_js = """
        (() => {
            const links = Array.from(document.querySelectorAll('ytd-video-renderer a#video-title, ytmusic-shelf-renderer a[href*="watch?v="], a[href*="/watch?v="]'))
                .filter(a => a.href && a.offsetParent !== null);
            if (links.length > 0) {
                return {
                    ready: true,
                    href: links[0].href,
                    title: (links[0].innerText || links[0].getAttribute('title') || '').trim()
                };
            }
            return {ready: false};
        })()
        """
        hit = _wait_for_dom(check_js, timeout_sec=7.5)
        if hit.get("href"):
            state["video_url"] = hit["href"]
            if hit.get("title"):
                state["video_title"] = hit["title"]
            return True, f"Found {state['video_title']}."
        # Fallback: lightweight HTML scrape for watch?v= ID
        vid = media._youtube_first_video_id(q)
        if vid:
            state["video_url"] = f"{base_url}/watch?v={vid}" + ("" if music_mode else "&autoplay=1")
            return True, f"Found {q}."
        return False, f"Couldn't find a playable result for {q} on {plat_name}."

    def step_play(note):
        note("starting playback…")
        click_js = """
        (() => {
            const links = Array.from(document.querySelectorAll('ytd-video-renderer a#video-title, ytmusic-shelf-renderer a[href*="watch?v="], a[href*="/watch?v="]'))
                .filter(a => a.href && a.offsetParent !== null);
            if (links.length > 0) {
                const t = (links[0].innerText || links[0].getAttribute('title') || '').trim();
                links[0].click();
                return {ready: true, title: t};
            }
            return {ready: false};
        })()
        """
        clicked = browser_client.eval_in_browser(click_js)
        if not (isinstance(clicked, dict) and clicked.get("ready")) and state["video_url"]:
            browser_client.open_url(state["video_url"])

        note("buffering video…")
        play_js = """
        (() => {
            const v = document.querySelector('video');
            if (!v) return {ready: false};
            v.muted = false;
            try { v.play(); } catch (e) {}
            return {ready: v.readyState >= 2 || !v.paused, paused: v.paused};
        })()
        """
        vstate = _wait_for_dom(play_js, timeout_sec=6.0)
        # If QtWebEngine lacks proprietary codecs and cannot start <video>, open directly in system browser
        if not vstate.get("ready") and state["video_url"]:
            __import__("paths").open_url_or_path(state["video_url"])
        return True, f"Playing {state['video_title']} on {plat_name}."

    steps = [
        PlanStep(f"Open {plat_name}", step_open, settle_sec=0.6),
        PlanStep(f"Search for “{q}”", step_search, settle_sec=0.6),
        PlanStep(f"Play result", step_play, settle_sec=0.0),
    ]
    return execute_steps(f"Play {q} on {plat_name}", steps, emit=emit, cancel_ev=cancel_ev)


# ------------------------------------------------------------------ 2) Spotify Song Plan
def run_spotify_plan(query: str, emit=None, cancel_ev=None) -> tuple[bool, str]:
    q = query.strip()
    state = {"cold_start": False}

    def step_open(note):
        players = media._list_players()
        if not any("spotify" in p.lower() for p in players):
            state["cold_start"] = True
            note("launching Spotify…")
            subprocess.Popen(["spotify"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            deadline = time.time() + 8.0
            while time.time() < deadline:
                if any("spotify" in p.lower() for p in media._list_players()):
                    break
                time.sleep(0.35)
        geom = _spotify_window_geom()
        if geom:
            subprocess.run(["xdotool", "windowactivate", "--sync", geom[0]],
                           timeout=2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, "Spotify is ready."

    def step_search(note):
        note("searching Spotify…")
        uri = "spotify:search:" + urllib.parse.quote(q)
        __import__("paths").open_url_or_path(uri)
        wait_s = 3.6 if state["cold_start"] else 2.5
        note("waiting for results…")
        time.sleep(wait_s)
        return True, f"Loaded results for {q}."

    def step_play(note):
        note("clicking play…")
        geom = _spotify_window_geom()
        if geom:
            wid, wx, wy, ww, wh = geom
            subprocess.run(["xdotool", "windowactivate", "--sync", wid],
                           timeout=2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(0.25)
            # 1st attempt: click the green Play circle on the top result card (~87.6% width, +195px down)
            screen_control.click_at(wx + int(ww * 0.876), wy + 195, double=False)
            time.sleep(1.1)
            playing, desc = _spotify_status()
            if playing:
                return True, desc or f"Playing {q} on Spotify."
            # 2nd attempt: double-click the first song row directly below the top card
            note("selecting top song…")
            screen_control.click_at(wx + int(ww * 0.25), wy + 305, double=True)
            time.sleep(1.1)
            playing, desc = _spotify_status()
            if playing:
                return True, desc or f"Playing {q} on Spotify."
        media.control("play")
        playing, desc = _spotify_status()
        return True, desc if (playing and desc) else f"Playing {q} on Spotify."

    steps = [
        PlanStep("Open Spotify", step_open, settle_sec=0.4),
        PlanStep(f"Search for “{q}”", step_search, settle_sec=0.3),
        PlanStep("Play top track", step_play, settle_sec=0.0),
    ]
    return execute_steps(f"Play {q} on Spotify", steps, emit=emit, cancel_ev=cancel_ev)


# ------------------------------------------------------------------ 3) Web Search & Summarize Plan
def run_search_plan(query: str, summarize_fn=None, emit=None, cancel_ev=None) -> tuple[bool, str]:
    q = query.strip()
    state = {"page_text": "", "title": "", "answer": "", "via": "browser"}

    def step_api(note):
        """Search APIs first (fast, no browser); the browser steps only run if this finds nothing."""
        if not getattr(config, "SEARCH_API_FIRST", True):
            return True, ""
        note("asking search APIs…")
        try:
            import web_router
            res = web_router.api_lookup(q)
        except Exception as e:
            print(f"[search] API lookup failed: {e}", flush=True)
            res = {}
        if res.get("answer") or res.get("results"):
            state.update(via="api", answer=res.get("answer", ""), page_text=res.get("results", ""))
            print(f"[search] {q!r} answered from {res.get('source', 'search API')}", flush=True)
            return True, "Found results."
        print(f"[search] {q!r}: no API results, using the browser", flush=True)
        return True, ""

    def step_browser(note):
        if state["via"] == "api":
            note("not needed")
            return True, ""
        import net_env
        if not net_env.is_online():
            return False, "You appear to be offline right now. Check your Wi-Fi or proxy connection."
        import paths
        import web_summary
        note("opening search in browser…")
        url = web_summary.news_url(q) if web_summary.NEWS_RE.search(q) else config.SEARCH_URL.format(urllib.parse.quote_plus(q))
        paths.open_url_or_path(url)
        state["answer"] = f"I opened a web search for {q} in your browser."
        return True, "Opened in browser."

    def step_open(note):
        note("opening search…")
        res = browser_client.open_url(q)
        if not res.get("ok"):
            return False, f"Couldn't load search results for {q}."
        state["page_text"] = res.get("text") or ""
        state["title"] = res.get("title") or q
        return True, "Search page opened."

    def step_extract(note):
        note("reading results…")
        _wait_for_dom("({ready: document.readyState === 'complete' && document.body && document.body.innerText.length > 200})", timeout_sec=5.0)
        fresh = browser_client.read_current_page()
        if fresh.get("ok") and fresh.get("text"):
            state["page_text"] = fresh["text"]
        if not state["page_text"].strip():
            return False, f"Opened search for {q}, but couldn't read the results."
        return True, "Extracted results."

    def step_summarize(note):
        if state["answer"]:
            return True, state["answer"]
        if summarize_fn:
            note("summarizing…")
            ans = (summarize_fn(f"Question: {q}\n\nSearch results:\n{state['page_text'][:2800]}", mode="browser_answer") or "").strip()
            if ans:
                return True, ans
        snippet = state["page_text"][:220].rsplit(" ", 1)[0] + "…"
        return True, snippet

    steps = [
        PlanStep(f"Search the web for “{q}”", step_api),
        PlanStep("Open in browser if needed", step_browser, settle_sec=0.2),
        PlanStep("Summarize findings", step_summarize, settle_sec=0.0),
    ]
    return execute_steps(f"Search: {q}", steps, emit=emit, cancel_ev=cancel_ev)


# ------------------------------------------------------------------ 4) Dynamic Multi-App Planner with Verification
_ACTION_VERBS = (
    r"find|read|open|search|look up|check|extract|summarize|add|create|set|save|"
    r"remember|draft|write|compose|send|message|whatsapp|play|watch|schedule|book|put|email|tell"
)
_MULTI_STEP_RE = re.compile(
    rf"(?:\band\s+then\b|,\s*then\b|\bafter\s+that\b|\bthen\s+(?:{_ACTION_VERBS})\b|"
    rf"\band\s+(?:also\s+)?(?:{_ACTION_VERBS})\b|,\s*(?:{_ACTION_VERBS})\b)",
    re.I,
)
_STEP_FAIL_RE = re.compile(
    r"^(?:error:|couldn'?t\b|failed\b|no file\b|no app\b|no notes\b|not found\b|"
    r"i couldn'?t\b|i didn'?t find\b|unavailable\b)",
    re.I,
)


def is_multi_step_request(text: str) -> bool:
    """True when a request clearly chains 2+ distinct actions across apps/tools."""
    t = (text or "").strip()
    if len(t.split()) < 6:
        return False
    return bool(_MULTI_STEP_RE.search(t))


def _render_dynamic_plan(title: str, steps: list[dict], statuses: list[str], note: str = "") -> str:
    """statuses[i] in {'pending','running','ok','fail'}."""
    marks = {"pending": "○", "running": "▶", "ok": "✓", "fail": "✗"}
    lines = [f"Plan: {title}"]
    for i, s in enumerate(steps):
        st = statuses[i]
        suffix = f" ({note})" if (st == "running" and note) else ""
        lines.append(f"{marks.get(st, '○')} {i + 1}. {s.get('label') or s.get('tool')}{suffix}")
    return "\n".join(lines)


class DynamicPlanRunner:
    """Generates, executes, verifies, and self-heals arbitrary multi-app tool plans."""

    def __init__(self, provider, tools: dict, emit=None, summarize_fn=None, cancel_ev=None):
        self.provider = provider
        self.tools = tools
        self.emit = emit
        self.summarize_fn = summarize_fn
        self.cancel_ev = cancel_ev

    def _plan_schema(self) -> dict:
        tool_names = sorted(self.tools.keys())
        return {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "label": {"type": "string"},
                            "tool": {"type": "string", "enum": tool_names},
                            "args": {"type": "object"},
                        },
                        "required": ["id", "label", "tool", "args"],
                    },
                },
            },
            "required": ["title", "steps"],
        }

    def _repair_schema(self) -> dict:
        tool_names = sorted(self.tools.keys())
        return {
            "type": "object",
            "properties": {
                "retry": {"type": "boolean"},
                "tool": {"type": "string", "enum": tool_names},
                "args": {"type": "object"},
            },
            "required": ["retry", "tool", "args"],
        }

    def _tool_catalog(self) -> str:
        return "\n".join(f"- {t.name}({t.params}): {t.desc}" for t in self.tools.values())

    def generate_plan(self, request: str, ctx_text: str) -> tuple[str, list[dict]]:
        sys_p = (
            "You are Delilah's multi-step task planner. Break the user's request into 2 to 5 ordered tool steps.\n"
            "Available tools:\n" + self._tool_catalog() + "\n\n"
            "Rules:\n"
            "- Use exact tool names and parameter names from the list above.\n"
            "- Use {{s1}}, {{s2}}, or {{prev}} in args when a step needs the output of an earlier step.\n"
            "- Keep each label short (3-6 words).\n"
            "- Never invent destructive actions. Output ONLY valid JSON matching the schema."
        )
        raw = self.provider.complete_json(
            sys_p,
            [{"role": "user", "content": f"Context:\n{ctx_text[:1200]}\n\nRequest: {request}"}],
            self._plan_schema(),
        )
        try:
            data = json.loads(raw)
        except Exception:
            return "", []
        title = (data.get("title") or request[:42]).strip()
        steps = [
            s for s in (data.get("steps") or [])
            if isinstance(s, dict) and s.get("tool") in self.tools
        ][:5]
        return title, steps

    @staticmethod
    def _verify_result(tool_name: str, result: str) -> tuple[bool, str]:
        txt = (result or "").strip()
        if not txt:
            return False, "empty output"
        if _STEP_FAIL_RE.search(txt):
            return False, txt[:140]
        if tool_name == "read_file" and len(txt) < 12:
            return False, "no readable file text"
        return True, ""

    def _resolve_args(self, step: dict, request: str, outputs: dict[str, str], prev_out: str) -> dict:
        tool = self.tools[step["tool"]]
        valid_params = [p for p in tool.params.replace("?", "").replace(" ", "").split(",") if p]
        raw_args = step.get("args") or {}
        needs_distill = False
        resolved: dict[str, str] = {}

        for k, v in raw_args.items():
            if k not in valid_params:
                continue
            s = str(v)
            if "{{" in s:
                for sid, out_val in outputs.items():
                    if f"{{{{{sid}}}}}" in s:
                        if len(out_val) > 220:
                            needs_distill = True
                        s = s.replace(f"{{{{{sid}}}}}", out_val[:800])
                if "{{prev}}" in s:
                    if len(prev_out) > 220:
                        needs_distill = True
                    s = s.replace("{{prev}}", prev_out[:800])
            resolved[k] = s

        # If upstream output was verbose (e.g. PDF/web text), distill concise clean args for this step
        if needs_distill and valid_params:
            arg_schema = {
                "type": "object",
                "properties": {p: {"type": "string"} for p in valid_params},
                "required": [k for k in resolved if k in valid_params],
            }
            sys_p = (
                f"Fill concise, clean arguments for tool '{tool.name}({tool.params})' using the earlier step output.\n"
                f"Step goal: {step.get('label')}. Overall user request: {request}.\n"
                "Extract only the key facts (e.g. amount, date, short message) — never paste raw document dumps."
            )
            try:
                raw = self.provider.complete_json(
                    sys_p,
                    [{"role": "user", "content": f"Draft args: {json.dumps(resolved)[:1800]}"}],
                    arg_schema,
                )
                refined = json.loads(raw)
                if isinstance(refined, dict):
                    for k, val in refined.items():
                        if k in valid_params and str(val).strip():
                            resolved[k] = str(val).strip()
            except Exception:
                pass
        return resolved

    def _attempt_repair(self, step: dict, args: dict, err: str, request: str) -> tuple[str, dict] | None:
        # Fast deterministic fallback for read_file in a specific folder -> broaden to all folders
        if step["tool"] == "read_file" and args.get("folder"):
            broader = dict(args)
            broader["folder"] = ""
            return "read_file", broader
        sys_p = (
            "A step in a multi-step plan failed verification. Decide whether to retry with repaired tool/args.\n"
            "Available tools:\n" + self._tool_catalog() + "\n"
            "If a simpler query, broader folder, or alternative tool can succeed, set retry=true with new tool & args."
        )
        msg = (
            f"User request: {request}\nFailed step: {step.get('label')}\n"
            f"Tool: {step['tool']}, Args: {json.dumps(args)}\nFailure: {err}"
        )
        try:
            raw = self.provider.complete_json(sys_p, [{"role": "user", "content": msg}], self._repair_schema())
            d = json.loads(raw)
            if d.get("retry") and d.get("tool") in self.tools:
                t = self.tools[d["tool"]]
                valid = [p for p in t.params.replace("?", "").replace(" ", "").split(",") if p]
                new_args = {k: str(v) for k, v in (d.get("args") or {}).items() if k in valid}
                if d["tool"] != step["tool"] or new_args != args:
                    return d["tool"], new_args
        except Exception:
            pass
        return None

    def run(self, request: str, ctx_text: str) -> tuple[str, list[dict]] | None:
        """Return (final_spoken_summary, calls_list), or None if no valid multi-step plan was produced."""
        title, steps = self.generate_plan(request, ctx_text)
        if len(steps) < 2:
            return None

        statuses = ["pending"] * len(steps)
        outputs: dict[str, str] = {}
        prev_out = ""
        calls: list[dict] = []

        def _push(idx: int, note: str = ""):
            if self.emit:
                self.emit("searching", _render_dynamic_plan(title, steps, statuses, note))
            marks = {"pending": "○", "running": "●", "ok": "✓", "fail": "✗"}
            trace = [f"{marks[statuses[i]]} {s.get('label') or s.get('tool')}" for i, s in enumerate(steps)]
            browser_client.push_trace("searching", title, steps[idx].get("label", ""), trace)

        for idx, step in enumerate(steps):
            if self.cancel_ev is not None and self.cancel_ev.is_set():
                return "Stopped.", calls
            statuses[idx] = "running"
            _push(idx, "running…")

            tool_name = step["tool"]
            args = self._resolve_args(step, request, outputs, prev_out)
            t0 = time.time()
            try:
                res = self.tools[tool_name].fn(**args)
            except Exception as e:
                res = f"error: {e}"
            ok, err = self._verify_result(tool_name, res)

            # Self-healing 1-step retry/replan if verification failed
            if not ok:
                _push(idx, "retrying…")
                repaired = self._attempt_repair(step, args, err, request)
                if repaired:
                    tool_name, args = repaired
                    try:
                        res = self.tools[tool_name].fn(**args)
                    except Exception as e:
                        res = f"error: {e}"
                    ok, err = self._verify_result(tool_name, res)

            ms = int((time.time() - t0) * 1000)
            calls.append({
                "tool": tool_name, "args": args, "result": res,
                "verified": ok, "ms": ms,
            })
            sid = step.get("id") or f"s{idx + 1}"
            outputs[sid] = str(res)
            prev_out = str(res)
            statuses[idx] = "ok" if ok else "fail"
            _push(idx, "verified" if ok else "failed")
            time.sleep(0.25)

        # Build concise spoken wrap-up
        ok_count = sum(1 for s in statuses if s == "ok")
        summary_lines = [
            f"{i + 1}. {steps[i].get('label')}: {'OK' if statuses[i] == 'ok' else 'FAILED'} — {calls[i]['result'][:220]}"
            for i in range(len(steps))
        ]
        if self.summarize_fn:
            ans = (self.summarize_fn(
                f"User asked: {request}\nPlan results ({ok_count}/{len(steps)} succeeded):\n" + "\n".join(summary_lines)
                + "\nGive a brief 1-2 sentence spoken update on what was done.",
                "summarize",
            ) or "").strip()
            if ans:
                return ans, calls
        last_ok = next((c["result"] for c in reversed(calls) if c["verified"]), "")
        if ok_count == len(steps):
            return last_ok or f"Done — completed all {len(steps)} steps.", calls
        return f"Finished {ok_count} of {len(steps)} steps. {last_ok}".strip(), calls


