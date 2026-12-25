#!/usr/bin/env python3
from __future__ import annotations

import base64
import dataclasses
import datetime as dt
import json
import os
import pathlib
import plistlib
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
SWIFTBAR_APP = pathlib.Path("/Applications/SwiftBar.app")
SWIFTBAR_DOMAIN = "com.ameba.SwiftBar"
SWIFTBAR_TEAM = "X93LWC49WV"
SWIFTBAR_RELEASE = "https://api.github.com/repos/swiftbar/SwiftBar/releases/latest"
LOGIN_AGENT = pathlib.Path.home() / "Library" / "LaunchAgents" / "vn.be.hrs-attendance.swiftbar.plist"
HRS_ORIGIN = "https://hrs.be.com.vn"
BOARD_PATH = "/user-board-attendance"
WORK_SPAN = dt.timedelta(hours=9)
WARN_BEFORE = dt.timedelta(minutes=15)
REPEAT_EVERY = dt.timedelta(minutes=10)
FETCH_RETRY = dt.timedelta(minutes=10)
FETCH_WAITING_CHECKIN = dt.timedelta(minutes=10)
FETCH_NO_SHIFT = dt.timedelta(hours=1)
HEADLESS_POLLS = 8
HEADLESS_PAUSE = 1.5
LOGIN_POLLS = 100
LOGIN_PAUSE = 3
FORM_SLOTS = 5
WFH_SLOTS = 2
WFH_LEAD_DAYS = 2
EARLY_GRACE_MINUTES = 30
BAR_SEGMENTS = 10
ALERT_SOUND = "/System/Library/Sounds/Glass.aiff"
ALERT_SECONDS = 30
DATA_DIR = pathlib.Path.home() / ".hrs-attendance-bar"
STATE_FILE = DATA_DIR / "state.json"
PROFILE_DIR = DATA_DIR / "chrome"
PLUGIN_PATH = str(pathlib.Path(__file__).resolve())
PLUGIN_NAME = "hrs-attendance.1m.py"
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"

C_GOOD = "#005e00,#00cc44"
C_WARN = "#dd5500,#ffaa00"
C_BAD = "#dd0000,#ff4444"
C_DIM = "#555555,#aaaaaa"

ERROR_HINTS = {
    "login": "Not signed in to HRS, choose Sync with HRS",
    "busy": "The HRS window is still open, close it and sync again",
    "no_chrome": "Google Chrome is not installed",
    "timeout": "HRS did not answer in time",
    "chrome_error": "Could not start Chrome for HRS",
}

ALERT_SCRIPT = """
on run argv
  tell me to activate
  set answer to display dialog (item 2 of argv) with title (item 1 of argv) buttons {item 3 of argv, "OK"} default button "OK" giving up after (item 5 of argv) with icon caution
  if button returned of answer is (item 3 of argv) then do shell script quoted form of (item 6 of argv) & " " & (item 4 of argv)
end run
"""

PAGE_SCRIPT = r"""
(function () {
  var today = '__TODAY__';
  var marker = 'User-Board-AttendanceTable';
  var fields = ['DATE', 'CODE', 'TIME_START', 'CHECKIN', 'CHECKOUT', 'LATE_MINUTE', 'SOON_MINUTE', 'NO_CHECKIN', 'NO_CHECKOUT', 'NO_CHECKINOUT', 'NO_CHECKINOUT_NUMBER', 'IS_MANUAL_DATE'];
  var decode = function (text) {
    var area = document.createElement('textarea');
    area.innerHTML = text;
    return area.value;
  };
  var objectStart = function (text, pos) {
    var depth = 0;
    for (var i = pos; i >= 0; i--) {
      if (text[i] === '}') depth++;
      else if (text[i] === '{') {
        if (depth === 0) return i;
        depth--;
      }
    }
    return -1;
  };
  var objectEnd = function (text, start) {
    var open = 0, quoted = false;
    for (var i = start; i < text.length; i++) {
      var ch = text[i];
      if (quoted) {
        if (ch === '\\') i++;
        else if (ch === '"') quoted = false;
      } else if (ch === '"') quoted = true;
      else if (ch === '{') open++;
      else if (ch === '}' && --open === 0) return i + 1;
    }
    return -1;
  };
  var parseAt = function (text, start) {
    var end = start < 0 ? -1 : objectEnd(text, start);
    if (end < 0) return null;
    try { return JSON.parse(text.slice(start, end)); } catch (e) { return null; }
  };
  var boardBody = function (month, year) {
    var request = new XMLHttpRequest();
    request.open('GET', '__PATH__?month=' + month + '&year=' + year, false);
    request.send();
    var html = request.responseText;
    var at = html.indexOf(marker);
    if (request.status !== 200 || at < 0) return null;
    var head = html.slice(0, at);
    var open = Math.max(head.lastIndexOf('="'), head.lastIndexOf("='"));
    var close = html.indexOf(html[open + 1], open + 2);
    var items = JSON.parse(decode(html.slice(open + 2, close))).items || [];
    for (var i = 0; i < items.length; i++) {
      if (items[i].name === marker) return items[i].content.body;
    }
    return null;
  };
  var shiftRecords = function (body) {
    var seen = {}, found = [], pattern = /"DATE":"\d{4}-\d{2}-\d{2}"/g, match;
    while ((match = pattern.exec(body))) {
      var start = objectStart(body, match.index);
      if (seen[start]) continue;
      seen[start] = true;
      var record = parseAt(body, start);
      if (!record || !record.TIME_START || record.SHIFTS) continue;
      var slim = {};
      fields.forEach(function (name) { slim[name] = record[name]; });
      found.push(slim);
    }
    return found;
  };
  var wfhDates = function (body) {
    var dates = {}, key = '"applications":', at = -1;
    while ((at = body.indexOf(key, at + 1)) !== -1) {
      var apps = parseAt(body, body.indexOf('{', at));
      var dateAt = body.lastIndexOf('"DATE":"', at);
      if (!apps || dateAt < 0 || !apps.meetings || !Object.keys(apps.meetings).length) continue;
      dates[body.substr(dateAt + 8, 10)] = true;
    }
    return Object.keys(dates).sort();
  };
  var period = function (month, year) {
    var body = boardBody(month, year);
    if (body === null) return null;
    while (body.indexOf('&quot;') !== -1 || body.indexOf('&amp;') !== -1) body = decode(body);
    return {records: shiftRecords(body), wfh: wfhDates(body)};
  };
  var hasToday = function (data) {
    return data.records.some(function (record) { return record.DATE === today; });
  };
  var year = Number(today.slice(0, 4)), month = Number(today.slice(5, 7));
  var data = period(month, year);
  if (data === null) return JSON.stringify({error: 'login'});
  if (!hasToday(data)) {
    var next = period(month === 12 ? 1 : month + 1, month === 12 ? year + 1 : year);
    if (next && hasToday(next)) data = next;
  }
  return JSON.stringify(data);
})()
"""


class DevTools:
    def __init__(self, url):
        address, _, path = url.partition("://")[2].partition("/")
        host, _, port = address.partition(":")
        self.sock = socket.create_connection((host, int(port)), timeout=30)
        self.last_id = 0
        key = base64.b64encode(os.urandom(16)).decode()
        handshake = (
            f"GET /{path} HTTP/1.1\r\nHost: {address}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(handshake.encode())
        reply = b""
        while b"\r\n\r\n" not in reply:
            reply += self.read(1)

    def read(self, size):
        data = b""
        while len(data) < size:
            chunk = self.sock.recv(size - len(data))
            if not chunk:
                raise ConnectionError("devtools socket closed")
            data += chunk
        return data

    def send(self, text):
        payload = text.encode()
        mask = os.urandom(4)
        size = len(payload)
        if size < 126:
            header = bytes([0x81, 0x80 | size])
        elif size < 65536:
            header = bytes([0x81, 0x80 | 126]) + struct.pack(">H", size)
        else:
            header = bytes([0x81, 0x80 | 127]) + struct.pack(">Q", size)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        self.sock.sendall(header + mask + masked)

    def receive(self):
        parts = []
        while True:
            first, second = self.read(2)
            opcode, size = first & 0x0F, second & 0x7F
            if size == 126:
                size = struct.unpack(">H", self.read(2))[0]
            elif size == 127:
                size = struct.unpack(">Q", self.read(8))[0]
            payload = self.read(size)
            if opcode == 0x8:
                raise ConnectionError("devtools socket closed")
            if opcode in (0x9, 0xA):
                continue
            parts.append(payload)
            if first & 0x80:
                return b"".join(parts).decode()

    def call(self, method, **params):
        self.last_id += 1
        self.send(json.dumps({"id": self.last_id, "method": method, "params": params}))
        while True:
            message = json.loads(self.receive())
            if message.get("id") == self.last_id:
                return message.get("result", {})

    def evaluate(self, expression):
        return self.call("Runtime.evaluate", expression=expression, returnByValue=True).get("result", {}).get("value")


@dataclasses.dataclass
class Day:
    shift: str
    shift_start: dt.datetime | None
    checkin: dt.datetime | None
    last_scan: dt.datetime | None
    marked_done: bool

    @property
    def target(self):
        return self.checkin + WORK_SPAN if self.checkin else None

    @property
    def checked_out(self):
        scanned = bool(self.target and self.last_scan and self.last_scan >= self.target)
        return bool(self.checkin) and (self.marked_done or scanned)


def parse_time(value):
    try:
        return dt.datetime.strptime(value or "", TIME_FORMAT)
    except ValueError:
        return None


def stamp(moment):
    return moment.strftime(TIME_FORMAT)


def span(delta):
    minutes = int(abs(delta).total_seconds() // 60)
    hours, rest = divmod(minutes, 60)
    return f"{hours}h {rest:02d}m" if hours else f"{rest}m"


def clock(moment):
    return moment.strftime("%H:%M") if moment else "--:--"


def load_state(today):
    try:
        state = json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        state = {}
    if state.get("date") == today.isoformat():
        return state
    return {
        "date": today.isoformat(),
        "records": state.get("records", []),
        "wfh": state.get("wfh", []),
        "fetched_at": None,
        "tried_at": None,
        "error": None,
        "sent": [],
        "last_repeat": None,
        "muted": False,
        "done": False,
    }


def save_state(state):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state))


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def profile_in_use():
    return subprocess.run(["pgrep", "-f", f"user-data-dir={PROFILE_DIR}"], capture_output=True).returncode == 0


def launch_chrome(port, headless):
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        (PROFILE_DIR / name).unlink(missing_ok=True)
    command = [CHROME, f"--user-data-dir={PROFILE_DIR}", "--no-first-run", "--no-default-browser-check", f"--remote-debugging-port={port}"]
    if headless:
        command += ["--headless=new", "--disable-gpu"]
    command.append(HRS_ORIGIN + BOARD_PATH)
    return subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def page_socket(port):
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            targets = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=3).read())
        except (OSError, ValueError):
            targets = []
        for target in targets:
            if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                return target["webSocketDebuggerUrl"]
        time.sleep(0.3)
    raise TimeoutError("no devtools page")


def page_expression(today):
    script = PAGE_SCRIPT.strip().replace("__TODAY__", today.isoformat()).replace("__PATH__", BOARD_PATH)
    ready = f"location.origin === '{HRS_ORIGIN}' && document.readyState === 'complete'"
    return f"{ready} ? {script} : JSON.stringify({{error: 'login'}})"


def stop_chrome(chrome, tools):
    try:
        if tools:
            tools.call("Browser.close")
    except (OSError, ValueError):
        pass
    try:
        chrome.wait(timeout=5)
    except subprocess.TimeoutExpired:
        chrome.kill()


def read_period(today, headless):
    if not os.path.exists(CHROME):
        return {"error": "no_chrome"}
    if profile_in_use():
        return {"error": "busy"}
    polls, pause = (HEADLESS_POLLS, HEADLESS_PAUSE) if headless else (LOGIN_POLLS, LOGIN_PAUSE)
    port = free_port()
    chrome = launch_chrome(port, headless)
    tools = None
    payload = {"error": "timeout"}
    try:
        tools = DevTools(page_socket(port))
        expression = page_expression(today)
        for _ in range(polls):
            time.sleep(pause)
            payload = json.loads(tools.evaluate(expression) or '{"error": "login"}')
            if "records" in payload:
                break
    except TimeoutError:
        payload = {"error": "chrome_error"}
    except (OSError, ValueError):
        payload = {"error": "chrome_error" if headless else "login"}
    finally:
        stop_chrome(chrome, tools)
    return payload


def refresh(state, now, headless):
    payload = read_period(now.date(), headless)
    state["tried_at"] = stamp(now)
    state["error"] = payload.get("error")
    if "records" in payload:
        state["records"] = payload["records"]
        state["wfh"] = payload.get("wfh", [])
        state["fetched_at"] = stamp(now)


def today_view(state, today):
    record = next((r for r in state["records"] if r.get("DATE") == today.isoformat()), None)
    if not record:
        return None
    return Day(
        shift=record.get("CODE") or "",
        shift_start=parse_time(record.get("TIME_START")),
        checkin=parse_time(record.get("CHECKIN")),
        last_scan=parse_time(record.get("CHECKOUT")),
        marked_done=bool(state.get("done")),
    )


def needs_login(state):
    return state["error"] == "login" and not state["fetched_at"]


def fetch_interval(day, state):
    if state["error"] == "login":
        return None
    if not state["fetched_at"]:
        return FETCH_RETRY
    if not day:
        return FETCH_NO_SHIFT
    if not day.checkin:
        return FETCH_WAITING_CHECKIN
    return None


def is_stale(state, day, now):
    interval = fetch_interval(day, state)
    tried = parse_time(state.get("tried_at"))
    return interval is not None and (tried is None or now - tried >= interval)


def issue_reason(record):
    parts = []
    if record.get("NO_CHECKIN") or record.get("NO_CHECKINOUT"):
        parts.append("no check-in")
    if record.get("NO_CHECKOUT") or record.get("NO_CHECKINOUT"):
        parts.append("no check-out")
    if record.get("LATE_MINUTE"):
        parts.append(f"late {record['LATE_MINUTE']} min")
    if (record.get("SOON_MINUTE") or 0) >= EARLY_GRACE_MINUTES:
        parts.append(f"early {record['SOON_MINUTE']} min")
    return ", ".join(parts)


def open_issues(records, today):
    past = (r for r in records if r.get("DATE", "") < today.isoformat() and not r.get("IS_MANUAL_DATE"))
    return sorted(((r["DATE"][5:], issue_reason(r)) for r in past if issue_reason(r)))


def forms_used(records):
    return sum(r.get("NO_CHECKINOUT_NUMBER") or 0 for r in records)


def in_warning(day, now):
    return now >= day.target - WARN_BEFORE


def checkout_alerts(day, now, state):
    sent = state["sent"]
    if not day.checkin:
        if day.shift_start and now >= day.shift_start and "no_checkin" not in sent:
            sent.append("no_checkin")
            return [("HRS: no check-in yet", f"Shift {day.shift} has started", "Mute today", "--mute")]
        return []
    if day.checked_out or not in_warning(day, now):
        return []
    if now < day.target:
        if "pre" in sent:
            return []
        sent.append("pre")
        body = f"{span(day.target - now)} left, leave at {clock(day.target)}"
        return [("HRS: prepare to check out", body, "Checked out", "--done")]
    last_repeat = parse_time(state.get("last_repeat"))
    if "at" in sent and last_repeat and now - last_repeat < REPEAT_EVERY:
        return []
    if "at" not in sent:
        sent.append("at")
    state["last_repeat"] = stamp(now)
    body = f"9h reached at {clock(day.target)}, over by {span(now - day.target)}"
    return [("HRS: time to check out", body, "Checked out", "--done")]


def form_alerts(now, state):
    issues = open_issues(state["records"], now.date())
    if not issues or "forms" in state["sent"]:
        return []
    state["sent"].append("forms")
    left = FORM_SLOTS - forms_used(state["records"])
    days = "; ".join(f"{date} {reason}" for date, reason in issues)
    return [("HRS: request form needed", f"{days}. {left} of {FORM_SLOTS} form slots left", "Mute today", "--mute")]


def login_alerts(now, state):
    if not needs_login(state) or now.weekday() > 4 or "login" in state["sent"]:
        return []
    state["sent"].append("login")
    return [("HRS: sign in to sync", "Today's check-in is unknown until you sync", "Sign in", "--sync")]


def due_alerts(day, now, state):
    if state["muted"]:
        return []
    return login_alerts(now, state) + (checkout_alerts(day, now, state) if day else []) + form_alerts(now, state)


def detach(command):
    subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def notify(title, body, button, action):
    detach(["afplay", ALERT_SOUND])
    detach(["osascript", "-e", ALERT_SCRIPT, title, body, button, action, str(ALERT_SECONDS), PLUGIN_PATH])


def reload_menu():
    subprocess.run(["open", "-g", "swiftbar://refreshallplugins"], capture_output=True)


def item(text, **params):
    shown = " ".join(f"{key}={value}" for key, value in params.items() if value is not None)
    return f"{text} | {shown}" if shown else text


def bar(ratio):
    filled = round(min(max(ratio, 0), 1) * BAR_SEGMENTS)
    return "\u2588" * filled + "\u2591" * (BAR_SEGMENTS - filled)


def slots(used, total):
    used = min(max(used, 0), total)
    return "\u25a0" * used + "\u25a1" * (total - used)


def title_line(day, now, state):
    if not day:
        if needs_login(state):
            return item("Sign in", sfimage="person.crop.circle.badge.exclamationmark", color=C_WARN)
        return item("HRS", sfimage="clock", color=C_DIM)
    if not day.checkin:
        started = day.shift_start and now >= day.shift_start
        return item("No check-in", sfimage="exclamationmark.circle", color=C_BAD if started else C_DIM)
    if day.checked_out:
        return item("Done", sfimage="checkmark.circle", color=C_GOOD)
    if now >= day.target:
        return item(f"+{span(now - day.target)}", sfimage="bell", color=C_BAD)
    if in_warning(day, now):
        return item(f"{span(day.target - now)} left", sfimage="clock", color=C_WARN)
    return item(clock(day.target), sfimage="clock")


def headline(day, now, state):
    if not day:
        if needs_login(state):
            return "Sign in to HRS", "Choose Sync with HRS below", C_WARN
        return "No shift today", None, None
    if not day.checkin:
        started = day.shift_start and now >= day.shift_start
        return "Not checked in", f"Shift {day.shift}", C_BAD if started else None
    since = f"in at {clock(day.checkin)}"
    if day.checked_out:
        return "Checked out", f"Leave time was {clock(day.target)}, {since}", C_GOOD
    if now >= day.target:
        return "Check out now", f"{span(now - day.target)} over, {since}", C_BAD
    return f"Leave at {clock(day.target)}", f"{span(day.target - now)} left, {since}", C_WARN if in_warning(day, now) else None


def day_meter(day, now):
    ratio = (now - day.checkin) / WORK_SPAN
    color = C_BAD if now >= day.target else C_WARN if in_warning(day, now) else C_GOOD
    return item(f"Day  {bar(ratio)} {min(int(ratio * 100), 100)}%", font="Menlo", size=12, color=color)


def wfh_line(state, today):
    used = len(state["wfh"])
    left = WFH_SLOTS - used
    label = f"WFH  {slots(used, WFH_SLOTS)}"
    if left <= 0:
        return item(f"{label}  none left", sfimage="house", color=C_DIM)
    last_day = dt.date.fromisoformat(max(r["DATE"] for r in state["records"]))
    deadline = last_day - dt.timedelta(days=WFH_LEAD_DAYS)
    if today > deadline:
        return item(f"{label}  {left} unused, too late to submit", sfimage="house", color=C_DIM)
    color = C_WARN if today == deadline else None
    return item(f"{label}  {left} left, submit by {deadline.strftime('%a %m-%d')}", sfimage="house", color=color)


def quota_lines(state, today):
    records = state["records"]
    if not records:
        return ["No data yet"]
    past = [r for r in records if r["DATE"] < today.isoformat()]
    issues = open_issues(records, today)
    used = forms_used(records)
    left = FORM_SLOTS - used
    forms_color = C_BAD if left <= 0 or len(issues) > left else C_WARN if left == 1 else None
    lines = [item(f"Forms  {slots(used, FORM_SLOTS)}  {max(left, 0)} left", sfimage="doc.text", color=forms_color)]
    lines.append(wfh_line(state, today))
    lines.append(item(f"Valid days: {len(past) - len(issues)} of {len(past)}", sfimage="calendar", color=C_WARN if issues else None))
    lines += [item(f"Submit a form: {date}, {reason}", sfimage="exclamationmark.triangle", color=C_WARN) for date, reason in issues]
    return lines


def detail_lines(day, state):
    lines = ["Details"]
    if day:
        lines.append(f"--Shift: {day.shift}")
        lines.append(f"--Last scan: {clock(day.last_scan)}")
    lines.append(f"--WFH days used: {', '.join(d[5:] for d in state['wfh']) or 'none'}")
    lines.append(f"--Last synced: {clock(parse_time(state.get('fetched_at')))}")
    return lines


def action_lines(day, state):
    run = {"bash": f'"{PLUGIN_PATH}"', "terminal": "false", "refresh": "true"}
    lines = [item("Sync with HRS", sfimage="arrow.clockwise", param1="--sync", **run)]
    if day and day.checkin and not day.checked_out:
        lines.append(item("Mark checked out", sfimage="checkmark.circle", param1="--done", **run))
    muted = state["muted"]
    lines.append(item("Unmute alerts" if muted else "Mute alerts today", sfimage="bell" if muted else "bell.slash", param1="--mute", **run))
    lines.append(item("Open HRS", sfimage="safari", href=f"{HRS_ORIGIN}{BOARD_PATH}"))
    return lines


def render(day, now, state):
    title, subtitle, color = headline(day, now, state)
    lines = [title_line(day, now, state), "---", item(title, size=15, color=color)]
    if subtitle:
        lines.append(item(subtitle, size=12, color=C_DIM))
    if state["error"] and not needs_login(state):
        lines.append(item(ERROR_HINTS.get(state["error"], state["error"]), sfimage="wifi.exclamationmark", color=C_BAD))
    lines.append("---")
    if day and day.checkin:
        lines.append(day_meter(day, now))
    lines += [*quota_lines(state, now.date()), "---", *detail_lines(day, state), "---", *action_lines(day, state)]
    return lines


def plugin_folder():
    found = subprocess.run(["defaults", "read", SWIFTBAR_DOMAIN, "PluginDirectory"], capture_output=True, text=True).stdout.strip()
    if found:
        return pathlib.Path(found)
    folder = pathlib.Path.home() / "Documents" / "swiftbar"
    subprocess.run(["defaults", "write", SWIFTBAR_DOMAIN, "PluginDirectory", str(folder)], check=True)
    return folder


def signed_by_swiftbar(app):
    verified = subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], capture_output=True).returncode == 0
    details = subprocess.run(["codesign", "-dv", str(app)], capture_output=True, text=True).stderr
    return verified and f"TeamIdentifier={SWIFTBAR_TEAM}" in details


def install_swiftbar():
    if shutil.which("brew"):
        subprocess.run(["brew", "install", "--cask", "swiftbar"], check=True)
        return
    print("Downloading SwiftBar...")
    with tempfile.TemporaryDirectory() as folder:
        release = json.loads(urllib.request.urlopen(SWIFTBAR_RELEASE, timeout=30).read())
        url = next(asset["browser_download_url"] for asset in release["assets"] if asset["name"].endswith(".zip"))
        archive = pathlib.Path(folder) / "SwiftBar.zip"
        urllib.request.urlretrieve(url, archive)
        subprocess.run(["ditto", "-x", "-k", str(archive), folder], check=True)
        app = pathlib.Path(folder) / SWIFTBAR_APP.name
        if not signed_by_swiftbar(app):
            sys.exit("The SwiftBar download failed its signature check. Install it from https://swiftbar.app.")
        subprocess.run(["ditto", str(app), str(SWIFTBAR_APP)], check=True)


def start_at_login():
    LOGIN_AGENT.parent.mkdir(parents=True, exist_ok=True)
    agent = {"Label": LOGIN_AGENT.stem, "ProgramArguments": ["/usr/bin/open", "-a", "SwiftBar"], "RunAtLoad": True}
    LOGIN_AGENT.write_bytes(plistlib.dumps(agent))


def install():
    if not os.path.exists(CHROME):
        sys.exit("Google Chrome is required. Install it, then run this again.")
    if not SWIFTBAR_APP.exists():
        install_swiftbar()
    start_at_login()
    folder = plugin_folder()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / PLUGIN_NAME
    if str(target.resolve()) != PLUGIN_PATH:
        shutil.copy2(PLUGIN_PATH, target)
    target.chmod(0o755)
    subprocess.run(["open", "-a", "SwiftBar"], check=True)
    print(f"Installed: {target}")
    print("A Chrome window opens now. Sign in to HRS; the window closes itself once synced.")
    subprocess.run([str(target), "--sync"], check=True)
    print("Done. Look for the clock item in the menu bar.")


def run_action(args, state, now):
    if "--mute" in args:
        state["muted"] = not state["muted"]
    if "--done" in args:
        state["done"] = True
    if "--sync" in args:
        refresh(state, now, headless=False)
    save_state(state)
    reload_menu()


def main(args):
    if "--install" in args:
        install()
        return
    now = dt.datetime.now().replace(microsecond=0)
    state = load_state(now.date())
    if args:
        run_action(args, state, now)
        return
    if is_stale(state, today_view(state, now.date()), now):
        refresh(state, now, headless=True)
    day = today_view(state, now.date())
    for alert in due_alerts(day, now, state):
        notify(*alert)
    save_state(state)
    print("\n".join(render(day, now, state)))


if __name__ == "__main__":
    main(sys.argv[1:])
