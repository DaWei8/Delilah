# Delilah

Built by **madebydara** — X / Twitter: [@kingdavid7xe7](https://x.com/kingdavid7xe7)

**Delilah** is a privacy-first, local desktop voice assistant, floating command pill, and productivity hub for **Linux, Windows, and macOS**.

Your personal data — conversations, meeting transcripts, voiceprints, memory, tasks, notes, and finance logs — stays strictly on your computer.

---

## Table of Contents

- [Installation](#installation)
  - [Linux](#linux)
  - [Windows 10 / 11](#windows-10--11)
  - [macOS (Apple Silicon & Intel)](#macos-apple-silicon--intel)
  - [First Launch & Model Downloads](#first-launch--model-downloads)
  - [Updating Delilah](#updating-delilah)
- [Getting Started](#getting-started)
  - [Wake, Switch Voice, Stop & Barge-In](#wake-switch-voice-stop--barge-in)
  - [Typing Silently](#typing-silently)
  - [Floating Pill & Customizable Widgets](#floating-pill--customizable-widgets)
  - [Delilah Hub](#delilah-hub)
  - [Settings & Personal Data Locations](#settings--personal-data-locations)
- [What You Can Do With Delilah (Full Feature List)](#what-you-can-do-with-delilah-full-feature-list)
- [What Delilah Can't Do (Limits & Boundaries)](#what-delilah-cant-do-limits--boundaries)
- [Author](#author)

---

## Installation

### Linux
Supports Ubuntu / Debian / Zorin OS, Fedora, and Arch Linux.

**Option 1 — One-line terminal install (recommended):**
```bash
DELILAH_REPO="DaWei8/Delilah" bash -c "$(curl -fsSL https://raw.githubusercontent.com/DaWei8/Delilah/main/install.sh)"
```

**Option 2 — Git clone:**
```bash
git clone https://github.com/DaWei8/Delilah.git
cd Delilah
./install.sh --repo DaWei8/Delilah
```

**Option 3 — Download ZIP (no Git needed):**
1. Open `https://github.com/DaWei8/Delilah`
2. Click **Code** → **Download ZIP** and extract the folder
3. Open a terminal in the extracted folder and run:
   ```bash
   ./install.sh --repo DaWei8/Delilah
   ```

**Running & stopping manually on Linux:**
```bash
./run.sh                                              # start Delilah (also auto-starts on login)
./stop.sh                                             # stop Delilah
.venv/bin/python hub.py                               # open Delilah Hub
.venv/bin/python assistant.py --text "wake me at 7"   # send a text command from terminal
```

---

### Windows 10 / 11

**Option 1 — One-line PowerShell install (recommended):**
Open **PowerShell** and run:
```powershell
irm https://raw.githubusercontent.com/DaWei8/Delilah/main/install.ps1 | iex
```

**Option 2 — Download ZIP:**
1. Open `https://github.com/DaWei8/Delilah`
2. Click **Code** → **Download ZIP** and extract it
3. Open PowerShell in the extracted folder and run:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```

The installer automatically checks/installs Python 3.11 and FFmpeg, sets up your environment, creates **Delilah** and **Delilah Hub** shortcuts on your Desktop and Start Menu, and enables silent startup on login.

---

### macOS (Apple Silicon & Intel)

**Option 1 — One-line Terminal install (recommended):**
Open **Terminal** and run:
```bash
curl -fsSL https://raw.githubusercontent.com/DaWei8/Delilah/main/install_macos.sh | bash
```

**Option 2 — Git clone:**
```bash
git clone https://github.com/DaWei8/Delilah.git
cd Delilah
./install_macos.sh --repo DaWei8/Delilah
```

- Launches from **Finder / Spotlight** via `~/Applications/Delilah.app` and `~/Applications/Delilah Hub.app`, and auto-starts on login.
- On first launch, allow **Microphone** permission when macOS prompts.
- *Optional (for recording remote call participants in online meetings on macOS):* install BlackHole 2ch (`brew install blackhole-2ch`).

---

### First Launch & Model Downloads

On first launch, **Delilah Hub** opens to let you download the local feature packs you want (speech hearing, voice, everyday assistant, meeting notes, etc.). Nothing is downloaded without your choice, and you can add or remove packs anytime in **Hub → Settings → Features and models**.

### Updating Delilah

Open **Delilah Hub → Settings → General → Updates & bug fixes**:
- Choose **Latest bug fixes** or **Stable releases**
- Click **Check for updates** or **Update to latest**
- Click **Roll back** anytime if you want to return to the previous version

---

## Getting Started

### Wake, Switch Voice, Stop & Barge-In

- **Wake Delilah:** Say `"Delilah"` or `"Hey Delilah"` followed by your request.
- **Switch to Samson's voice:** Say `"Samson"`, `"Hey Samson"`, or `"Sam"`. Say `"Delilah"` to switch back.
- **Interrupt while she is talking:** Just start speaking — Delilah stops talking immediately and listens.
- **Cancel anything (no wake word needed):** Say `"never mind"`, `"cancel"`, `"cancel that"`, `"stop that"`, `"stop talking"`, or `"forget it"`.
- **While an alarm is ringing (no wake word needed):** Say `"stop"`, `"dismiss"`, `"I'm up"`, `"snooze"`, or `"five more minutes"`.
- **Clarifying questions:** If a detail is missing (e.g., `"wake me at 7"`), Delilah asks (`"7 in the morning, or in the evening?"`). Just answer directly or say `"never mind"`.
- **Correct mishearings:** Say `"no, I said ..."` and Delilah runs what you meant and remembers the correction.

### Typing Silently

- Right-click the Floating Pill → **Type a command**
- Use the command bar at the top of **Delilah Hub**
- Run `.venv/bin/python assistant.py --text "your command"` in a terminal

### Floating Pill & Customizable Widgets

The Floating Pill sits unobtrusively at the top of your screen, expands when active, and tucks away when idle without blocking clicks around it.

- **Switch widgets:** Click tabs on the pill dock, scroll your mouse wheel over the pill, or click the **Widgets** grid icon.
- **Add or hide widgets:** Click the **Widgets** grid icon on the pill → **Customize** (or open **Hub → Settings → General → Widgets on the pill**). You can also right-click any widget tile to hide it immediately.
- **Pin a view:** Right-click the pill → **Pin this view** to keep a widget open without auto-tucking.
- **Quick dock buttons:** One-tap Focus Mode (Do Not Disturb), quick Voice Memo recording, Widgets picker, and Hub launcher.

**Available Pill Widgets (17 customizable + Delilah Voice):**
- **Delilah Voice** *(always on)* — live status, spoken answers, transcripts, and quick actions
- **Now Playing** — album/video art, track progress, play/pause, next/previous
- **Meetings** — upcoming calendar calls & quick Focus timer
- **System** — live CPU & memory usage
- **Smart Routine** — context-matched one-tap actions for your current app & time of day
- **Clipboard** — recent copied items & one-tap Summarize / Explain / Save actions
- **Drop Shelf** — drag-and-drop stash for files, links, and text snippets
- **Reader** — currently open book/document progress & play/pause audio reading
- **Screen Lens** — snap any region of your screen to read or copy text
- **Money Pulse** — today's spending summary
- **Battery** — battery percentage, charging state, and power guard
- **Soundscape** — ambient background focus audio controls
- **Inbox** — urgent & important unread email highlights
- **News** — daily news briefing cards
- **Tasks** — running and recent background tasks with one-click stop
- **Timer** — live countdown flip-clock with pause and cancel
- **Voice Memo** — live recording timer and playback controls
- **Meeting Notes** — live meeting recording status, elapsed time, and captions

### Delilah Hub

Open **Delilah Hub** from the **Hub** button on the pill, your app menu, or by saying `"Delilah, open the hub"`.

- **Overview** — today's summary, weather, upcoming schedule, urgent tasks, and quick actions
- **Planner (Schedule & To-Do)** — unified tasks, alarms, reminders, calendar events, priorities, deadlines, and clickable links (e.g., application or meeting links right on the task)
- **Meetings** — live AI notepad, meeting history, templates, `/recipes`, cross-meeting chat, speaker voiceprints, and transcripts
- **Inbox** — categorized Gmail view (Urgent, Important, Updates, Casual, Nonsense)
- **News** — morning, afternoon, and evening news editions with customizable topics
- **Reader (Books & Docs)** — interactive flip-page book & document reader with audio narration, word highlighting, and reading history
- **Money & Budget** — spending tracker, account balances, subscriptions, and budget planner
- **Automations** — build, toggle, and run "when this happens, do that" workflows
- **Knowledge Base** — add local folders/documents to search and ask questions against your own files
- **Clipboard** — searchable clipboard history
- **Contacts** — saved contacts and communication preferences
- **Connected Apps & Browser** — built-in web browser and connected services
- **Work** — daily/weekly time tracking by app and activity
- **System, Storage & Battery** — live system vitals, disk usage breakdown, and battery health
- **Notifications** — recent notifications, urgency rules, and muted senders
- **Memory & Personality** — view, edit, or delete remembered facts and adjust Delilah's style
- **History, Logs & Data** — searchable request history, live logs, routines editor, and data overview
- **Settings** — themes, Pill widgets, sidebar tools, voice & hearing corrections, notification modes, iPhone link, model packs, and GitHub updates

### Settings & Personal Data Locations

Your personal data is stored outside the program folder so code updates never overwrite or expose it:
- **Linux:** `~/.local/share/delilah` (data) and `~/.config/delilah/config.toml` (settings)
- **Windows:** `%APPDATA%\Delilah` (data & `config.toml`)
- **macOS:** `~/Library/Application Support/Delilah` (data & `config.toml`)

---

## What You Can Do With Delilah (Full Feature List)

### 1. Everyday Voice Conversation & General Questions
- Hold natural multi-turn back-and-forth conversations without repeating the wake word during a chat
- Ask general knowledge questions, explanations, brainstorming, math, and unit conversions
- Ask about whatever is currently on your screen, highlighted text, or your clipboard (`"what does this error mean?"`, `"summarize what I copied"`)
- Have Delilah ask clarifying follow-up questions whenever your request is ambiguous

### 2. Alarms, Timers & Reminders
- Set one-time or recurring alarms (`"wake me up at 6:30"`, `"set an alarm every weekday at 7"`, `"alarm at 8 labeled standup"`)
- List or cancel alarms by time, label, or all at once
- Stop or snooze ringing alarms hands-free without saying the wake word
- Set multiple named countdown timers (`"set a pasta timer for 8 minutes"`, `"how long is left on my timer?"`)
- Pause, resume, or cancel timers by voice or from the Pill flip-clock
- Set time-based reminders (`"remind me to call Mum tomorrow at 5"`, `"remind me in 20 minutes to check the oven"`)

### 3. Calendar & Schedule
- View your schedule (`"what's on my calendar today?"`, `"what do I have this week?"`, `"am I free Friday afternoon?"`)
- Add events with title, date, time, duration, and location (`"put lunch with Ada on my calendar Friday at 1"`)
- Delete or edit events in Delilah Hub
- Sync with Google Calendar and/or local GNOME Calendar (Linux)
- Receive automatic prompts to start taking notes when a scheduled meeting begins

### 4. Tasks & To-Do Planner
- Create, complete, reschedule, and delete tasks by voice or in the Hub
- Automatically capture urgent tasks from important notifications, emails, and meeting action items
- Click direct action links (such as scholarship, job, or form URLs) straight from a task row
- Organize tasks by urgency, due time, and origin (manual, meeting, email, notification)

### 5. AI Meeting Note Taker & Local Speaker Identity
- Record **online calls** (your microphone + remote call audio) or **in-person meetings** (room microphone) with zero meeting bots joining your calls
- Receive automatic offers to start taking notes when a call starts, and automatic stop when the call ends
- View live captions updating every few seconds during the meeting
- Mark important moments during a call (`"Delilah, mark that"`)
- Write rough shorthand bullets in the **Live Notepad** while on a call — Delilah preserves your exact jots and expands them with timestamped evidence from the transcript
- Choose from **7 built-in meeting templates** (*General*, *1:1 Check-in*, *Client / Sales Discovery*, *Candidate Interview*, *Standup / Sprint*, *Product / User Research*, *Lecture / Workshop*) or create your own **custom templates**
- Switch templates or re-enhance notes instantly after a call without re-transcribing the audio
- Run one-click **`/` recipes** on any meeting (`/followup` email, `/coach` communication feedback, `/prd` project brief, `/prep` next-call cheat sheet, `/whatsapp` short recap) or create custom `/` recipes
- **Ask This Meeting** any question and get answers with clickable `[mm:ss]` audio playback links
- **Ask Across All Meetings** to search qualitatively across your entire meeting history (decisions, budgets, commitments, open questions) with clickable cross-meeting citations
- Open the **Pre-Call Prep Me** cheat sheet before a call to review past decisions, open questions, and pending tasks
- View visual speaker talk-time balance bars and vocal pitch indicators
- **Separate speakers locally by voice and vocal range** (both during live captions and in final transcripts)
- **Teach Delilah who someone is once:** click any speaker label (e.g., `Speaker 1`) to rename them (e.g., `Tunde`) — Delilah saves their local voiceprint and automatically recognizes them by name in future meetings (even if audio files were deleted)
- View or forget saved local voiceprints anytime in **Meetings → Options**
- Automatically sync your own meeting action items straight into your Planner
- Enable **Privacy Mode** to automatically delete audio recordings as soon as transcript and notes finish
- Export or copy clean Markdown meeting notes, or draft a follow-up email in your mail app

### 6. Voice Memos
- Start, pause, resume, stop, or discard quick voice memos from the Pill or by voice (`"record a voice memo"`)
- Automatically transcribe and save memos for playback and search

### 7. Book & Document Reader
- Open and read **PDF, EPUB, DOCX, TXT, and Markdown** books and documents
- Read in an interactive **flip-page** Hub reader UI
- Listen to books and documents read aloud with **live word-by-word highlighting**
- Play, pause, resume, jump pages, and adjust reading speed
- Track reading percentage and resume anytime from your **Reading History** or the Pill's **Reader** widget

### 8. Email & Inbox (Gmail)
- Check unread email summaries aloud (`"read my emails"`, `"any urgent emails?"`)
- Automatically group messages into **Urgent**, **Important**, **Updates**, **Casual**, and **Nonsense**
- Announce new urgent or important emails automatically (configurable: Urgent, Important, All, or Off)
- Teach Delilah how to categorize specific senders (`"always mark emails from X as important"`)
- Open any email directly from the Pill or Hub

### 9. Daily News Briefings
- Receive up to three daily news editions (morning, afternoon, evening)
- Prioritize stories from your chosen home country followed by world headlines
- Add or remove custom news topics by voice or in the Hub (`"add AI to my news topics"`)
- Listen to stories read aloud while browsing interactive headline cards on the Pill

### 10. Money Pulse & Budget Planning
- Track income, expenses, and account balances (`"how much did I spend today?"`, `"how much did I spend this month?"`, `"what's my balance?"`)
- Update account balances and log transactions by voice or in the Hub
- Track recurring subscriptions and review monthly budgets
- Ask natural questions about your spending history
- View today's spending at a glance on the Pill's **Money Pulse** widget

### 11. Desktop Notifications & Focus Mode
- Hear incoming desktop notifications read aloud with customizable modes (*Read only*, *Only read urgent*, *Ignore all*, etc.)
- Open links embedded inside incoming messages directly from the notification card (`Open link` button)
- Mute notifications for 1 hour in one click, or mute specific noisy apps/senders permanently
- Toggle **Focus Mode (Do Not Disturb)** from the Pill to hold back non-urgent interruptions until you're done
- Automatically stay quiet during meetings, calls, voice memos, and dictation

### 12. Apps, Files, Search & Built-in Browser
- Open any installed app by spoken name (`"open VS Code"`, `"open Spotify"`, `"open WhatsApp"`)
- Automatically bring already-open apps to the front instead of launching duplicate windows
- Search for files on your computer by name or type (`"find my CV pdf"`)
- Analyze disk space and find large folders/files (`"what's taking up space on my drive?"`)
- Run web searches and summarize web pages or articles
- Browse links inside Delilah's built-in Hub browser or your default browser

### 13. Screen Lens, Clipboard & Drop Shelf
- **Screen Lens:** Capture any region of your screen to extract, read aloud, or copy on-screen text
- **Clipboard Ring:** Access recent copied items from the Pill or Hub, and trigger one-tap **Summarize**, **Explain**, or **Save to Knowledge Base** actions on copied text
- **Drop Shelf:** Drag files, folders, or text snippets onto the top-edge Pill to stash them temporarily while switching windows

### 14. Personal Memory & Local Knowledge Base
- Tell Delilah facts to remember (`"remember my gate code is 4512"`, `"remember Ada's birthday is March 14"`) and ask for them later
- View, edit, or delete any saved memory in **Hub → Memory**
- Add local document folders to **Hub → Knowledge Base** so Delilah can search and answer questions using your own PDFs, notes, and files

### 15. Automations & Voice Routines
- Create multi-step automations by voice or in the Hub (`"Delilah, create an automation: every weekday at 8 AM give me my morning briefing"`)
- Trigger automations on schedules, events, or local webhooks
- Enable, disable, list, or run automations and custom routines by name

### 16. Media Playback & Focus Soundscape
- Control music and video playback (`"pause"`, `"resume"`, `"next song"`, `"previous track"`, `"volume up"`, `"volume down"`, `"mute"`)
- Automatically pause playing media when you wake Delilah or while she speaks, and resume afterward
- View track artwork, title, artist, and progress on the Pill's **Now Playing** widget
- Play ambient focus soundscapes (rain, brown noise, etc.) from the Pill's **Soundscape** widget

### 17. Work & Time Tracking
- Automatically track time spent across apps and activities during your workday
- Ask how much time you spent on specific apps or tasks (`"how long did I spend in VS Code today?"`)
- Receive optional break reminders after long uninterrupted work sessions and gentle idle check-ins

### 18. System Monitoring, Battery & Power
- Check live CPU, RAM, and top resource-heavy apps (`"check my CPU and memory"`)
- Receive alerts if an app spikes CPU or RAM unusually
- Monitor battery percentage, charging status, and health
- Lock your screen, sleep, restart, or shut down your computer by voice

### 19. Phone Link & iPhone Shortcuts
- Connect your iPhone over your local home Wi-Fi to trigger Delilah commands via Siri Shortcuts
- Pair your iPhone for notification mirroring in **Hub → Settings → Your iPhone**

### 20. Personalization & Customization
- Switch between **Delilah** and **Samson** voices (plus optional alternate voices) and adjust voice speed
- Choose from **7 visual themes** (Blue, Green, Black, Light, Cyan, Violet, Amber) and customize the Pill color
- Choose your **Avatar mode** (*Floating + Pill*, *Floating head only*, *Inside pill only*, or *Classic orb*)
- Show or hide individual Pill widgets and Hub sidebar tools
- Add custom names, slang, and jargon so Delilah hears them accurately in commands and meetings
- Optionally enable **Cloud Boost** (Gemini, Groq, or OpenRouter API key) for complex non-private queries while keeping private data local-only

---

## What Delilah Can't Do (Limits & Boundaries)

### Messaging & Social Media
- **Cannot automatically send or auto-draft replies on WhatsApp, Telegram, Slack, SMS, or social media** (notification auto-drafting/sending is disabled by design to prevent accidental or wrong-recipient messages).
- **Cannot post to social media or send emails silently behind your back** — she can help draft or open your email app, but you stay in control of sending.
- **Cannot make or answer phone calls or video calls.**

### Banking, Payments & Sensitive Accounts
- **Cannot transfer money, pay bills, buy items, or log into bank accounts.** The Money tool only tracks transactions, balances, and budgets you enter or receive alerts for.
- **Cannot bypass passwords, 2FA prompts, OS lock screens, or CAPTCHAs.**

### Destructive or Admin System Actions
- **Cannot format drives, delete system files, uninstall OS packages, or run privileged admin (`sudo` / Administrator) commands** on her own.
- **Cannot edit or delete your files arbitrarily without being asked.**

### Cloud Sync & Offline Limits
- **Does not have a cloud account or automatic multi-device sync** — your history, memory, tasks, notes, and speaker voiceprints stay strictly on the computer where you use Delilah.
- **Does not have standalone iOS or Android apps** — iPhone integration works over your home Wi-Fi while your computer is running Delilah.
- **Internet-dependent features** (web search, weather forecasts, news feeds, Gmail inbox, Google Calendar sync, GitHub updates, and optional Cloud Boost) require an internet connection when used; all local features continue working offline.

### Platform & Hardware Limits
- **Microphone required for voice:** Voice wake, dictation, memos, and meeting recording require a working microphone (text commands and Hub features still work without one).
- **Windows & macOS platform differences compared to Linux:**
  - Live desktop notification reading (like Linux D-Bus notifications) and system-wide echo cancellation are currently fullest on Linux.
  - On **macOS**, recording remote participants' audio in online calls requires installing **BlackHole 2ch** (in-person room meetings and mic capture work out of the box).
- **Speaker recognition accuracy:** Very short one-word responses (`"yeah"`, `"okay"`) or two people talking loudly over each other at the exact same instant may occasionally be attributed to the nearest speaker; renaming a speaker once improves future accuracy.
- **Heavy optional models:** Larger optional meeting-note models require sufficient free RAM and automatically step down to lighter models on 8 GB laptops so your computer stays responsive.

---

## Author

- **madebydara** — X / Twitter: [@kingdavid7xe7](https://x.com/kingdavid7xe7) · GitHub: [@DaWei8](https://github.com/DaWei8)
