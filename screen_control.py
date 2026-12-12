"""Screen vision (AT-SPI + RapidOCR + optional local VLM) and Wayland/XWayland mouse control."""
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from rapidfuzz import fuzz

import config
import context
import paths

ATSPI_HELPER = config.BASE / "atspi_helper.py"
PORTAL_SHOT = config.BASE / "portal_screenshot.py"
SCREENCAST_SHOT = config.BASE / "screencast_capture.py"
DEFAULT_SCREEN_PATH = str(paths.cache("snaps", "delilah_screen.png"))

import gc
import threading
import time
_ocr = None
_ocr_lock = threading.Lock()
_ocr_last_used = 0.0
_vlm = None
_vlm_lock = threading.Lock()
_vlm_last_used = 0.0
_reaper_started = False


def _ensure_reaper():
    global _reaper_started
    if _reaper_started:
        return
    _reaper_started = True

    def _loop():
        global _ocr, _vlm
        while True:
            time.sleep(30.0)
            now = time.time()
            freed = False
            if _ocr is not None and (now - _ocr_last_used) > 120.0:
                with _ocr_lock:
                    if _ocr is not None and (time.time() - _ocr_last_used) > 120.0:
                        _ocr = None
                        freed = True
            if _vlm is not None and (now - _vlm_last_used) > 120.0:
                with _vlm_lock:
                    if _vlm is not None and (time.time() - _vlm_last_used) > 120.0:
                        _vlm = None
                        freed = True
            if freed:
                gc.collect()

    threading.Thread(target=_loop, daemon=True, name="delilah-vision-reaper").start()


def _get_ocr():
    global _ocr, _ocr_last_used
    _ensure_reaper()
    if _ocr is None:
        with _ocr_lock:
            if _ocr is None:
                from rapidocr_onnxruntime import RapidOCR
                _ocr = RapidOCR()
    _ocr_last_used = time.time()
    return _ocr


def _non_black(path: str) -> bool:
    try:
        import numpy as np
        from PIL import Image
        return Path(path).is_file() and int(np.asarray(Image.open(path)).max()) > 0
    except Exception:
        return False


def capture_screen(path: str = DEFAULT_SCREEN_PATH, allow_portal: bool = False) -> str | None:
    """Capture screen to PNG. Filters out blank XWayland captures; optionally uses Wayland portal."""
    Path(path).unlink(missing_ok=True)
    try:
        from PyQt6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None and app.primaryScreen() is not None:
            px = app.primaryScreen().grabWindow(0)
            if not px.isNull() and px.save(path, "PNG"):
                if _non_black(path):
                    return path
                Path(path).unlink(missing_ok=True)
    except Exception:
        pass

    env = dict(os.environ)
    if sys.platform.startswith("linux"):
        env["QT_QPA_PLATFORM"] = "xcb"
    code = (
        "import sys; from PyQt6.QtWidgets import QApplication; "
        "app = QApplication(sys.argv); "
        f"px = app.primaryScreen().grabWindow(0); "
        f"ok = (not px.isNull()) and px.save({path!r}, 'PNG'); "
        "sys.exit(0 if ok else 1)"
    )
    try:
        r = subprocess.run([sys.executable, "-c", code], env=env, timeout=5,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode == 0:
            if _non_black(path):
                return path
            Path(path).unlink(missing_ok=True)
    except Exception:
        pass

    # Zero-popup persistent PipeWire ScreenCast capture (silent if token cached; 1-time prompt if allow_portal)
    if SCREENCAST_SHOT.is_file():
        cmd = ["/usr/bin/python3", str(SCREENCAST_SHOT), path]
        if not allow_portal:
            cmd.append("--silent-only")
        try:
            r = subprocess.run(cmd, timeout=6 if not allow_portal else 20,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if r.returncode == 0 and _non_black(path):
                return path
        except Exception:
            pass

    if allow_portal and PORTAL_SHOT.is_file():
        try:
            r = subprocess.run(["/usr/bin/python3", str(PORTAL_SHOT), path], timeout=15,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if r.returncode == 0 and _non_black(path):
                return path
        except Exception:
            pass
    return None


def _atspi_elements() -> list[dict]:
    try:
        r = subprocess.run(["/usr/bin/python3", str(ATSPI_HELPER), "list"],
                           capture_output=True, text=True, timeout=2.5)
        if r.returncode == 0 and r.stdout.strip():
            return json.loads(r.stdout.strip())
    except Exception:
        pass
    return []


def _ocr_items(img_path: str) -> list[tuple[int, int, str, float]]:
    ocr = _get_ocr()
    res, _ = ocr(img_path)
    out = []
    for box, text, conf in (res or []):
        t = (text or "").strip()
        if not t:
            continue
        xs = [pt[0] for pt in box]
        ys = [pt[1] for pt in box]
        cx = int(sum(xs) / len(xs))
        cy = int(sum(ys) / len(ys))
        out.append((cx, cy, t, float(conf)))
    return out


def find_on_screen(target: str, allow_portal: bool = True) -> tuple[int, int, str] | None:
    """Locate a UI button/link/label on screen using AT-SPI first, then RapidOCR."""
    q = re.sub(r"^(?:the|a|an)\s+", "", target.strip().lower()).strip()
    if not q:
        return None

    # 1) Fast accessibility tree match (~30-150 ms, zero prompts on Wayland)
    elems = _atspi_elements()
    best_el, best_sc = None, 0.0
    for el in elems:
        name = el.get("name", "")
        nl = name.lower()
        sc = max(fuzz.ratio(q, nl), 0.96 * fuzz.token_set_ratio(q, nl))
        if el.get("role") in ("push button", "link", "menu item", "toggle button", "tab"):
            sc += 3.0
        if sc > best_sc:
            best_sc, best_el = sc, el
    if best_el and best_sc >= 80.0:
        return int(best_el["cx"]), int(best_el["cy"]), best_el["name"]

    # 2) Visual OCR match on live screenshot (~250 ms)
    img = capture_screen(allow_portal=allow_portal)
    if not img:
        return None
    best_ocr, best_osc = None, 0.0
    for cx, cy, text, conf in _ocr_items(img):
        tl = text.lower()
        sc = max(fuzz.ratio(q, tl), 0.95 * fuzz.token_set_ratio(q, tl))
        if sc > best_osc:
            best_osc, best_ocr = sc, (cx, cy, text)
    if best_ocr and best_osc >= 76.0:
        return best_ocr
    return None


def read_screen_text(max_chars: int = 1800, allow_portal: bool = False) -> str:
    """Return active window, selection, AT-SPI UI labels, Hub browser DOM, and optional OCR text."""
    parts = []
    win = {}
    try:
        win = context.focused_window() or {}
        if win.get("title"):
            parts.append(f"Active window: {win.get('app', '')} - {win['title']}".strip(" -"))
    except Exception:
        pass

    try:
        sel = context.selection()
        if sel:
            parts.append(f"Selected text: {sel[:500]}")
    except Exception:
        pass

    # If Delilah Hub's browser is active, read full rendered DOM directly
    if "delilah hub" in (win.get("title") or "").lower():
        try:
            import browser_client
            pg = browser_client.read_current_page()
            if pg.get("ok") and pg.get("text"):
                parts.append(f"Browser page ({pg.get('title', '')}): {pg['text'][:1000]}")
        except Exception:
            pass

    elems = _atspi_elements()
    if elems:
        seen = []
        app_hint = (win.get("app") or "").lower()
        prioritized = [e for e in elems if app_hint and app_hint in (e.get("app") or "").lower()] or elems
        for e in prioritized:
            n = e.get("name", "").strip()
            if n and n not in seen:
                seen.append(n)
            if len(seen) >= 25:
                break
        if seen:
            parts.append("Visible UI items: " + ", ".join(seen))

    img = capture_screen(allow_portal=allow_portal)
    if img:
        lines = [t for _, _, t, _ in _ocr_items(img)]
        if lines:
            parts.append("Screen text: " + " ".join(lines))
    return "\n".join(parts)[:max_chars]


def describe_screen_vlm(prompt: str = "What is on the screen right now?") -> str | None:
    """Use optional cloud vision (Gemini / OpenRouter) or local multimodal VLM if configured, else None."""
    try:
        import cloud_llm
        if cloud_llm.vision_provider():
            img = capture_screen(allow_portal=True)
            if img:
                ans = cloud_llm.describe_image(img, prompt)
                if ans:
                    return ans
    except Exception:
        pass
    if not (config.VISION_MODEL.is_file() and config.VISION_MMPROJ.is_file()):
        return None
    img = capture_screen()
    if not img:
        return None
    try:
        import base64
        with _vlm_lock:
            global _vlm, _vlm_last_used
            _ensure_reaper()
            if _vlm is None:
                from llama_cpp import Llama
                from llama_cpp.llama_chat_format import Llava15ChatHandler
                handler = Llava15ChatHandler(clip_model_path=str(config.VISION_MMPROJ), verbose=False)
                _vlm = Llama(model_path=str(config.VISION_MODEL), chat_handler=handler,
                             n_ctx=2048, n_threads=config.LLM_THREADS, verbose=False)
            _vlm_last_used = time.time()
            uri = "data:image/png;base64," + base64.b64encode(Path(img).read_bytes()).decode()
            out = _vlm.create_chat_completion(
                messages=[{"role": "user", "content": [
                    {"type": "image_url", "image_url": {"url": uri}},
                    {"type": "text", "text": prompt},
                ]}],
                max_tokens=160, temperature=0.1,
            )
            return out["choices"][0]["message"]["content"].strip()
    except Exception:
        return None


# -------------------------------------------------------------------------- mouse control
def _mouse_pos() -> tuple[int, int] | None:
    try:
        out = subprocess.check_output(["xdotool", "getmouselocation"], text=True, timeout=1.5, stderr=subprocess.DEVNULL)
        mx = re.search(r"x:(\d+)", out)
        my = re.search(r"y:(\d+)", out)
        if mx and my:
            return int(mx.group(1)), int(my.group(1))
    except Exception:
        pass
    return None


def _move_abs(x: int, y: int):
    x, y = max(0, int(x)), max(0, int(y))
    if os.environ.get("XDG_SESSION_TYPE") != "wayland":
        try:
            subprocess.run(["xdotool", "mousemove", str(x), str(y)],
                           timeout=2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            pos = _mouse_pos()
            if pos and abs(pos[0] - x) <= 5 and abs(pos[1] - y) <= 5:
                return
        except Exception:
            pass
    # Wayland via /dev/uinput: single-jump libinput acceleration is ~5.73 px per mickey
    try:
        subprocess.run(["ydotool", "mousemove", "--delay", "10", "--", "-3000", "-3000"],
                       timeout=2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.05)
        mx, my = max(1, int(round(x * 0.1745))), max(1, int(round(y * 0.1745)))
        subprocess.run(["ydotool", "mousemove", "--delay", "10", "--", str(mx), str(my)],
                       timeout=2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def click_at(x: int, y: int, button: str = "left", double: bool = False):
    _move_abs(x, y)
    time.sleep(0.06)
    btn_num = {"left": "1", "middle": "2", "right": "3"}.get(button, "1")
    if os.environ.get("XDG_SESSION_TYPE") != "wayland":
        try:
            cmd = ["xdotool", "click"] + (["--repeat", "2", "--delay", "80"] if double else []) + [btn_num]
            r = subprocess.run(cmd, timeout=2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if r.returncode == 0:
                return
        except Exception:
            pass
    try:
        subprocess.run(["ydotool", "click", "--delay", "20", btn_num],
                       timeout=2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if double:
            time.sleep(0.08)
            subprocess.run(["ydotool", "click", "--delay", "20", btn_num],
                           timeout=2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def click_target(target: str, button: str = "left", double: bool = False) -> tuple[bool, str]:
    try:
        win = context.focused_window() or {}
        if "delilah hub" in (win.get("title") or "").lower() and button == "left" and not double:
            import browser_client
            res = browser_client.click_in_browser(target)
            if res.get("ok"):
                return True, f"Clicked {res.get('clicked', target)}."
    except Exception:
        pass
    hit = find_on_screen(target)
    if not hit:
        return False, f"I couldn't find “{target}” on the screen."
    x, y, label = hit
    click_at(x, y, button=button, double=double)
    verb = "Double-clicked" if double else ("Right-clicked" if button == "right" else "Clicked")
    return True, f"{verb} {label}."


def drag_coords(x1: int, y1: int, x2: int, y2: int) -> tuple[bool, str]:
    try:
        subprocess.run(
            ["xdotool", "mousemove", str(x1), str(y1), "mousedown", "1",
             "mousemove", "--sync", str(x2), str(y2), "mouseup", "1"],
            check=True, timeout=4, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return True, "Dragged across screen."
    except Exception:
        return False, "Couldn't perform mouse drag."


def drag_between(start_target: str, end_target: str) -> tuple[bool, str]:
    h1 = find_on_screen(start_target)
    if not h1:
        return False, f"I couldn't find “{start_target}” on the screen."
    h2 = find_on_screen(end_target)
    if not h2:
        return False, f"I couldn't find “{end_target}” on the screen."
    ok, _ = drag_coords(h1[0], h1[1], h2[0], h2[1])
    return (True, f"Dragged {h1[2]} to {h2[2]}.") if ok else (False, "Couldn't drag between those items.")


def scroll(direction: str = "down", amount: int = 5) -> str:
    d = direction.lower().strip()
    btn = {"up": "4", "down": "5", "left": "6", "right": "7"}.get(d, "5")
    try:
        r = subprocess.run(
            ["xdotool", "click", "--repeat", str(max(1, amount)), "--delay", "35", btn],
            timeout=3, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        if r.returncode == 0:
            return f"Scrolled {d}."
    except Exception:
        pass
    key = "Prior" if d == "up" else "Next"
    subprocess.run(["ydotool", "key", key], timeout=2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return f"Scrolled {d}."
