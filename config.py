"""Delilah settings.

Two ways to change a setting:
  1. Edit the defaults below.
  2. (Recommended) Put overrides in ~/.config/delilah/config.toml so they
     survive code updates. Keys are case-insensitive, e.g.

         use_llm = false
         voice_speed = 1.1
         wake_min_confidence = 0.6
         [aliases]
         "my music" = "spotify"

     Dicts (like [aliases]) are merged into the defaults; everything else replaces them.

Restart the assistant after changing anything. Run `python config.py` to
print the effective settings and any problems found.
"""
import os
import sys
from pathlib import Path

import paths

BASE = Path(__file__).resolve().parent     # the program: code, sounds, artwork. Never personal data (see paths.py)
MODELS = paths.models_dir()
USER_CONFIG = Path(os.environ.get("DELILAH_CONFIG",
                                  paths.config("config.toml")))

# =============================================================================
# Wake & cancel
# =============================================================================
# Only these phrases wake the assistant. Keep them short and distinctive: every
# extra phrase adds false wake-ups.
WAKE_PHRASES = [
    "delilah",
    "hey delilah",
    "samson",        # calling Samson wakes her up speaking in Samson's voice; "Delilah" switches back
    "hey samson",
    "sam",           # short for Samson (short names wake by mistake a little more often, e.g. "salmon")
    "hey sam",
]
WAKE_MIN_CONFIDENCE = 0.55   # 0-1. Raise if it wakes by itself, lower if it misses you.
WAKE_STRIP_FUZZ = 75         # 0-100. How loosely a repeated "Delilah" is stripped from the command.

# Said at any time (no wake word needed) to stop whatever Delilah is doing.
CANCEL_PHRASES = [
    "never mind",
    "nevermind",
    "cancel",
    "cancel that",
    "stop that",
    "stop talking",
    "forget it",
]

# =============================================================================
# Listening
# =============================================================================
SAMPLE_RATE = 16000            # Hz. Vosk and Whisper expect 16 kHz; don't change.
COMMAND_TIMEOUT_SEC = 7        # wait this long for you to start talking after waking
SILENCE_AFTER_SPEECH_SEC = 0.85  # Silero VAD pause (850 ms) so natural mid-sentence breaths don't cut off long commands
MAX_COMMAND_SEC = 15           # hard cap on one spoken command
FOLLOWUP_WINDOW_SEC = 8        # keep listening for a follow-up without the wake word (0 = off)

# Conversation mode: "how are you doing?", opinions, small talk -> a real chat, not a web search
CHAT_ENABLED = True
CHAT_FOLLOWUP_WINDOW_SEC = 20   # during a conversation, reply without the wake word for this long
CHAT_SESSION_IDLE_SEC = 300     # a conversation ends after this much silence
CHAT_MAX_TOKENS = 160           # length cap for one spoken reply
CHAT_MAX_SENTENCES = 3          # spoken replies stop after this many sentences
CHAT_HISTORY_CHARS = 8000       # how much of the conversation is remembered (oldest turns drop first)
MIC_MIN_RMS = 0.004            # fallback floor if ONNX VAD unavailable
WHISPER_MAX_NO_SPEECH = 0.65   # drop Whisper segments it thinks are probably not speech
VAD_START_THRESHOLD = 0.50     # Silero VAD speech probability (0-1) to mark speech start
VAD_END_THRESHOLD = 0.32       # Silero VAD lower hysteresis threshold for end-of-speech
NATURAL_BARGE_IN = True        # interrupt Delilah mid-sentence just by talking (no wake word needed)
BARGE_IN_VAD_THRESHOLD = 0.78  # Silero probability required to interrupt active TTS
BARGE_IN_MIN_RMS = 0.032       # near-field voice floor to reject speaker echo
BARGE_IN_FRAMES = 8            # consecutive 32 ms frames (256 ms) of speech to trigger barge-in

# =============================================================================
# Speech models
# =============================================================================
SILERO_VAD_MODEL = BASE / "assets" / "vad" / "silero_vad_v6.onnx"   # 1 MB, ships with the program
SPEAKER_ID_MODEL = MODELS / "speaker" / "wespeaker_en_voxceleb_CAM++_LM.onnx"  # 28 MB local voiceprint & speaker diarization ONNX
MEETING_SPEAKER_ID = True      # separate speakers by voice & vocal range locally and remember renamed speakers
VOSK_MODEL = MODELS / "vosk-model-small-en-us-0.15"   # wake word + cancel
WHISPER_DIR = MODELS / "whisper"
WHISPER_MODEL = "base.en"      # "small.en" = better with accents, ~2x slower
WHISPER_THREADS = 2             # 2 compute threads + PASSIVE OpenMP = fast STT at <=25% of an 8-core CPU
WHISPER_RECHECK_MODEL = "small.en"   # re-hears commands the fast model wasn't sure of ("" = off)
WHISPER_RECHECK_BELOW = -0.30        # confidence (avg log-prob) below which a command is re-checked

# =============================================================================
# Voice (text-to-speech)
# =============================================================================
TTS_ENGINE = "pocket"           # Which voice speaks. "pocket" is Delilah's own voice. "kokoro" and "piper" are lighter stand-ins and "system" is the computer's built-in voice: none of them sound like her, and replies start later because each sentence is prepared in full before she speaks
POCKET_VOICE = str(next((p for p in (BASE / "sounds" / "voices" / "delilah_sultry.safetensors", BASE / "sounds" / "voices" / "delilah_soft.safetensors", BASE / "sounds" / "voices" / "delilah_soft.wav") if p.exists()), "alba"))  # predefined voice ("alba", ...) or path to .wav. Previous: delilah_soft, custom_yt_clean.wav
VOICE = "delilah"               # Whose voice she speaks with (her own engine only): "delilah", or "samson" for the deep male alternate voice
KOKORO_MODEL = MODELS / "kokoro" / "kokoro-v1.0.int8.onnx"
KOKORO_VOICES = MODELS / "kokoro" / "voices-v1.0.bin"
KOKORO_VOICE_NAME = "af_nicole:0.6,af_bella:0.4"  # single voice or "name:weight,..." blend
PIPER_VOICE = MODELS / "piper" / "en_US-lessac-high.onnx"  # used if Kokoro is missing
VOICE_SPEED = 0.95              # 1.0 = normal; sensible range 0.8-1.4
EMOTIONAL_VOICE = True          # adaptive voice emotions (neutral/jovial/curious/stern/calm/urgent) via voice bank + prosody EQ
PAUSE_MEDIA_WHILE_SPEAKING = True   # pause music/videos while Delilah talks (no crackle), resume after
MEDIA_RESUME_DELAY_SEC = 2.0        # wait this long after she finishes before resuming what she paused
SELF_ECHO_WINDOW_SEC = 15.0         # ignore "commands" that repeat what she said this recently (her own voice echoing back)
PAUSE_MEDIA_ON_WAKE = True          # pause videos/music while you give a command after "Delilah", then resume
WAKE_VERIFY_WHILE_MEDIA = True     # while videos/music play, double-check "Delilah" with Whisper before waking
NOTIFICATION_KEEP_HOURS = 24        # delete indexed notifications older than this (0 = keep forever)
ECHO_CANCEL = "aec3"                # aec3 = WebRTC AEC3 like Google Meet (best); pipewire = older system canceller; off

BEEP_ON_WAKE = True
WAKE_SOUND = str(BASE / "sounds" / "ui" / "wake.wav")

# Short clips are pre-rendered once, so changing these costs one re-render at startup.
WAKE_REPLIES = [
    "Yeah?",
    "What's up?",
    "I'm here.",
    "Hey?",
    "Go ahead.",
    "Mm-hmm?",
    "Listening.",
]
CANCEL_REPLIES = [
    "Okay.",
    "Got it, stopped.",
]
WORKING_REPLIES = [
    "Working on it!",
    "Give me a sec.",
    "On it.",
    "Let me think.",
]
LOCAL_SEARCH_REPLIES = [
    "Let me check.",
]
DICTATE_START_REPLY = "Dictation on. Say stop dictation or never mind when done."
UNSURE_PROMPT = "I am not sure, do you want me to run a quick search?"
REFUSE_PROMPT = "I'm sorry, but I can't do that."

# =============================================================================
# Understanding (router + local LLM)
# =============================================================================
ROUTER_THRESHOLD = 0.64     # 0-1. MiniLM fast-path; lower = more commands skip the LLM
MATCH_THRESHOLD = 80        # 0-100. Fuzzy app-name match strictness

USE_LLM = True              # False = no LLM, fuzzy matching only (~200 MB RAM total)
LLM_MODEL = MODELS / "qwen2.5-1.5b-instruct-q4_k_m.gguf"
LLM_THREADS = 2                 # 2 compute threads + PASSIVE OpenMP = snappy replies at <=25% of an 8-core CPU
LLM_IDLE_UNLOAD_SEC = 900   # keep Qwen warm in RAM for 15 min of active use before unloading
VISION_MODEL = MODELS / "vision" / "SmolVLM-500M-Instruct-Q8_0.gguf"
VISION_MMPROJ = MODELS / "vision" / "mmproj-SmolVLM-500M-Instruct-Q8_0.gguf"

# Kev: local decision model (vendor/kev). Gives calibrated yes/no and multiple-choice
# answers in one pass. Used for routing, "was that for me?", yes/no answers and risk.
# If it isn't running, Delilah silently uses her built-in logic instead.
USE_KEV = False             # A second small model that double-checks which tool a request needs, so fewer alarm, reminder and calendar mix-ups: 28 of 32 right in tests, and it knows when it is unsure, so Delilah asks instead of guessing. It costs about 1.7 GB of memory and, without a graphics card, 2 to 5 seconds on each request that uses it; it does not make answers faster. Everyday commands never reach it, and when it is slow or not running Delilah uses her built-in logic. Off by default.
KEV_MODEL = "jaredpalmer/kev-0.8b@v1.0"
KEV_PORT = 8009
KEV_DTYPE = "bf16"          # bf16 ~1.7 GB RAM, ~2-5 s/decision; fp32 ~5 GB RAM, ~1-3 s
KEV_THREADS = 1
KEV_TIMEOUT_SEC = 8         # give up and fall back after this long
KEV_DECISIONS = ["route", "yes_no"]  # which decisions use Kev: route, yes_no, for_me, risky
# Calibrated on Delilah's own test set (Kev-0.8B, 2026-12-01): every wrong route had confidence <= 0.34.
KEV_ROUTE_CONFIDENT = 0.35  # trust Kev's tool choice at or above this confidence
KEV_ROUTE_ASK_GAP = 0.12    # alarm/reminder/calendar/timer this close -> ask "X or Y?"
KEV_FOR_ME_MIN = 0.35       # (for_me) follow-up speech below this is ignored. Unreliable on 0.8B, so off by default
KEV_RISKY_MAX = 0.80        # (risky) above this -> refuse. Weak on 0.8B, so off by default

SEARCH_URL = "https://www.google.com/search?q={}"
SEARXNG_URL = "http://127.0.0.1:8080"
SEARCH_API_FIRST = True     # answer web questions from search APIs (SearXNG, DuckDuckGo) first; open the browser only if they find nothing
CHROME_CDP_URL = "http://127.0.0.1:9222"
WHATSAPP_CDP_URL = "http://127.0.0.1:9223"  # Electron DevTools port for exact WhatsApp Desktop DOM control

# Spoken name -> installed app name. Add nicknames or words it keeps mishearing.
ALIASES = {
    "browser": "firefox",
    "web browser": "firefox",
    "fire fox": "firefox",
    "chrome": "google chrome",
    "google chrome": "google chrome",
    "terminal": "terminal",
    "command line": "terminal",
    "files": "files",
    "file manager": "files",
    "my files": "files",
    "vs code": "visual studio code",
    "vscode": "visual studio code",
    "visual studio": "visual studio code",
    "code editor": "visual studio code",
    "settings": "settings",
    "calculator": "calculator",
    "telegram": "telegram",
    "whatsapp": "whatsapp",
    "whats app": "whatsapp",
    "video player": "vlc",
}

# =============================================================================
# Smart agent (local LLM that can use tools and ask clarifying questions)
# =============================================================================
AGENT_PROVIDER = "hybrid"   # "hybrid" (optional cloud if key set, else local), "local", "gemini", "groq" or "openrouter"
PRIVATE_DATA_LOCAL_ONLY = True  # never send private emails/chats/bank/keys/DB context to cloud LLMs (local fallback)
GEMINI_API_KEY = ""         # optional free AI Studio key for complex reasoning & screen vision
GEMINI_MODEL = "gemini-2.5-flash"
GROQ_API_KEY = ""           # optional free Groq key (llama-3.3-70b-versatile)
GROQ_MODEL = "llama-3.3-70b-versatile"
OPENROUTER_API_KEY = ""     # optional OpenRouter key (openrouter.ai/keys); the models below are free
OPENROUTER_MODEL = "nvidia/nemotron-3.5-super-vl:free"         # hard reasoning, the agent, screen vision
OPENROUTER_FAST_MODEL = "nvidia/nemotron-3.5-lightning:free"   # quick chat replies and summaries
SMART_CLIPBOARD_PILL = True # show opt-in Summarize / Explain / Save to KB pill on copy
AGENT_MAX_STEPS = 5         # tool calls per request before Delilah answers
AGENT_MAX_QUESTIONS = 2     # clarifying questions per request
ASK_TIMEOUT_SEC = 8         # how long to wait for your answer to a question
LLM_CONTEXT_TOKENS = 2048     # right-sized KV cache for 4-core CPU speed & low RAM (cuts init 3x, saves ~140 MB)

# What Delilah may look at when you ask something. Remove any you don't want.
#   window = focused app & title, selection = highlighted text, clipboard,
#   system = battery & now playing, weather, history = recent conversation
CONTEXT_SOURCES = ["window", "selection", "clipboard", "system", "weather", "history"]

# =============================================================================
# Alarms, reminders, calendar, weather
# =============================================================================
ALARM_SNOOZE_MIN = 5
ALARM_RING_MAX_SEC = 300    # stop ringing (marked missed) after 10 minutes
ALARM_STOP_PHRASES = ["stop", "stop the alarm", "turn off the alarm", "dismiss", "i'm up", "i am awake", "okay"]
ALARM_SNOOZE_PHRASES = ["snooze", "snooze it", "five more minutes", "later"]
CALENDAR_NAME = ""          # "" = your default GNOME calendar ("Personal")
CALENDAR_DEFAULT_DURATION_MIN = 60
CALENDAR_DEFAULT_ALERT_MIN = 15
CALENDAR_PREFER_GOOGLE = True   # once a Google account is linked, new events go to its main calendar
PLAN_DAY_START_HOUR = 8         # free-time search and "plan …" only look between these hours
PLAN_DAY_END_HOUR = 21
WEATHER_LAT = None          # None = use the location saved in GNOME Weather
WEATHER_LON = None
WEATHER_PLACE = ""
WEATHER_CACHE_MIN = 20

# =============================================================================
# Sounds & loading text
# =============================================================================
UI_SOUNDS = True            # chimes for wake, success, error, reminders, etc.
UI_SOUND_VOLUME = 0.9       # 0-1
# Status lines rotate through these while Delilah works.
LOADING_TEXTS = {
    "thinking": ["Thinking…", "Working it out…", "Putting it together…", "One moment…", "Almost ready…"],
    "searching": ["Looking that up…", "Searching…", "Checking…", "On it…"],
    "warming": ["Warming up…", "Getting ready…"],
    "calendar": ["Checking your calendar…", "Looking at your schedule…"],
    "weather": ["Checking the sky…", "Getting the forecast…"],
    "files": ["Looking through your files…", "Searching your computer…"],
}
GREETINGS = {               # first wake of each part of the day
    "morning": ["Good morning!", "Morning! What can I do?"],
    "afternoon": ["Good afternoon.", "Hey, good afternoon."],
    "evening": ["Good evening.", "Evening! What's up?"],
}
CONFIRM_REPLIES = ["Done.", "All set.", "Got it.", "Sorted."]

# =============================================================================
# Overlay
# =============================================================================
THEME = "blue"              # Hub & Delilah theme: blue, green, black, white, cyan, violet, amber
AVATAR_MODE = "both"        # "both" | "floating" | "pill" | "orb"
AVATAR_SYNC_OFFSET_MS = 60  # lip-sync latency compensation: raise if lips move before the voice, lower if after
PILL_COLOR = "#000000"      # the pill's body colour (pure black)
START_TUCKED = False        # start as a small dot instead of the full pill
AUTO_EXPAND_ON_WAKE = True  # open the pill when the wake word is heard
AUTO_TUCK_AFTER_SEC = 3     # tuck back after this long idle (0 = never)

# =============================================================================
# Proactive Monitors (Task Manager & Notifications)
# =============================================================================
MONITOR_SYSTEM = True           # watch /proc for unusual CPU/RAM activity
SYSTEM_ALERT_CPU_PCT = 60.0     # sustained app CPU % to trigger an alert
SYSTEM_ALERT_MEM_PCT = 28.0     # single app RAM % (+450 MB spike) to trigger an alert
READ_NOTIFICATIONS = True       # read incoming desktop notifications aloud
NOTIFICATION_MODE = "read_only" # "read_only" | "only_read_urgent" | "answer_very_urgent" | "answer_urgent" | "read_and_respond" | "answer_all" | "ignore_all"
PILL_REPLACES_OS_BANNERS = True # show incoming notifications on Delilah's pill only (suppress duplicate desktop pop-up banners while running; restored on pause/exit)
WORK_TRACKER = True             # track active apps/tasks & time spent today
WORK_BREAK_REMINDERS = True     # suggest a break after sustained work
WORK_BREAK_MIN = 60             # continuous active minutes before suggesting a break
WORK_IDLE_RESET_MIN = 10        # idle minutes that reset the continuous work streak
WORK_AWAY_MIN = 5               # minutes without a key press or mouse move before time stops counting
IPHONE_BLUETOOTH = True         # allow the iPhone notifications link (switch it on in Hub → Settings → Your iPhone)
PHONE_LINK = True               # let your iPhone reach Delilah over your home Wi-Fi (Siri shortcuts, the phone page)
PHONE_LINK_PORT = 8765          # the port it listens on; only devices on your network with your phone key get in
QUIET_IN_FOCUS = True           # during a focus session, hold everything that isn't urgent
FOCUS_BLOCKS_APP_POPUPS = True  # ...and switch off other apps' pop-ups (Do Not Disturb) until it ends
QUIET_IN_MEETINGS = True        # hold reminders and notices while you are on a call, recording notes or a memo, or dictating
PROACTIVE_CHECKIN = True        # ask "How's work going?" / "Are you still there?" when quiet
CHECKIN_INTERVAL_MIN = 45       # minutes without voice interaction before checking in

# =============================================================================
# Tasks
# =============================================================================
TASKS_FROM_URGENT = True        # urgent notifications / urgent email become tasks with a due time
TASKS_AI_DUE = True             # let the AI decide each such task's wording and due time (rules decide instantly first)

# =============================================================================
# Automations ("when <trigger>, do <actions>": Hub → Automations, or say "create an automation")
# =============================================================================
AUTOMATIONS = True              # run the automation engine
AUTOMATION_PORT = 8768          # webhooks: http://127.0.0.1:8768/hook/<token> (this computer only)

# =============================================================================
# Inbox (Gmail through GNOME Online Accounts; read-only, nothing is marked read in Gmail)
# =============================================================================
NEWS = True                     # three news editions a day (times, topics and country in Hub → News)
NEWS_COUNTRY = "NG"             # home country: its stories come first, then the world
NEWS_AI_RECAP = True            # the evening "day in summary" is written by the local AI (~30 s, built ahead)
MAIL_WATCH = True               # keep a live connection so new email shows up the moment it arrives
MAIL_ANNOUNCE = "important"     # say new email out loud: "urgent" | "important" (urgent + important) | "all" | "off"
MAIL_WINDOW_DAYS = 3            # "unread" means unread email from the last N days (older backlog is ignored)

# =============================================================================
# Outbound Messaging (Email / Telegram — optional, set in config.toml or env)
# =============================================================================
SMTP_HOST = "smtp.gmail.com"    # SMTP server for sending email replies
SMTP_PORT = 465                 # 465 (SSL) or 587 (STARTTLS)
SMTP_USER = ""                  # your email address (or DELILAH_SMTP_USER env)
SMTP_APP_PASSWORD = ""          # app password (or DELILAH_SMTP_PASSWORD env)
TELEGRAM_BOT_TOKEN = ""         # optional BotFather token (or DELILAH_TELEGRAM_TOKEN env)
TELEGRAM_DEFAULT_CHAT_ID = ""   # optional fallback Telegram chat_id

# =============================================================================
# Updates
# =============================================================================
GITHUB_REPO = ""                # GitHub repository ("owner/repo" or URL) for 1-click updates & bug fixes
UPDATE_CHANNEL = "latest"       # "latest" (GitHub commits + bug fixes) or "stable" (tagged GitHub Releases)
UPDATE_URL = ""                 # optional custom latest.json URL; overrides GITHUB_REPO when set
AUTO_UPDATE_CHECK = True        # look for a new version once a day and tell you; nothing installs without you pressing Update



# =============================================================================
# Loading user overrides & checking settings (no settings below this line)
# =============================================================================
_DEFAULTS = {k: v for k, v in globals().items() if k.isupper()}
WARNINGS: list[str] = []


def _coerce(key, value, default):
    """Convert a TOML value to the type of its default, or raise ValueError."""
    if isinstance(default, Path):
        return Path(os.path.expanduser(str(value)))
    if isinstance(default, bool):
        if isinstance(value, bool):
            return value
        raise ValueError("expected true/false")
    if isinstance(default, (int, float)) and not isinstance(value, bool):
        if isinstance(value, (int, float)):
            if isinstance(default, float):
                return float(value)
            if float(value).is_integer():
                return int(value)
            raise ValueError("expected a whole number")
        raise ValueError("expected a number")
    if isinstance(default, dict):
        if not isinstance(value, dict):
            raise ValueError("expected a table")
        return {**default, **{str(k).lower(): str(v).lower() for k, v in value.items()}}
    if isinstance(default, list):
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            raise ValueError("expected a list of strings")
        return value
    if isinstance(default, str):
        if isinstance(value, str):
            return value
        raise ValueError("expected a string")
    return value


ALT_VOICES = {"samson": BASE / "sounds" / "voices" / "samson.safetensors"}


WAKE_NAMES = {"delilah": "delilah", "samson": "samson", "sam": "samson"}   # word heard -> who answers


def called_name(text: str) -> str:
    """Which voice a wake transcript called ("delilah" / "samson"), or ""."""
    words = text.lower().split()
    return next((who for w, who in WAKE_NAMES.items() if w in words), "")


def pocket_voice() -> str:
    """The voice spec the pocket engine speaks with: an alternate voice when chosen and present, else POCKET_VOICE."""
    alt = ALT_VOICES.get(str(globals().get("VOICE", "delilah")).lower())
    return str(alt) if alt and alt.exists() else str(POCKET_VOICE)


def _load_user_config():
    if not USER_CONFIG.is_file():
        return
    try:
        import tomllib
        with open(USER_CONFIG, "rb") as f:
            data = tomllib.load(f)
    except Exception as e:
        WARNINGS.append(f"{USER_CONFIG}: could not read ({e}); using defaults")
        return
    g = globals()
    for raw_key, value in data.items():
        key = raw_key.upper()
        if key not in _DEFAULTS or key == "BASE":
            WARNINGS.append(f"{USER_CONFIG}: unknown setting '{raw_key}' ignored")
            continue
        try:
            g[key] = _coerce(key, value, _DEFAULTS[key])
        except ValueError as e:
            WARNINGS.append(f"{USER_CONFIG}: '{raw_key}' {e}; keeping default")


# Allowed ranges (also used by the Hub's Settings page for its number boxes)
RANGES = [
        ("WAKE_MIN_CONFIDENCE", 0.0, 1.0), ("WAKE_STRIP_FUZZ", 0, 100),
        ("ROUTER_THRESHOLD", 0.0, 1.0), ("MATCH_THRESHOLD", 0, 100),
        ("WHISPER_MAX_NO_SPEECH", 0.0, 1.0), ("MIC_MIN_RMS", 0.0, 0.1),
        ("VOICE_SPEED", 0.5, 2.0), ("COMMAND_TIMEOUT_SEC", 1, 60),
        ("SILENCE_AFTER_SPEECH_SEC", 0.15, 5.0), ("MAX_COMMAND_SEC", 3, 120),
        ("VAD_START_THRESHOLD", 0.1, 0.95), ("VAD_END_THRESHOLD", 0.05, 0.9),
        ("BARGE_IN_VAD_THRESHOLD", 0.3, 0.98), ("BARGE_IN_MIN_RMS", 0.002, 0.2),
        ("FOLLOWUP_WINDOW_SEC", 0, 60), ("CHAT_FOLLOWUP_WINDOW_SEC", 0, 120),
        ("CHAT_SESSION_IDLE_SEC", 30, 3600), ("CHAT_MAX_TOKENS", 40, 600), ("CHAT_MAX_SENTENCES", 1, 10),
        ("CHAT_HISTORY_CHARS", 1000, 16000), ("LLM_THREADS", 1, os.cpu_count() or 8),
        ("WHISPER_THREADS", 1, os.cpu_count() or 8), ("UI_SOUND_VOLUME", 0.0, 1.0),
        ("AGENT_MAX_STEPS", 1, 10), ("AGENT_MAX_QUESTIONS", 0, 5), ("ASK_TIMEOUT_SEC", 3, 30),
        ("ALARM_SNOOZE_MIN", 1, 60), ("ALARM_RING_MAX_SEC", 30, 3600),
        ("PLAN_DAY_START_HOUR", 0, 23), ("PLAN_DAY_END_HOUR", 1, 24),
        ("MEDIA_RESUME_DELAY_SEC", 0.0, 30.0),
        ("SELF_ECHO_WINDOW_SEC", 3.0, 60.0),
    ]
# Settings with a fixed set of values: shown as a drop-down (CHOICES) or tick-boxes (MULTI_CHOICES)

CHOICES = {
    "WHISPER_MODEL": ["tiny.en", "base.en", "small.en"],
    "TTS_ENGINE": ["pocket", "kokoro", "piper", "system"],
    "VOICE": ["delilah", "samson"],
    "KEV_DTYPE": ["bf16", "fp32"],
    "AGENT_PROVIDER": ["hybrid", "local", "gemini", "groq", "openrouter"],
    "THEME": ["blue", "green", "black", "white", "cyan", "violet", "amber"],
    "AVATAR_MODE": ["both", "floating", "pill", "orb"],
    "ECHO_CANCEL": ["aec3", "pipewire", "off"],
    "UPDATE_CHANNEL": ["latest", "stable"],
}

MULTI_CHOICES = {
    "CONTEXT_SOURCES": ["window", "selection", "clipboard", "system", "weather", "history"],
    "KEV_DECISIONS": ["route", "yes_no", "for_me", "risky"],
}

def _validate():
    g = globals()

    def clamp(key, lo, hi):
        v = g[key]
        if not lo <= v <= hi:
            g[key] = min(max(v, lo), hi)
            WARNINGS.append(f"{key}={v} out of range [{lo}, {hi}]; using {g[key]}")

    for key, lo, hi in RANGES:
        clamp(key, lo, hi)

    g["WAKE_PHRASES"] = [p.strip().lower() for p in g["WAKE_PHRASES"] if p.strip()]
    g["CANCEL_PHRASES"] = [p.strip().lower() for p in g["CANCEL_PHRASES"] if p.strip()]
    if not g["WAKE_PHRASES"]:
        g["WAKE_PHRASES"] = list(_DEFAULTS["WAKE_PHRASES"])
        WARNINGS.append("WAKE_PHRASES is empty; using defaults")
    overlap = set(g["WAKE_PHRASES"]) & set(g["CANCEL_PHRASES"])
    if overlap:
        WARNINGS.append(f"phrases in both WAKE_PHRASES and CANCEL_PHRASES: {sorted(overlap)}")
    g["ALIASES"] = {k.lower(): v.lower() for k, v in g["ALIASES"].items()}

    if g["AGENT_PROVIDER"] not in ("local", "hybrid", "gemini", "groq", "openrouter"):
        WARNINGS.append(f"AGENT_PROVIDER '{g['AGENT_PROVIDER']}' unknown; using hybrid")
        g["AGENT_PROVIDER"] = "hybrid"
    g["THEME"] = str(g["THEME"]).strip().lower()

    if g["THEME"] not in ("blue", "green", "black", "white", "cyan", "violet", "amber"):
        WARNINGS.append(f"THEME '{g['THEME']}' unknown; using blue")
        g["THEME"] = "blue"
    g["AVATAR_MODE"] = str(g.get("AVATAR_MODE", "both")).strip().lower()

    if g["AVATAR_MODE"] not in ("both", "floating", "pill", "orb"):
        WARNINGS.append(f"AVATAR_MODE '{g['AVATAR_MODE']}' unknown; using both")
        g["AVATAR_MODE"] = "both"

    if "{}" not in g["SEARCH_URL"]:
        WARNINGS.append("SEARCH_URL has no '{}' placeholder; using Google")
        g["SEARCH_URL"] = _DEFAULTS["SEARCH_URL"]

    if not Path(g["VOSK_MODEL"]).is_dir():
        WARNINGS.append(f"VOSK_MODEL not found: {g['VOSK_MODEL']} (wake word will not work)")

    if g["USE_LLM"] and not Path(g["LLM_MODEL"]).is_file():
        WARNINGS.append(f"LLM_MODEL not found: {g['LLM_MODEL']}; turning USE_LLM off")
        g["USE_LLM"] = False
    kokoro_ok = Path(g["KOKORO_MODEL"]).is_file() and Path(g["KOKORO_VOICES"]).is_file()
    
    if not kokoro_ok and not Path(g["PIPER_VOICE"]).is_file():
        WARNINGS.append("no TTS voice found (Kokoro or Piper); Delilah will be silent")
    if g["BEEP_ON_WAKE"] and not Path(g["WAKE_SOUND"]).is_file():
        WARNINGS.append(f"WAKE_SOUND not found: {g['WAKE_SOUND']}; no beep")


_load_user_config()
_validate()
for _w in WARNINGS:
    print(f"[config] {_w}", file=sys.stderr)


if __name__ == "__main__":
    print(f"User config: {USER_CONFIG} ({'found' if USER_CONFIG.is_file() else 'not present'})\n")
    for _k in _DEFAULTS:
        _v = globals()[_k]
        _mark = "" if _v == _DEFAULTS[_k] else "   <- overridden"
        print(f"{_k} = {_v!r}{_mark}")
    print("\nNo problems found." if not WARNINGS else f"\n{len(WARNINGS)} warning(s) above.")
