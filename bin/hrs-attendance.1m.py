#!/usr/bin/env python3
from __future__ import annotations

import dataclasses
import datetime as dt
import fcntl
import json
import os
import pathlib
import plistlib
import select
import shutil
import signal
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
PROFILE_PATH = "/user-board-profile"
LEAVE_PATH = "/features/core-app-features-board-objects-widgets/data?ID=1185&module=user&mode=view&object=user-board-profile&board_type=detail&tab=173&name=furlough&_json=1&object_id="
WFH_FORM = "/apps/approval-absence-absence/add"
LEAVE_FORM = "/apps/approval-leave-leave/add"
SCAN_FORM = "/apps/approval-inout-inout/add"
WFH_REASON = "L\u00e0m vi\u1ec7c t\u1eeb xa"
LEAVE_REASON = "Ngh\u1ec9 ph\u00e9p n\u0103m"
SHIFT_FIRST_HALF = "N\u1eeda ca \u0111\u1ea7u"
SHIFT_SECOND_HALF = "N\u1eeda ca sau"
SCAN_REASON = "Qu\u00ean ch\u1ea5m c\u00f4ng/ Xin \u0111i tr\u1ec5 - v\u1ec1 s\u1edbm"
SCAN_IN = "V\u00e0o"
SCAN_OUT = "Ra"
FORM_START = "08:30"
FORM_END = "17:30"
FORM_CHECKIN = "08:30"
FORM_CHECKOUT = "18:30"
FORM_PAUSE = 2
WORK_SPAN = dt.timedelta(hours=9)
WARN_BEFORE = dt.timedelta(minutes=15)
REPEAT_EVERY = dt.timedelta(minutes=10)
FETCH_RETRY = dt.timedelta(minutes=10)
FETCH_WAITING_CHECKIN = dt.timedelta(minutes=2)
FETCH_NO_SHIFT = dt.timedelta(hours=1)
HEADLESS_POLLS = 8
HEADLESS_PAUSE = 1.5
LOGIN_POLLS = 100
LOGIN_PAUSE = 3
PIPE_TIMEOUT = 30
FORM_SLOTS = 5
WFH_SLOTS = 2
WFH_LEAD_DAYS = 2
EARLY_GRACE = dt.timedelta(minutes=30)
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

FOCUS_SCRIPT = """
function run(argv) {
  ObjC.import("AppKit");
  var app = $.NSRunningApplication.runningApplicationWithProcessIdentifier(parseInt(argv[0]));
  if (!app.isNil()) app.activateWithOptions(3);
}
"""

FILL_SCRIPT = r"""
(function () {
  if (location.origin !== '__ORIGIN__' || document.readyState !== 'complete' || location.pathname !== '__FORM__') return '';
  if (window.__hrsFill) return window.__hrsFill === 'filling' ? '' : window.__hrsFill;
  var steps = __STEPS__;
  var field = function (suffix) {
    return Array.prototype.filter.call(document.querySelectorAll('input[name], select[name]'), function (node) {
      return !node.disabled && node.name.slice(-suffix.length) === suffix;
    })[0];
  };
  var choice = function (select, label) {
    return Array.prototype.filter.call(select.options, function (option) { return label ? option.text.trim() === label : option.value !== ''; })[0];
  };
  var usable = function (step) {
    var target = field(step[0]);
    if (!target || target.tagName !== 'SELECT') return target || null;
    return choice(target, step[1]) && target['@plugin:xselect-instance'] ? target : null;
  };
  if (!usable(steps[0])) return '';
  var pause = function (ms) { return new Promise(function (done) { setTimeout(done, ms); }); };
  var waitFor = async function (step) {
    for (var tries = 0; tries < 25; tries++) {
      var target = usable(step);
      if (target) return target;
      await pause(200);
    }
    throw new Error(step[0]);
  };
  window.__hrsFill = 'filling';
  (async function () {
    for (var i = 0; i < steps.length; i++) {
      var target = await waitFor(steps[i]);
      var widget = target['@plugin:xselect-instance'];
      target.value = target.tagName === 'SELECT' ? choice(target, steps[i][1]).value : steps[i][1];
      if (widget) { widget.update(); widget.updateCaret(); }
      window.jQuery(target).trigger('input').trigger('change').trigger('blur');
      await pause(400);
    }
    window.__hrsFill = 'done';
  })().catch(function () { window.__hrsFill = 'failed'; });
  return '';
})()
"""

PAGE_SCRIPT = r"""
(function () {
  var today = '__TODAY__';
  var marker = 'User-Board-AttendanceTable';
  var fields = ['DATE', 'CODE', 'TIME_START', 'CHECKIN', 'CHECKOUT', 'NO_CHECKIN', 'NO_CHECKOUT', 'NO_CHECKINOUT', 'NO_CHECKINOUT_NUMBER', 'IS_MANUAL_DATE'];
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
  var plain = function (text) {
    while (/&(quot|amp|lt|#039);/.test(text)) text = decode(text);
    return text;
  };
  var fetchText = function (path) {
    var request = new XMLHttpRequest();
    request.open('GET', path, false);
    request.send();
    return request.status === 200 ? request.responseText : '';
  };
  var cell = function (row, name) {
    var found = row.match(new RegExp('"' + name + '":\\{"html":"([0-9.]+)"'));
    return found ? Number(found[1]) : null;
  };
  var leave = function (year) {
    try {
      var owner = plain(fetchText('__PROFILE__')).match(/"object_id":(\d+)/);
      if (!owner) return null;
      var table = plain(JSON.parse(fetchText('__LEAVE__' + owner[1])).content);
      var at = table.indexOf('"detail_year":{"html":"' + year);
      if (at < 0) return null;
      var next = table.indexOf('"detail_year":{"html":"', at + 1);
      var row = table.slice(at, next < 0 ? table.length : next);
      var left = cell(row, 'furlough_total_closed_more');
      return left === null ? null : {left: left};
    } catch (e) {
      return null;
    }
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
  data.leave = leave(year);
  return JSON.stringify(data);
})()
"""


class DevTools:
    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer
        self.buffer = b""
        self.last_id = 0
        self.sessions = {}

    def receive(self):
        while b"\0" not in self.buffer:
            ready, _, _ = select.select([self.reader], [], [], PIPE_TIMEOUT)
            chunk = os.read(self.reader, 65536) if ready else b""
            if not chunk:
                raise ConnectionError("devtools pipe closed")
            self.buffer += chunk
        message, _, self.buffer = self.buffer.partition(b"\0")
        return json.loads(message)

    def send(self, request):
        data = json.dumps(request).encode() + b"\0"
        while data:
            data = data[os.write(self.writer, data):]

    def call(self, method, session=None, **params):
        self.last_id += 1
        request = {"id": self.last_id, "method": method, "params": params}
        if session:
            request["sessionId"] = session
        self.send(request)
        while True:
            message = self.receive()
            if message.get("id") == self.last_id:
                return message.get("result", {})

    def page_sessions(self):
        targets = self.call("Target.getTargets").get("targetInfos", [])
        for target in targets:
            identifier = target.get("targetId")
            if target.get("type") != "page":
                continue
            if identifier not in self.sessions:
                self.sessions[identifier] = self.call("Target.attachToTarget", targetId=identifier, flatten=True).get("sessionId")
            if self.sessions[identifier]:
                yield self.sessions[identifier]

    def evaluate_pages(self, expression):
        values = []
        for session in list(self.page_sessions()):
            result = self.call("Runtime.evaluate", session=session, expression=expression, returnByValue=True)
            values.append(result.get("result", {}).get("value"))
        return [value for value in values if value]

    def close(self):
        for descriptor in (self.reader, self.writer):
            try:
                os.close(descriptor)
            except OSError:
                pass


@dataclasses.dataclass
class Day:
    shift: str
    shift_start: dt.datetime | None
    checkin: dt.datetime | None
    last_scan: dt.datetime | None
    marked_done: bool
    wfh: bool

    @property
    def home_day(self):
        return self.wfh and not self.checkin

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


def short_date(iso):
    return f"{iso[8:10]}/{iso[5:7]}"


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
        "leave": state.get("leave"),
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
    DATA_DIR.chmod(0o700)
    STATE_FILE.write_text(json.dumps(state))


def profile_chrome():
    found = subprocess.run(["pgrep", "-f", f"^{CHROME} --user-data-dir={PROFILE_DIR}"], capture_output=True, text=True).stdout.split()
    return int(found[0]) if found else None


def is_orphan(pid):
    return subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True).stdout.strip() == "1"


def stop_orphan(pid):
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    deadline = time.time() + 5
    while time.time() < deadline and profile_chrome() == pid:
        time.sleep(0.2)


def bring_to_front(pid):
    detach(["osascript", "-l", "JavaScript", "-e", FOCUS_SCRIPT, str(pid)])


def launch_chrome(headless, path=BOARD_PATH):
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.chmod(0o700)
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        (PROFILE_DIR / name).unlink(missing_ok=True)
    command = [CHROME, f"--user-data-dir={PROFILE_DIR}", "--no-first-run", "--no-default-browser-check", "--remote-debugging-pipe"]
    if headless:
        command += ["--headless=new", "--disable-gpu"]
    command.append(HRS_ORIGIN + path)
    chrome_reads, we_write = os.pipe()
    we_read, chrome_writes = os.pipe()

    def wire_pipe():
        source = fcntl.fcntl(chrome_reads, fcntl.F_DUPFD, 10)
        sink = fcntl.fcntl(chrome_writes, fcntl.F_DUPFD, 10)
        os.dup2(source, 3)
        os.dup2(sink, 4)
        os.close(source)
        os.close(sink)

    chrome = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=False, preexec_fn=wire_pipe)
    os.close(chrome_reads)
    os.close(chrome_writes)
    return chrome, DevTools(we_read, we_write)


def page_expression(today):
    script = PAGE_SCRIPT.strip().replace("__TODAY__", today.isoformat()).replace("__PATH__", BOARD_PATH).replace("__PROFILE__", PROFILE_PATH).replace("__LEAVE__", LEAVE_PATH)
    ready = f"location.origin === '{HRS_ORIGIN}' && document.readyState === 'complete'"
    return f"{ready} ? {script} : JSON.stringify({{error: 'login'}})"


def stop_chrome(chrome, tools):
    try:
        tools.call("Browser.close")
    except (OSError, ValueError):
        pass
    tools.close()
    try:
        chrome.wait(timeout=5)
    except subprocess.TimeoutExpired:
        chrome.kill()


def active_chrome():
    running = profile_chrome()
    if running and is_orphan(running):
        stop_orphan(running)
        return None
    return running


def long_date(day):
    return day.strftime("%d/%m/%Y")


def form_plan(kind, day):
    if kind == "wfh":
        return WFH_FORM, [["[date_start]", long_date(day)], ["[time_start]", FORM_START], ["[time_end]", FORM_END], ["[reason]", WFH_REASON]]
    if kind == "leave":
        return LEAVE_FORM, [["reason", LEAVE_REASON], ["[shifts_start]", SHIFT_FIRST_HALF], ["[shifts_end]", SHIFT_SECOND_HALF]]
    if kind == "in":
        return SCAN_FORM, [["[date]", long_date(day)], ["[time]", FORM_CHECKIN], ["[type]", SCAN_IN], ["[reason]", SCAN_REASON], ["[shift_id]", ""]]
    if kind == "out":
        return SCAN_FORM, [["[date]", long_date(day)], ["[time]", FORM_CHECKOUT], ["[type]", SCAN_OUT], ["[reason]", SCAN_REASON], ["[shift_id]", ""]]
    raise ValueError(f"unknown form: {kind}")


def fill_expression(path, steps):
    return FILL_SCRIPT.strip().replace("__ORIGIN__", HRS_ORIGIN).replace("__FORM__", path).replace("__STEPS__", json.dumps(steps))


def open_form(kind, day):
    path, steps = form_plan(kind, day)
    if not os.path.exists(CHROME):
        return
    running = active_chrome()
    if running:
        bring_to_front(running)
        return
    chrome, tools = launch_chrome(False, path)
    bring_to_front(chrome.pid)
    expression = fill_expression(path, steps)
    filled = seen_page = False
    try:
        while True:
            time.sleep(FORM_PAUSE)
            pages = list(tools.page_sessions())
            if seen_page and not pages:
                break
            seen_page = seen_page or bool(pages)
            filled = filled or bool(tools.evaluate_pages(expression))
    except (OSError, ValueError):
        pass
    finally:
        stop_chrome(chrome, tools)


def read_period(today, headless):
    if not os.path.exists(CHROME):
        return {"error": "no_chrome"}
    running = active_chrome()
    if running:
        if not headless:
            bring_to_front(running)
        return None
    polls, pause = (HEADLESS_POLLS, HEADLESS_PAUSE) if headless else (LOGIN_POLLS, LOGIN_PAUSE)
    chrome, tools = launch_chrome(headless)
    if not headless:
        bring_to_front(chrome.pid)
    payload = {"error": "login"}
    try:
        expression = page_expression(today)
        for _ in range(polls):
            time.sleep(pause)
            answers = [json.loads(value) for value in tools.evaluate_pages(expression)]
            payload = next((answer for answer in answers if "records" in answer), {"error": "login"})
            if "records" in payload:
                break
    except (OSError, ValueError):
        payload = {"error": "chrome_error" if headless else "login"}
    finally:
        stop_chrome(chrome, tools)
    return payload


def refresh(state, now, headless):
    payload = read_period(now.date(), headless)
    if payload is None:
        return
    state["tried_at"] = stamp(now)
    state["error"] = payload.get("error")
    if "records" in payload:
        state["records"] = payload["records"]
        state["wfh"] = payload.get("wfh", [])
        state["leave"] = payload.get("leave")
        state["fetched_at"] = stamp(now)


def today_view(state, today):
    record = next((r for r in state["records"] if r.get("DATE") == today.isoformat()), None)
    wfh = today.isoformat() in state["wfh"]
    if not record:
        return Day(shift="", shift_start=None, checkin=None, last_scan=None, marked_done=False, wfh=True) if wfh else None
    return Day(
        shift=record.get("CODE") or "",
        shift_start=parse_time(record.get("TIME_START")),
        checkin=parse_time(record.get("CHECKIN")),
        last_scan=parse_time(record.get("CHECKOUT")),
        marked_done=bool(state.get("done")),
        wfh=wfh,
    )


def needs_login(state):
    return state["error"] == "login" and not state["fetched_at"]


def fetch_interval(day, state):
    if state["error"] == "login":
        return None
    if not state["fetched_at"]:
        return FETCH_RETRY
    if not day or day.home_day:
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
    checkin, checkout = parse_time(record.get("CHECKIN")), parse_time(record.get("CHECKOUT"))
    if checkin and checkout and checkin + WORK_SPAN - checkout >= EARLY_GRACE:
        parts.append(f"left {span(checkin + WORK_SPAN - checkout)} before 9h")
    return ", ".join(parts)


def open_issues(records, today):
    past = (r for r in records if r.get("DATE", "") < today.isoformat() and not r.get("IS_MANUAL_DATE"))
    return sorted((r for r in past if issue_reason(r)), key=lambda r: r["DATE"])


def issue_forms(record):
    forms = []
    if record.get("NO_CHECKIN") or record.get("NO_CHECKINOUT"):
        forms.append(("in", f"Open check-in form, {FORM_CHECKIN}"))
    if record.get("NO_CHECKOUT") or record.get("NO_CHECKINOUT") or not forms:
        forms.append(("out", f"Open check-out form, {FORM_CHECKOUT}"))
    return forms


def forms_used(records):
    return sum(r.get("NO_CHECKINOUT_NUMBER") or 0 for r in records)


def in_warning(day, now):
    return now >= day.target - WARN_BEFORE


def checkout_alerts(day, now, state):
    sent = state["sent"]
    if day.home_day:
        return []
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
    days = "; ".join(f"{short_date(r['DATE'])} {issue_reason(r)}" for r in issues)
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
    text = str(text).replace("|", "/").replace("\n", " ")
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
    if day.home_day:
        return item("WFH", sfimage="house", color=C_GOOD)
    if not day.checkin:
        started = day.shift_start and now >= day.shift_start
        return item("No check-in", sfimage="exclamationmark.triangle.fill", color=C_BAD if started else C_WARN)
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
    if day.home_day:
        return "Working from home", "No check-in needed today", C_GOOD
    if not day.checkin:
        started = day.shift_start and now >= day.shift_start
        return "Not checked in", f"Shift {day.shift}", C_BAD if started else C_WARN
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


def form_action(text, kind, day, **params):
    return item(text, bash=f'"{PLUGIN_PATH}"', param1="--form", param2=kind, param3=day.isoformat(), terminal="false", **params)


def next_wfh_day(today):
    day = today + dt.timedelta(days=WFH_LEAD_DAYS)
    while day.weekday() > 4:
        day += dt.timedelta(days=1)
    return day


def wfh_status(state, today):
    used = len(state["wfh"])
    left = WFH_SLOTS - used
    label = f"WFH  {slots(used, WFH_SLOTS)}"
    if left <= 0:
        return f"{label}  none left", C_DIM, False
    last_day = dt.date.fromisoformat(max(r["DATE"] for r in state["records"]))
    deadline = last_day - dt.timedelta(days=WFH_LEAD_DAYS)
    if today > deadline:
        return f"{label}  {left} unused", None, False
    return f"{label}  {left} left, submit by {deadline.strftime('%a %d/%m')}", C_WARN if today == deadline else None, True


def wfh_lines(state, today):
    text, color, bookable = wfh_status(state, today)
    if not bookable:
        return [item(text, sfimage="house", color=color)]
    day = next_wfh_day(today)
    request = f"--Request WFH for {day.strftime('%a %d/%m')}"
    return [form_action(text, "wfh", day, sfimage="house", color=color), form_action(request, "wfh", day, sfimage="square.and.pencil")]


def days(value):
    return f"{value:g}"


def leave_lines(leave, today):
    text = f"Leave  {days(leave['left'])} days left"
    if leave["left"] <= 0:
        return [item(text, sfimage="sun.max", color=C_DIM)]
    return [form_action(text, "leave", today, sfimage="sun.max"), form_action("--Request annual leave", "leave", today, sfimage="square.and.pencil")]


def issue_lines(record, can_submit):
    day = dt.date.fromisoformat(record["DATE"])
    title = item(f"Submit a form: {short_date(record['DATE'])}, {issue_reason(record)}", sfimage="exclamationmark.triangle", color=C_WARN)
    if not can_submit:
        return [title]
    return [title] + [form_action(f"--{label}", kind, day, sfimage="square.and.pencil") for kind, label in issue_forms(record)]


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
    lines += wfh_lines(state, today)
    if state.get("leave"):
        lines += leave_lines(state["leave"], today)
    lines.append(item(f"Valid days: {len(past) - len(issues)} of {len(past)}", sfimage="calendar", color=C_WARN if issues else None))
    for record in issues:
        lines += issue_lines(record, left > 0)
    return lines


def detail_lines(day, state):
    lines = ["Details"]
    if day and day.shift:
        lines.append(item(f"--Shift: {day.shift}"))
        lines.append(item(f"--Last scan: {clock(day.last_scan)}"))
    lines.append(item(f"--WFH days used: {', '.join(short_date(d) for d in state['wfh']) or 'none'}"))
    lines.append(item(f"--Last synced: {clock(parse_time(state.get('fetched_at')))}"))
    return lines


def action_lines(day, state):
    run = {"bash": f'"{PLUGIN_PATH}"', "terminal": "false", "refresh": "true"}
    lines = [item("Sync with HRS", sfimage="arrow.clockwise", param1="--sync", **run)]
    if day and day.marked_done:
        lines.append(item("Undo checked out", sfimage="arrow.uturn.backward", param1="--undo", **run))
    elif day and day.checkin and not day.checked_out:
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


def swiftbar_running():
    return subprocess.run(["pgrep", "-x", "SwiftBar"], capture_output=True).returncode == 0


def restart_swiftbar():
    subprocess.run(["pkill", "-x", "SwiftBar"], capture_output=True)
    deadline = time.time() + 5
    while time.time() < deadline and swiftbar_running():
        time.sleep(0.2)
    subprocess.run(["open", "-a", "SwiftBar"], check=True)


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
    restart_swiftbar()
    print(f"Installed: {target}")
    print("A Chrome window opens now. Sign in to HRS; the window closes itself once synced.")
    subprocess.run([str(target), "--sync"], check=True)
    print("Done. Look for the clock item in the menu bar.")


def run_action(args, state, now):
    if "--mute" in args:
        state["muted"] = not state["muted"]
    if "--done" in args:
        state["done"] = True
    if "--undo" in args:
        state["done"] = False
    if "--sync" in args:
        refresh(state, now, headless=True)
        if state["error"]:
            refresh(state, now, headless=False)
    save_state(state)
    reload_menu()


def main(args):
    if "--install" in args:
        install()
        return
    if args[:1] == ["--form"] and len(args) == 3:
        detach([PLUGIN_PATH, "--open-form", *args[1:]])
        return
    if args[:1] == ["--open-form"] and len(args) == 3:
        open_form(args[1], dt.date.fromisoformat(args[2]))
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
