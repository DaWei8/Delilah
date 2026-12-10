"""Your iPhone's notifications, over Bluetooth, the way a smartwatch gets them.

iPhones share their notifications with paired Bluetooth accessories through Apple's Notification Center
Service (ANCS). Delilah acts as that accessory: she advertises herself, you pair once from the iPhone's
Bluetooth settings, and from then on every notification on the phone (WhatsApp, iMessage, calls, apps) also
reaches her, so the usual rules apply: urgency, reading aloud, focus mode, meetings. She can also act on them:
dismiss one, or answer or decline a call.

Runs in its own thread with its own event loop, talking to BlueZ on the system bus (no admin rights needed).
Nothing leaves the laptop. Off until you switch it on in Hub → Settings → Your iPhone.

    start(on_notification, on_call)   on_notification(item dict); on_call(item or None when it ends)
    pair_window(seconds)              accept the iPhone's pairing request for a short while
    perform(uid, positive)            press the notification's action (answer/decline a call, dismiss)
    status()                          {"enabled", "adapter", "advertising", "connected", "phone", "error"}
"""
import asyncio
import struct
import threading
import time

from dbus_fast import BusType, Message, MessageType, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.errors import DBusError
from dbus_fast.service import PropertyAccess, ServiceInterface, dbus_property, method

ANCS = "7905f431-b5ce-4e99-a40f-4b1e122d00d0"
NOTIF_SRC = "9fbf120d-6301-42d9-8c58-25e699a21dbd"
CONTROL = "69d1d8f3-45e1-49a8-9821-9bbdfdaad9d9"
DATA_SRC = "22eac6e9-24d6-4bb5-be44-b36ace7c7bfb"

CATEGORIES = {0: "other", 1: "incoming_call", 2: "missed_call", 3: "voicemail", 4: "social", 5: "schedule",
              6: "email", 7: "news", 8: "health", 9: "money", 10: "location", 11: "entertainment"}
F_SILENT, F_IMPORTANT, F_PREEXISTING, F_POSITIVE, F_NEGATIVE = 1, 2, 4, 8, 16
A_APP, A_TITLE, A_SUBTITLE, A_MESSAGE, A_SIZE, A_DATE, A_POS, A_NEG = range(8)
# audio services an iPhone may try to use once paired: refused, so the phone never sends its sound to the laptop
_AUDIO = ("0000110a", "0000110b", "0000110d", "0000111e", "0000111f", "00001108", "00001112", "0000110c", "0000110e")

ADV_PATH = "/org/delilah/ancs/adv0"
AGENT_PATH = "/org/delilah/ancs/agent"


# ---------------------------------------------------------------------------------------------- the protocol
def parse_source(pkt: bytes) -> dict | None:
    """A Notification Source event: 8 bytes."""
    if len(pkt) < 8:
        return None
    ev, flags, cat, count, uid = struct.unpack("<BBBBI", bytes(pkt[:8]))
    return {"event": ("added", "modified", "removed")[ev] if ev < 3 else str(ev), "flags": flags,
            "category": CATEGORIES.get(cat, "other"), "count": count, "uid": uid,
            "silent": bool(flags & F_SILENT), "important": bool(flags & F_IMPORTANT),
            "preexisting": bool(flags & F_PREEXISTING),
            "positive": bool(flags & F_POSITIVE), "negative": bool(flags & F_NEGATIVE)}


def ask_notification(uid: int) -> tuple[bytes, list[int]]:
    """Get Notification Attributes: the app, title, subtitle, message and the two action labels."""
    want = [(A_APP, None), (A_TITLE, 96), (A_SUBTITLE, 96), (A_MESSAGE, 400), (A_POS, None), (A_NEG, None)]
    out = bytearray(struct.pack("<BI", 0, uid))
    for a, mx in want:
        out.append(a)
        if mx:
            out += struct.pack("<H", mx)
    return bytes(out), [a for a, _ in want]


def ask_app(app_id: str) -> bytes:
    return bytes([1]) + app_id.encode("utf-8") + b"\0" + bytes([0])          # DisplayName


def action(uid: int, positive: bool) -> bytes:
    return struct.pack("<BIB", 2, uid, 0 if positive else 1)


class Reply:
    """Gathers a Data Source reply, which can arrive split over several packets."""

    def __init__(self, kind: int, want: list[int]):
        self.kind, self.want, self.buf = kind, want, bytearray()

    def feed(self, chunk: bytes) -> dict | None:
        """The finished reply {"uid" or "app", attrs: {id: str}} once every asked-for attribute is in."""
        self.buf += chunk
        b = self.buf
        if not b or b[0] != self.kind:
            return None
        if self.kind == 0:
            if len(b) < 5:
                return None
            head, i = {"uid": struct.unpack("<I", bytes(b[1:5]))[0]}, 5
        else:
            end = b.find(b"\0", 1)
            if end < 0:
                return None
            head, i = {"app": bytes(b[1:end]).decode("utf-8", "replace")}, end + 1
        attrs = {}
        for _ in self.want:
            if i + 3 > len(b):
                return None
            aid, ln = b[i], struct.unpack("<H", bytes(b[i + 1:i + 3]))[0]
            if i + 3 + ln > len(b):
                return None
            attrs[aid] = bytes(b[i + 3:i + 3 + ln]).decode("utf-8", "replace")
            i += 3 + ln
        head["attrs"] = attrs
        return head


# ---------------------------------------------------------------------------------------------- BlueZ objects
class Advert(ServiceInterface):
    """"I'm an accessory that wants your notifications" (it asks for ANCS by name)."""

    def __init__(self, name: str):
        super().__init__("org.bluez.LEAdvertisement1")
        self._name = name

    @method()
    def Release(self):
        pass

    @dbus_property(access=PropertyAccess.READ)
    def Type(self) -> "s":
        return "peripheral"

    @dbus_property(access=PropertyAccess.READ)
    def LocalName(self) -> "s":
        return self._name

    @dbus_property(access=PropertyAccess.READ)
    def SolicitUUIDs(self) -> "as":
        return [ANCS]

    @dbus_property(access=PropertyAccess.READ)
    def Discoverable(self) -> "b":
        return True

    @dbus_property(access=PropertyAccess.READ)
    def Includes(self) -> "as":
        return ["tx-power"]


class Agent(ServiceInterface):
    """Answers pairing requests: yes to the iPhone while you have asked to pair, never to audio."""

    def __init__(self, link):
        super().__init__("org.bluez.Agent1")
        self.link = link

    def _ok(self):
        if time.time() > self.link.pair_until:
            raise DBusError("org.bluez.Error.Rejected", "Not pairing right now")

    @method()
    def Release(self):
        pass

    @method()
    def RequestConfirmation(self, device: "o", passkey: "u"):
        self._ok()
        self.link.last_code = f"{passkey:06d}"
        print(f"[iphone] pairing, code {self.link.last_code}", flush=True)

    @method()
    def RequestAuthorization(self, device: "o"):
        self._ok()

    @method()
    def AuthorizeService(self, device: "o", uuid: "s"):
        if uuid.lower().startswith(_AUDIO):
            raise DBusError("org.bluez.Error.Rejected", "Delilah doesn't take the phone's audio")

    @method()
    def RequestPasskey(self, device: "o") -> "u":
        raise DBusError("org.bluez.Error.Rejected", "No passkey entry")

    @method()
    def RequestPinCode(self, device: "o") -> "s":
        raise DBusError("org.bluez.Error.Rejected", "No PIN entry")

    @method()
    def DisplayPasskey(self, device: "o", passkey: "u", entered: "q"):
        self.link.last_code = f"{passkey:06d}"

    @method()
    def DisplayPinCode(self, device: "o", pincode: "s"):
        self.link.last_code = pincode

    @method()
    def Cancel(self):
        pass


def _uuid(props: dict) -> str:
    v = props.get("UUID")
    return (v.value if isinstance(v, Variant) else v or "").lower()


class Link:
    def __init__(self, on_notification, on_call=None, name: str = "Delilah"):
        self.on_notification, self.on_call, self.name = on_notification, on_call, name
        self.loop: asyncio.AbstractEventLoop | None = None
        self.bus: MessageBus | None = None
        self.adapter = ""
        self.pair_until = 0.0
        self.last_code = ""
        self.state = {"enabled": True, "adapter": False, "advertising": False, "connected": False,
                      "phone": "", "error": "", "since": 0.0}
        self.chars: dict[str, str] = {}          # uuid -> object path, for the connected phone
        self.device = ""
        self._advertising = False
        self._agent_default = False
        self._pending: list[tuple[bytes, Reply | None, asyncio.Future | None]] = []
        self._waiting: tuple[Reply, asyncio.Future] | None = None
        self._apps: dict[str, str] = {}
        self._lock: asyncio.Lock | None = None
        self.calls: dict[int, dict] = {}         # live incoming calls by uid
        self._stop = False

    # -- small D-Bus helpers
    async def _call(self, path: str, iface: str, member: str, sig: str = "", body=None):
        m = await self.bus.call(Message(destination="org.bluez", path=path, interface=iface, member=member,
                                        signature=sig, body=body or []))
        if m.message_type == MessageType.ERROR:
            raise DBusError(m.error_name, str(m.body[0] if m.body else m.error_name))
        return m.body

    async def _objects(self) -> dict:
        body = await self._call("/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects")
        return body[0]

    # -- lifecycle
    async def run(self):
        self._lock = asyncio.Lock()
        self.bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        self.bus.export(ADV_PATH, Advert(self.name))
        self.bus.export(AGENT_PATH, Agent(self))
        self.bus.add_message_handler(self._on_message)
        for rule in ("type='signal',sender='org.bluez',interface='org.freedesktop.DBus.Properties',"
                     "member='PropertiesChanged'",
                     "type='signal',sender='org.bluez',interface='org.freedesktop.DBus.ObjectManager'"):
            await self.bus.call(Message(destination="org.freedesktop.DBus", path="/org/freedesktop/DBus",
                                        interface="org.freedesktop.DBus", member="AddMatch", signature="s",
                                        body=[rule]))
        try:
            await self._call("/org/bluez", "org.bluez.AgentManager1", "RegisterAgent", "os",
                             [AGENT_PATH, "DisplayYesNo"])
        except DBusError as e:
            print(f"[iphone] agent: {e}", flush=True)
        while not self._stop:
            try:
                await self._tick()
                self.state["error"] = ""
            except DBusError as e:
                self.state["error"] = str(e)
            except Exception as e:
                self.state["error"] = repr(e)
                print(f"[iphone] {e!r}", flush=True)
            await asyncio.sleep(3)

    def _sync_store(self):
        """Share state with the Hub (a separate program) through the settings table: it asks to pair by
        setting iphone_pair_until, and reads iphone_bt_state."""
        try:
            import json
            import store
            self.pair_until = max(self.pair_until, float(store.get_setting("iphone_pair_until", "0") or 0))
            store.set_setting("iphone_bt_state", json.dumps(dict(self.state, at=time.time(),
                                                                 pairing=time.time() < self.pair_until,
                                                                 code=self.last_code)))
        except Exception:
            pass

    async def _tick(self):
        self._sync_store()
        objs = await self._objects()
        adapters = [p for p, i in objs.items() if "org.bluez.Adapter1" in i]
        self.state["adapter"] = bool(adapters)
        if not adapters:
            self._advertising = False
            self.state.update(advertising=False, connected=False)
            return
        self.adapter = adapters[0]
        powered = objs[self.adapter]["org.bluez.Adapter1"].get("Powered")
        if not (powered.value if isinstance(powered, Variant) else powered):
            self._advertising = False
            self.state.update(advertising=False, connected=False, error="Bluetooth is off")
            return
        # the agent answers pairing only while you've asked to pair
        if time.time() < self.pair_until and not self._agent_default:
            try:
                await self._call("/org/bluez", "org.bluez.AgentManager1", "RequestDefaultAgent", "o", [AGENT_PATH])
                self._agent_default = True
            except DBusError as e:
                print(f"[iphone] default agent: {e}", flush=True)
        elif time.time() >= self.pair_until:
            self._agent_default = False
        # a connected device that offers ANCS is the phone
        phone, chars = "", {}
        for path, ifaces in objs.items():
            ch = ifaces.get("org.bluez.GattCharacteristic1")
            if ch and _uuid(ch) in (NOTIF_SRC, CONTROL, DATA_SRC):
                dev = path.split("/service")[0]
                d = objs.get(dev, {}).get("org.bluez.Device1", {})
                con = d.get("Connected")
                if con is not None and (con.value if isinstance(con, Variant) else con):
                    phone = dev
                    chars[_uuid(ch)] = path
        if phone and len(chars) == 3:
            if phone != self.device or chars != self.chars:
                self.device, self.chars = phone, chars
                nm = objs[phone]["org.bluez.Device1"].get("Alias") or objs[phone]["org.bluez.Device1"].get("Name")
                self.state["phone"] = (nm.value if isinstance(nm, Variant) else nm) or "iPhone"
                await self._subscribe()
            self.state.update(connected=True)
        else:
            if self.device:
                print("[iphone] disconnected", flush=True)
                for uid in list(self.calls):
                    self._call_ended(uid)
            self.device, self.chars = "", {}
            self.state.update(connected=False)
        # advertise whenever the phone isn't connected, so it can find (and come back to) the laptop
        want = not self.state["connected"]
        if want and not self._advertising:
            try:
                await self._call(self.adapter, "org.bluez.LEAdvertisingManager1", "RegisterAdvertisement",
                                 "oa{sv}", [ADV_PATH, {}])
                self._advertising = True
            except DBusError as e:
                if "AlreadyExists" in str(e) or "Already" in e.type:
                    self._advertising = True
                else:
                    raise
        elif not want and self._advertising:
            try:
                await self._call(self.adapter, "org.bluez.LEAdvertisingManager1", "UnregisterAdvertisement",
                                 "o", [ADV_PATH])
            except DBusError:
                pass
            self._advertising = False
        self.state["advertising"] = self._advertising

    async def _subscribe(self):
        """Data Source first, then Notification Source (the order Apple asks for). The first of these on an
        unpaired phone is what makes the iPhone ask to pair and to share its notifications."""
        print(f"[iphone] connected to {self.state['phone']}", flush=True)
        self.state["since"] = time.time()
        for u in (DATA_SRC, NOTIF_SRC):
            try:
                await self._call(self.chars[u], "org.bluez.GattCharacteristic1", "StartNotify")
            except DBusError as e:
                if "InProgress" not in e.type and "Already" not in str(e):
                    raise

    async def stop(self):
        self._stop = True
        try:
            if self._advertising:
                await self._call(self.adapter, "org.bluez.LEAdvertisingManager1", "UnregisterAdvertisement",
                                 "o", [ADV_PATH])
            await self._call("/org/bluez", "org.bluez.AgentManager1", "UnregisterAgent", "o", [AGENT_PATH])
        except Exception:
            pass

    # -- incoming data
    def _on_message(self, msg: Message):
        if msg.message_type != MessageType.SIGNAL or msg.member != "PropertiesChanged":
            return
        if not self.chars or not msg.body or msg.body[0] != "org.bluez.GattCharacteristic1":
            return
        val = msg.body[1].get("Value")
        if val is None:
            return
        data = bytes(val.value)
        if msg.path == self.chars.get(NOTIF_SRC):
            ev = parse_source(data)
            if ev:
                asyncio.ensure_future(self._on_event(ev))
        elif msg.path == self.chars.get(DATA_SRC) and self._waiting:
            rep, fut = self._waiting
            done = rep.feed(data)
            if done is not None and not fut.done():
                fut.set_result(done)

    async def _ask(self, cmd: bytes, rep: Reply | None, timeout: float = 6.0):
        """Send one command on the Control Point; when it has a reply, wait for it. One at a time."""
        async with self._lock:
            fut = None
            if rep is not None:
                fut = self.loop.create_future()
                self._waiting = (rep, fut)
            try:
                await self._call(self.chars[CONTROL], "org.bluez.GattCharacteristic1", "WriteValue", "aya{sv}",
                                 [cmd, {"type": Variant("s", "request")}])
                return await asyncio.wait_for(fut, timeout) if fut else None
            finally:
                self._waiting = None

    async def _app_name(self, app_id: str) -> str:
        if app_id in self._apps:
            return self._apps[app_id]
        name = ""
        try:
            r = await self._ask(ask_app(app_id), Reply(1, [0]))
            name = (r or {}).get("attrs", {}).get(0, "")
        except Exception:
            pass
        name = name or _APP_NAMES.get(app_id, app_id.rsplit(".", 1)[-1].capitalize() if app_id else "iPhone")
        self._apps[app_id] = name
        return name

    async def _on_event(self, ev: dict):
        if ev["event"] == "removed":
            if ev["uid"] in self.calls:
                self._call_ended(ev["uid"])
            return
        if ev["event"] != "added" or ev["preexisting"]:
            return                                 # what was already on the phone when it connected: not news
        cmd, want = ask_notification(ev["uid"])
        try:
            r = await self._ask(cmd, Reply(0, want))
        except asyncio.TimeoutError:
            print("[iphone] the phone didn't send the notification's details", flush=True)
            return
        a = r["attrs"]
        app = await self._app_name(a.get(A_APP, ""))
        title, sub, body = a.get(A_TITLE, ""), a.get(A_SUBTITLE, ""), a.get(A_MESSAGE, "")
        item = {"app": app, "summary": title or app, "body": (f"{sub}: {body}" if sub else body).strip(),
                "source": "iphone", "category": ev["category"], "uid": ev["uid"],
                "important": ev["important"], "silent": ev["silent"], "app_id": a.get(A_APP, ""),
                "actions": {"positive": a.get(A_POS, "") if ev["positive"] else "",
                            "negative": a.get(A_NEG, "") if ev["negative"] else ""}}
        if ev["category"] == "incoming_call":
            self.calls[ev["uid"]] = item
            if self.on_call:
                self.on_call(item)
            return
        if self.on_notification:
            self.on_notification(item)

    def _call_ended(self, uid: int):
        self.calls.pop(uid, None)
        if self.on_call and not self.calls:
            self.on_call(None)

    async def perform(self, uid: int, positive: bool):
        await self._ask(action(uid, positive), None)


# Fallback names when the phone doesn't say (the common ones)
_APP_NAMES = {"net.whatsapp.WhatsApp": "WhatsApp", "com.apple.MobileSMS": "Messages",
              "com.apple.mobilephone": "Phone", "com.apple.mobilemail": "Mail", "com.google.Gmail": "Gmail",
              "com.apple.mobilecal": "Calendar", "ph.telegra.Telegraph": "Telegram", "com.facebook.Messenger":
              "Messenger", "com.burbn.instagram": "Instagram", "com.atebits.Tweetie2": "X",
              "com.tinyspeck.chatlyio": "Slack", "com.apple.reminders": "Reminders"}


# ---------------------------------------------------------------------------------------------- the thread
_link: Link | None = None
_thread: threading.Thread | None = None


def start(on_notification, on_call=None, name: str = "Delilah") -> Link:
    global _link, _thread
    if _link is not None:
        _link.on_notification, _link.on_call = on_notification, on_call
        return _link
    _link = Link(on_notification, on_call, name)

    def run():
        loop = asyncio.new_event_loop()
        _link.loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(_link.run())
        except Exception as e:
            _link.state["error"] = repr(e)
            print(f"[iphone] stopped: {e!r}", flush=True)

    _thread = threading.Thread(target=run, daemon=True, name="iphone-ble")
    _thread.start()
    return _link


def stop():
    global _link
    if _link and _link.loop:
        asyncio.run_coroutine_threadsafe(_link.stop(), _link.loop).result(5)
    _link = None


def pair_window(seconds: float = 120):
    if _link:
        _link.pair_until = time.time() + seconds


def perform(uid: int, positive: bool) -> bool:
    if not (_link and _link.loop and _link.chars):
        return False
    try:
        asyncio.run_coroutine_threadsafe(_link.perform(uid, positive), _link.loop).result(8)
        return True
    except Exception as e:
        print(f"[iphone] action failed: {e!r}", flush=True)
        return False


def current_call() -> dict | None:
    if _link and _link.calls:
        return list(_link.calls.values())[-1]
    return None


def status() -> dict:
    if not _link:
        return {"enabled": False, "adapter": False, "advertising": False, "connected": False, "phone": "", "error": ""}
    return dict(_link.state, pairing=time.time() < _link.pair_until, code=_link.last_code)
