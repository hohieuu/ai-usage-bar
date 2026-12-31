#!/usr/bin/env python3
"""
Install or update: python3 hrs-attendance.1m.py --install
See how each day was counted: python3 hrs-attendance.1m.py --explain-streak
"""
from __future__ import annotations

import base64
import dataclasses
import datetime as dt
import fcntl
import hashlib
import json
import os
import pathlib
import plistlib
import random
import re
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
MESSAGE_EVERY = dt.timedelta(minutes=30)
BANNER_MARKS = (25, 50, 75)
HISTORY_PERIODS = 12
# HRS files these under a day's "applications" although nobody requested anything.
NOT_REQUESTS = {"process", "checks", "holiday"}
LEAVE_KEYS = re.compile(r"leave|furlough|vacation", re.IGNORECASE)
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

# (from this % of the day, messages). The highest band already reached is used.
DAY_MESSAGES = [
    (0, [
        "Người đã tới công ty, hồn còn kẹt ở ngã tư.",
        "Đang bật mode nhân viên... 3%",
        "Mục tiêu hôm nay: tỏ vẻ bận rộn",
        "Sắp cúi từn òi",
        "Thân ở văn phòng, tâm ở trên giường.",
    ]),
    (10, [
        "Cà phê đã vào, deadline chưa ra.",
        "Mở 14 cái tab cũng tính là làm việc.",
        "'Họp nhanh 5 phút' là truyện cổ tích.",
        "Máy em chạy bình thường mà anh?",
        "Đang nóng máy, như con Wave đời 2005.",
    ]),
    (25, [
        "Trưa nay ăn năng hối lỗi",
        "Bụng vừa gửi lời mời họp khẩn.",
        "Đang tập trung cao độ... nghĩ về cơm tấm.",
        "Xong 25% công việc, hết 100% năng lượng.",
        "Ai đặt trà sữa thì cho em ké với.",
    ]),
    (40, [
        "Căng da bụng, chùng da mắt.",
        "Chấm công HRS chưa ta...?",
        "Ngủ mà mở mắt thì gọi là thiền.",
        "Gần nửa đường rồi, quay đầu cũng không kịp.",
        "Cuộc họp này đáng lẽ là một cái email.",
    ]),
    (55, [
        "Đã qua nửa ngày, toán học đứng về phía bạn.",
        "Trà đá không giải quyết được bug, nhưng cứ uống đi.",
        "Đang chạy bằng cà phê và niềm tin.",
        "Sếp đi ngang! Alt+Tab!",
        "Đừng refactor giờ này. Xin đấy.",
    ]),
    (75, [
        "Đừng eye contact với sếp!",
        "Việc gấp giờ này là việc của ngày mai.",
        "Bắt đầu thì muộn, về thì sớm. Hoàn hảo.",
        "Nút 'Về nhà' đang tải...",
        "Hôm nay cố gắng, ngày mai cố gắng sau.",
    ]),
    (90, [
        "Bắt đầu nghi thức dọn balo trong im lặng.",
        "Trốn đi, sắp có người 'Ủa em...'",
        "Đừng mở tin nhắn Teams đó. Nó biết bạn sắp về.",
        "Deploy giờ này là mở đầu phim kinh dị.",
        "Giày đã mang, máy sắp gập, hồn đã về tới nhà.",
    ]),
]
OVERTIME_MESSAGES = [
    "Ủa chưa về nữa hả bà?",
    "Hết gói dùng thử công việc. Xin mời về.",
    "Công ty là nhà, we are family",
    "Về đi, cơm nguội rồi.",
    "Cái giường vừa đăng tin tìm người thân.",
]
DONE_MESSAGES = [
    "Tự do rồi! Đừng nghĩ tới ngày mai.",
    "Bạn đã sống sót. Miễn bình luận.",
    "Đã gỡ cài đặt chế độ làm việc.",
    "Giờ kẹt xe mới là công việc chính.",
]
WFH_MESSAGES = [
    "Trên sơ mi, dưới quần đùi.",
    "Đi làm mất 11 bước chân mà vẫn suýt trễ.",
    "Tủ lạnh không phải stakeholder. Đừng ghé nữa.",
    "Bạn đang tắt mic. Vậy cũng tốt.",
    "Dress code hôm nay: tắt camera.",
]
WAITING_MESSAGES = [
    "HRS nghĩ bạn chỉ là truyền thuyết.",
    "Chưa thấy check-in. Người hay ma vậy?",
    "Máy chấm công nhớ khuôn mặt bạn.",
    "Quên chấm công là quên tiền đó.",
]
OFF_MESSAGES = [
    "Hôm nay không có ca. Mở cái này làm gì?",
    "KPI hôm nay: nằm ngang.",
    "Không có việc gì làm. Hãy làm thật tốt.",
    "Gập máy lại, từ từ lùi ra xa.",
]
LEAVE_MESSAGES = [
    "Đang nghỉ phép! Không ai làm gì được bạn.",
    "Người dùng hiện ngoài vùng phủ sóng.",
    "Mất streak, nhưng đáng.",
]
BANNER_TITLES = {25: "Xong 25% rồi", 50: "Nửa đường rồi", 75: "Sắp xong rồi"}

# Checkout popups: (title, joke, button that marks you as checked out, button that only closes).
# {minutes} is the real number of minutes left.
SOON_POPUPS = [
    ("Sắp được thả òi", "Ai rủ họp giờ này là người xấu.", "Tui về rồi", "Trốn họp đây"),
    ("{minutes} phút cuối cùng", "Từ giờ tới lúc về, mình chỉ diễn thôi nha.", "Hạ màn, về rồi", "Diễn tiếp"),
    ("Alo alo", "Đi vệ sinh một vòng là vừa đẹp.", "Đi luôn rồi", "Đi liền"),
    ("Thông báo khẩn", "Đừng nhận thêm việc. Nhắc lại: ĐỪNG NHẬN THÊM VIỆC.", "Về rồi, khỏi giao", "Đã rõ!"),
]
LAST_POPUPS = [
    ("Dọn đồ đi bà", "Nhẹ tay thôi, kéo khoá to quá sếp nghe.", "Dọn xong, về rồi", "Kéo nhẹ nè"),
    ("Chuẩn bị cất cánh", "Quý khách vui lòng gập laptop và dựng thẳng lưng ghế.", "Đã cất cánh", "Đã thắt dây an toàn"),
    ("Giữ bình tĩnh", "Mặt nghiêm túc lên, đừng để lộ là đang vui.", "Về rồi, cười được rồi", "Mặt lạnh như tiền"),
    ("Chìa khoá, thẻ xe", "Ủa cất đâu giờ kiếm không ra rồi bà?", "Thấy rồi, về rồi", "Đang kiếm"),
]
TIME_UP_POPUPS = [
    ("Hết giờ!", "Bỏ chuột xuống, hai tay giơ lên, từ từ đi ra cửa.", "Đã ra tới cửa", "Cho xin 5 phút"),
    ("Được thả òi", "Chạy đi bà, đừng quay đầu lại.", "Chạy rồi", "Đang mang giày"),
    ("Ê khoan", "Chấm công chưa? Làm 9 tiếng mà quên chấm là đi chơi á.", "Chấm rồi nha", "Ấy chết, quên!"),
    ("Nhiệm vụ hệ thống", "Bạn đã sống sót qua 9 tiếng làm việc, mà có chắc là làm việc hong á.", "Hoàn thành, về rồi", "Hong chắc lắm"),
    ("Về nhà thôi", "Công ty không có trộm đâu, khỏi ở lại canh.", "Về rồi", "Canh thêm xíu"),
]
# (name, earliest, latest, give up, popups), in minutes left. Each shows once a day, at a random minute
# from earliest to latest. If the Mac slept through it, it still shows until "give up" minutes are left.
EARLY_POPUPS = [
    ("soon", 30, 20, 17, SOON_POPUPS),
    ("last", 15, 5, 1, LAST_POPUPS),
]

# (from this many working days, remark)
STREAK_REMARKS = [
    (0, "mới nghỉ về, tươi bất thường"),
    (5, "Chưa nghỉ 1 tuần rồi, ráng được"),
    (10, "Lâu rồi chưa đi đâu nhỉ?"),
    (20, "Đã thành nội thất văn phòng"),
    (40, "Số phép còn lại đã biến thành phép thuật"),
    (60, "Bộ...công ty làm đã lắm hả?"),
    (90, "làm ơn ra ngoài chạm cỏ"),
    (130, "trùm cuối chấm công"),
]

# (from this many working days, text color, number color, effect)
# "light,dark" color pairs only work on tiers without an effect.
# SwiftBar cannot mix exact colors or draw effects in text, so tiers with an effect are drawn as an image.
STREAK_STYLES = [
    (0, "#00d13b", "#00d13b", None),
    (11, "#0041c2,#4d8dff", "#0041c2,#4d8dff", None),
    (21, "#fa1414", "#fa1414", "flame"),
    (31, "#875692", "#875692", "glow"),
    (61, "#fec200", "#1067b4", "plain"),
]
STREAK_AWARD_FROM = 61
STREAK_AWARD = "nominated employee of the year"
STREAK_SWAP_HOURS = 2

# argv: output file, number, text, text color, number color, effect. Draws a 2x PNG with AppKit.
STREAK_SCRIPT = """
function run(argv) {
  ObjC.import("AppKit");
  var color = function (hex, alpha) {
    var part = function (at) { return parseInt(hex.substr(at, 2), 16) / 255; };
    return $.NSColor.colorWithSRGBRedGreenBlueAlpha(part(1), part(3), part(5), alpha);
  };
  var font = $.NSFont.boldSystemFontOfSize(13);
  var line = function (shadow) {
    var out = $.NSMutableAttributedString.alloc.init;
    [["\U0001f525 ", argv[3]], [argv[1] + " ", argv[4]], [argv[2], argv[3]]].forEach(function (part) {
      var piece = $.NSMutableAttributedString.alloc.init;
      piece.replaceCharactersInRangeWithString($.NSMakeRange(0, 0), part[0]);
      var all = $.NSMakeRange(0, piece.length);
      piece.addAttributeValueRange($.NSFontAttributeName, font, all);
      piece.addAttributeValueRange($.NSForegroundColorAttributeName, color(part[1], 1), all);
      if (shadow) piece.addAttributeValueRange($.NSShadowAttributeName, shadow, all);
      out.appendAttributedString(piece);
    });
    return out;
  };
  var shadow = function (hex, alpha, blur, rise) {
    var made = $.NSShadow.alloc.init;
    made.shadowColor = color(hex, alpha);
    made.shadowBlurRadius = blur;
    made.shadowOffset = $.NSMakeSize(0, rise);
    return made;
  };
  var layers = {
    flame: [["#ff5a00", 0.9, 6, 4], ["#ff8c00", 0.9, 4, 3], ["#ffd000", 0.9, 2, 1.5]],
    glow: [["#c77dff", 0.8, 7, 0], ["#f3e0ff", 1, 3, 0], ["#f3e0ff", 1, 2, 0]],
    plain: []
  }[argv[5]];
  var size = line(null).size;
  var side = argv[5] === "plain" ? 0 : 8, below = 7, height = 32, scale = 2;
  var width = Math.ceil(size.width) + side * 2;
  var rep = $.NSBitmapImageRep.alloc.initWithBitmapDataPlanesPixelsWidePixelsHighBitsPerSampleSamplesPerPixelHasAlphaIsPlanarColorSpaceNameBytesPerRowBitsPerPixel(
    null, width * scale, height * scale, 8, 4, true, false, $.NSCalibratedRGBColorSpace, 0, 0);
  rep = rep.bitmapImageRepByRetaggingWithColorSpace($.NSColorSpace.sRGBColorSpace);
  rep.size = $.NSMakeSize(width, height);
  $.NSGraphicsContext.saveGraphicsState;
  $.NSGraphicsContext.setCurrentContext($.NSGraphicsContext.graphicsContextWithBitmapImageRep(rep));
  var spot = $.NSMakePoint(side, below);
  layers.forEach(function (layer) { line(shadow.apply(null, layer)).drawAtPoint(spot); });
  line(null).drawAtPoint(spot);
  $.NSGraphicsContext.restoreGraphicsState;
  var png = rep.representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $.NSDictionary.dictionary);
  if (!png.writeToFileAtomically(argv[0], true)) throw new Error("could not write image");
}
"""

BANNER_SCRIPT = """
on run argv
  display notification (item 2 of argv) with title (item 1 of argv)
end run
"""

ALERT_SCRIPT = """
on run argv
  tell me to activate
  set answer to display dialog (item 2 of argv) with title (item 1 of argv) buttons {item 3 of argv, item 7 of argv} default button (item 7 of argv) giving up after (item 5 of argv) with icon caution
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
  var applications = function (body) {
    var dates = {}, key = '"applications":', at = -1;
    while ((at = body.indexOf(key, at + 1)) !== -1) {
      if (body[at + key.length] !== '{') continue;
      var apps = parseAt(body, at + key.length);
      var dateAt = body.lastIndexOf('"DATE":"', at);
      if (!apps || dateAt < 0) continue;
      var date = body.substr(dateAt + 8, 10);
      Object.keys(apps).forEach(function (name) {
        var value = apps[name];
        if (!value || typeof value !== 'object' || !Object.keys(value).length) return;
        dates[date] = dates[date] || [];
        if (dates[date].indexOf(name) < 0) dates[date].push(name);
      });
    }
    return dates;
  };
  var period = function (month, year) {
    var body = boardBody(month, year);
    if (body === null) return null;
    while (body.indexOf('&quot;') !== -1 || body.indexOf('&amp;') !== -1) body = decode(body);
    // Wi-Fi scans carry an HTML hint whose unescaped quotes break JSON parsing of that whole day.
    body = body.replace(/<elem name='hint' data-props='[^']*'>/g, '');
    return {records: shiftRecords(body), wfh: wfhDates(body), apps: applications(body), period: [year, month]};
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
  /*MAIN*/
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
        "apps": state.get("apps", {}),
        "history": state.get("history", {}),
        "history_on": state.get("history_on"),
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


def history_expression(today, year, month):
    helpers = PAGE_SCRIPT[:PAGE_SCRIPT.index("/*MAIN*/")]
    script = f"{helpers} return JSON.stringify(period({month}, {year}) || {{error: 'login'}}); }})()"
    return page_expression(today, script)


def page_expression(today, script=PAGE_SCRIPT):
    script = script.strip().replace("__TODAY__", today.isoformat()).replace("__PATH__", BOARD_PATH).replace("__PROFILE__", PROFILE_PATH).replace("__LEAVE__", LEAVE_PATH)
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


def classify(data, today):
    """Map each date up to today to "leave" or "work"; other days (weekends, holidays) are left out."""
    apps = data.get("apps") or {}
    wfh = set(data.get("wfh") or [])
    days = {date: "work" for date in wfh}
    for record in data.get("records") or []:
        date = record["DATE"]
        scanned = record.get("CHECKIN") or record.get("CHECKOUT")
        names = set(apps.get(date, []))
        if "holiday" in names and not scanned:
            continue
        explained = record.get("IS_MANUAL_DATE") or issue_reason(record) or names - NOT_REQUESTS or date in wfh
        if date == today.isoformat():
            if scanned:
                days[date] = "work"
        else:
            days[date] = "work" if scanned or explained else "leave"
    for date, names in apps.items():
        if any(LEAVE_KEYS.search(name) for name in names):
            days[date] = "leave"
    return {date: kind for date, kind in days.items() if date <= today.isoformat()}


def read_history(tools, payload, today):
    """Walk back one pay period at a time until a leave day turns up. None if HRS stops answering."""
    days = {}
    year, month = payload["period"]
    found = classify(payload, today)
    for _ in range(HISTORY_PERIODS):
        if "leave" in found.values():
            break
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
        answers = [json.loads(value) for value in tools.evaluate_pages(history_expression(today, year, month))]
        data = next((answer for answer in answers if "records" in answer), None)
        if data is None:
            return None
        if not data["records"] and not data["apps"]:
            break
        found = classify(data, today)
        days.update(found)
    return days


def streak(state, today):
    """Working days since the last leave day, and that day's date (None if none was found)."""
    days = {**state.get("history", {}), **classify(state, today)}
    count = 0
    for date in sorted(days, reverse=True):
        if days[date] == "leave":
            return count, date
        count += 1
    return count, None


def on_leave(state, today):
    return streak(state, today)[1] == today.isoformat()


def read_period(today, headless, want_history=False):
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
        if want_history and "records" in payload:
            try:
                payload["history"] = read_history(tools, payload, today)
            except (OSError, ValueError):
                pass
    except (OSError, ValueError):
        payload = {"error": "chrome_error" if headless else "login"}
    finally:
        stop_chrome(chrome, tools)
    return payload


def refresh(state, now, headless, force_history=False):
    want_history = force_history or state.get("history_on") != now.date().isoformat()
    payload = read_period(now.date(), headless, want_history)
    if payload is None:
        return
    state["tried_at"] = stamp(now)
    state["error"] = payload.get("error")
    if "records" in payload:
        state["records"] = payload["records"]
        state["wfh"] = payload.get("wfh", [])
        state["leave"] = payload.get("leave")
        state["apps"] = payload.get("apps", {})
        if payload.get("history") is not None:
            state["history"] = payload["history"]
            state["history_on"] = now.date().isoformat()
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
    if day.checked_out:
        return []
    if now < day.target:
        return early_popup(day, now, sent)
    last_repeat = parse_time(state.get("last_repeat"))
    if "at" in sent and last_repeat and now - last_repeat < REPEAT_EVERY:
        return []
    if "at" not in sent:
        sent.append("at")
    state["last_repeat"] = stamp(now)
    return [time_up_popup(day, now)]


def popup_minute(day, name, earliest, latest):
    """The minute picked for today: random between days, stable between the plugin's runs.

    Starts one above latest because SwiftBar's refresh can come a few seconds late.
    """
    return random.Random(f"{day.checkin} {name}").randint(latest + 1, earliest)


def early_popup(day, now, sent):
    minutes = int((day.target - now).total_seconds() // 60)
    for name, earliest, latest, give_up, popups in EARLY_POPUPS:
        if name in sent or not give_up <= minutes <= popup_minute(day, name, earliest, latest):
            continue
        sent.append(name)
        title, joke, leave, close = random.choice(popups)
        body = f"{joke}\n\nCòn {span(day.target - now)}, {clock(day.target)} được về"
        return [(title.format(minutes=minutes), body, leave, "--done", close)]
    return []


def time_up_popup(day, now):
    """Goes through the jokes in a daily order, so repeats differ until all have been shown."""
    order = random.Random(str(day.checkin)).sample(TIME_UP_POPUPS, len(TIME_UP_POPUPS))
    over = now - day.target
    title, joke, leave, close = order[int(over / REPEAT_EVERY) % len(order)]
    late = f", lố {span(over)}" if over >= dt.timedelta(minutes=1) else ""
    return title, f"{joke}\n\nĐủ 9h lúc {clock(day.target)}{late}", leave, "--done", close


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


def notify(title, body, button, action, close="OK"):
    detach(["afplay", ALERT_SOUND])
    detach(["osascript", "-e", ALERT_SCRIPT, title, body, button, action, str(ALERT_SECONDS), PLUGIN_PATH, close])


def progress(day, now):
    return (now - day.checkin) / WORK_SPAN * 100


def day_messages(percent):
    return [messages for start, messages in DAY_MESSAGES if percent >= start or start == 0][-1]


def message_pool(day, now, state):
    if on_leave(state, now.date()) and not (day and day.checkin):
        return LEAVE_MESSAGES
    if not day:
        return OFF_MESSAGES
    if day.home_day:
        return WFH_MESSAGES
    if not day.checkin:
        return WAITING_MESSAGES
    if day.checked_out:
        return DONE_MESSAGES
    if now >= day.target:
        return OVERTIME_MESSAGES
    return day_messages(progress(day, now))


def daily_message(day, now, state):
    """A joke that changes every MESSAGE_EVERY, without repeating until its pool runs out."""
    pool = list(message_pool(day, now, state))
    random.Random(f"{now.date()} {pool[0]}").shuffle(pool)
    minutes = now.hour * 60 + now.minute
    return pool[minutes // int(MESSAGE_EVERY.total_seconds() // 60) % len(pool)]


def progress_banner(day, now, state):
    """Title and joke for a newly passed milestone; milestones missed while asleep are skipped."""
    if state["muted"] or not day or not day.checkin or day.checked_out or now >= day.target:
        return None
    reached = [mark for mark in BANNER_MARKS if progress(day, now) >= mark]
    if not reached or f"mark{reached[-1]}" in state["sent"]:
        return None
    state["sent"] += [f"mark{mark}" for mark in reached if f"mark{mark}" not in state["sent"]]
    return f"{BANNER_TITLES[reached[-1]]}, về lúc {clock(day.target)}", daily_message(day, now, state)


def streak_style(count):
    return [style[1:] for style in STREAK_STYLES if count >= style[0]][-1]


def streak_text(count, now):
    """From STREAK_AWARD_FROM days on, the wording alternates every STREAK_SWAP_HOURS."""
    if count >= STREAK_AWARD_FROM and now.hour // STREAK_SWAP_HOURS % 2:
        return STREAK_AWARD
    return f"working {'day' if count == 1 else 'days'} without leave"


def streak_image(number, text, color, number_color, effect):
    """Base64 PNG of the streak line, drawn once per look and then reused. None if drawing fails."""
    look = [number, text, color, number_color, effect]
    key = hashlib.sha256(json.dumps([STREAK_SCRIPT, *look]).encode()).hexdigest()[:16]
    target = DATA_DIR / f"streak-{key}.png"
    try:
        if not target.exists():
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            for old in DATA_DIR.glob("streak-*.png"):
                old.unlink(missing_ok=True)
            command = ["osascript", "-l", "JavaScript", "-e", STREAK_SCRIPT, str(target), *look]
            subprocess.run(command, capture_output=True, timeout=10, check=True)
        return base64.b64encode(target.read_bytes()).decode()
    except (OSError, subprocess.SubprocessError):
        return None


def streak_title(count, last, now):
    number = f"{count}{'' if last else '+'}"
    text = streak_text(count, now)
    color, number_color, effect = streak_style(count)
    image = streak_image(number, text, color, number_color, effect) if effect else None
    if image:
        return item("", image=image)
    return item(f"\U0001f525 {number} {text}", color=color)


def streak_lines(state, now):
    today = now.date()
    if not state.get("history_on"):
        return [item("\U0001f525 Sync with HRS to count your streak", color=C_DIM)]
    count, last = streak(state, today)
    if last == today.isoformat():
        return [item("\U0001f525 0, enjoy your leave", color=streak_style(0)[0])]
    remark = [text for start, text in STREAK_REMARKS if count >= start][-1]
    since = f"Last leave: {dt.date.fromisoformat(last).strftime('%a %d/%m/%Y')}" if last else f"No leave found in the last {HISTORY_PERIODS} pay periods"
    return [streak_title(count, last, now), item(f"--{since}"), item(f"--Status: {remark}")]


def explain_streak(state, today):
    apps = {**state.get("apps", {})}
    for date, kind in sorted({**state.get("history", {}), **classify(state, today)}.items()):
        print(date, kind, ", ".join(apps.get(date, [])))
    print("streak, last leave:", streak(state, today))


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
    if not needs_login(state):
        lines.append(item(daily_message(day, now, state), sfimage="quote.bubble", size=12))
    if state["error"] and not needs_login(state):
        lines.append(item(ERROR_HINTS.get(state["error"], state["error"]), sfimage="wifi.exclamationmark", color=C_BAD))
    lines.append("---")
    if day and day.checkin:
        lines.append(day_meter(day, now))
    lines += [*streak_lines(state, now), *quota_lines(state, now.date()), "---", *detail_lines(day, state), "---", *action_lines(day, state)]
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
        if target.exists():
            # Kept outside the plugin folder: SwiftBar runs every file in there.
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            backup = DATA_DIR / f"{PLUGIN_NAME}.{dt.datetime.now():%Y%m%d-%H%M%S}.bak"
            shutil.copy2(target, backup)
            print(f"Previous plugin saved to {backup}")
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
        refresh(state, now, headless=True, force_history=True)
        if state["error"]:
            refresh(state, now, headless=False, force_history=True)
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
    if "--explain-streak" in args:
        explain_streak(state, now.date())
        return
    if args:
        run_action(args, state, now)
        return
    if is_stale(state, today_view(state, now.date()), now):
        refresh(state, now, headless=True)
    day = today_view(state, now.date())
    for alert in due_alerts(day, now, state):
        notify(*alert)
    banner = progress_banner(day, now, state)
    if banner:
        detach(["osascript", "-e", BANNER_SCRIPT, *banner])
    save_state(state)
    print("\n".join(render(day, now, state)))


if __name__ == "__main__":
    main(sys.argv[1:])
