"""
Pico 2W ADS-B viewer  (MicroPython)

Needs lcd_display.py (your display/button driver) on the same Pico.
Data: adsb.fi open data API (positions) + adsbdb.com (type, owner, route).

Controls
  LEFT / RIGHT : switch view  (Radar -> List -> Detail)
  UP / DOWN    : select aircraft
  MIDDLE       : refresh now
  A            : cycle radar zoom range
  B            : (radar) toggle side panel: flight data <-> database info
"""
import gc
import math
import time
import network
import _thread
import framebuf
from lcd_display import LCD_1inch14
from config import SSID, PASSWORD, LAT, LON, RANGES_NM, REFRESH_MS, ADSB_URL, ADSBDB_URL

try:
    import requests
except ImportError:
    import urequests as requests



def rgb(r, g, b):
    c = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
    return ((c & 0xFF) << 8) | (c >> 8)


BLACK = 0x0000
WHITE = 0xFFFF
GREY = rgb(110, 110, 110)
DKGREY = rgb(45, 45, 45)
GREEN = rgb(60, 255, 90)
DKGREEN = rgb(0, 90, 30)
CYAN = rgb(60, 220, 255)
YELLOW = rgb(255, 230, 40)
ORANGE = rgb(255, 150, 30)
RED = rgb(255, 40, 40)

VIEW_RADAR, VIEW_LIST, VIEW_DETAIL = 0, 1, 2
VIEW_NAMES = ("RADAR", "LIST", "DETAIL")

lcd = LCD_1inch14()
W, H = lcd.width, lcd.height


def text(s, x, y, color=WHITE):
    lcd.text(s, x, y, color)


def big_text(s, x, y, color, scale=2):
    w = len(s) * 8
    fb = framebuf.FrameBuffer(bytearray(w), w, 8, framebuf.MONO_HLSB)
    fb.text(s, 0, 0, 1)
    for yy in range(8):
        for xx in range(w):
            if fb.pixel(xx, yy):
                lcd.fill_rect(x + xx * scale, y + yy * scale, scale, scale, color)


def screen_msg(lines, color=WHITE):
    lcd.fill(BLACK)
    y = 30
    for ln in lines:
        text(ln[:29], 4, y, color)
        y += 14
    lcd.show()


def fmt_alt(ac):
    if ac["gnd"]:
        return "GND"
    a = ac["alt"]
    if a is None:
        return "---"
    if a >= 18000:
        return "FL%03d" % (a // 100)
    return "%d" % a


def is_emergency(ac):
    return ac["sq"] in ("7500", "7600", "7700")


def ac_color(ac):
    if is_emergency(ac):
        return RED
    if ac["gnd"]:
        return GREY
    return GREEN


wlan = network.WLAN(network.STA_IF)


def wifi_connect(timeout_s=25):
    wlan.active(True)
    if wlan.isconnected():
        return True
    wlan.connect(SSID, PASSWORD)
    t0 = time.ticks_ms()
    dots = 0
    while not wlan.isconnected():
        if time.ticks_diff(time.ticks_ms(), t0) > timeout_s * 1000:
            return False
        dots = (dots + 1) % 4
        screen_msg(["Connecting to WiFi", SSID, "." * (dots + 1)], CYAN)
        time.sleep_ms(500)
    return True


def fetch(radius_nm):
    url = ADSB_URL.format(lat=LAT, lon=LON, r=radius_nm)
    gc.collect()
    r = requests.get(url, headers={"User-Agent": "pico2w-adsb-viewer"})
    try:
        if r.status_code != 200:
            raise OSError("HTTP %d" % r.status_code)
        data = r.json()
    finally:
        r.close()

    raw = data.get("ac")
    if raw is None:
        raw = data.get("aircraft", [])

    k = 60.0
    kx = math.cos(math.radians(LAT)) * k
    out = []
    for a in raw:
        la = a.get("lat")
        lo = a.get("lon")
        if la is None or lo is None:
            continue
        dx = (lo - LON) * kx
        dy = (la - LAT) * k
        dist = math.sqrt(dx * dx + dy * dy)
        if dist > radius_nm:
            continue
        alt = a.get("alt_baro")
        gnd = alt == "ground"
        if gnd or not isinstance(alt, (int, float)):
            alt = a.get("alt_geom") if not gnd else 0
            if not isinstance(alt, (int, float)):
                alt = None
        hexid = a.get("hex", "??????")
        out.append({
            "hex": hexid,
            "cs": (a.get("flight") or "").strip() or hexid.upper(),
            "reg": a.get("r") or "",
            "type": a.get("t") or "",
            "alt": int(alt) if alt is not None else None,
            "gnd": gnd,
            "gs": a.get("gs"),
            "trk": a.get("track"),
            "vs": a.get("baro_rate"),
            "sq": a.get("squawk") or "",
            "lat": la, "lon": lo,
            "dx": dx, "dy": dy,
            "dist": dist,
            "brg": math.degrees(math.atan2(dx, dy)) % 360,
        })
    del data, raw
    gc.collect()
    out.sort(key=lambda z: z["dist"])
    return out


INFO = {}


def get_info(ac):
    return INFO.get(ac["hex"]) or {}


def lookup(ac):
    url = ADSBDB_URL.format(hex=ac["hex"])
    if ac["cs"] != ac["hex"].upper():
        url += "?callsign=" + ac["cs"]
    gc.collect()
    r = requests.get(url, headers={"User-Agent": "pico2w-adsb-viewer"})
    try:
        if r.status_code == 404:
            return {}
        if r.status_code != 200:
            raise OSError("HTTP %d" % r.status_code)
        data = r.json()
    finally:
        r.close()

    resp = data.get("response")
    info = {}
    if isinstance(resp, dict):
        a = resp.get("aircraft") or {}
        info["name"] = ((a.get("manufacturer") or "") + " " + (a.get("type") or "")).strip()
        info["icao"] = a.get("icao_type") or ""
        info["reg"] = a.get("registration") or ""
        info["owner"] = a.get("registered_owner") or ""
        info["country"] = a.get("registered_owner_country_name") or ""
        fr = resp.get("flightroute") or {}
        o = fr.get("origin") or {}
        d = fr.get("destination") or {}
        info["orig"] = o.get("iata_code") or o.get("icao_code") or ""
        info["dest"] = d.get("iata_code") or d.get("icao_code") or ""
        info["orig_city"] = o.get("municipality") or o.get("name") or ""
        info["dest_city"] = d.get("municipality") or d.get("name") or ""
        info["airline"] = (fr.get("airline") or {}).get("name") or ""
    del data
    return info


def wrap(s, n, maxlines):
    lines = []
    cur = ""
    for w in s.split(" "):
        if not w:
            continue
        if len(cur) + len(w) + (1 if cur else 0) <= n:
            cur = (cur + " " + w) if cur else w
        else:
            if cur:
                lines.append(cur)
            cur = w[:n]
    if cur:
        lines.append(cur)
    return lines[:maxlines]


def draw_db_panel(x, ac):
    if not ac:
        text("No aircraft", x, 40, GREY)
        return
    text(ac["cs"][:12], x, 20, YELLOW)
    if ac["hex"] not in INFO:
        text("Loading...", x, 36, GREY)
        return
    info = get_info(ac)
    if not info:
        text("Not in", x, 36, GREY)
        text("database", x, 46, GREY)
        return
    y = 32
    for ln in wrap(info.get("name") or "-", 12, 2):
        text(ln, x, y, WHITE)
        y += 10
    text(info.get("reg") or "-", x, y, CYAN)
    y += 10
    for ln in wrap(info.get("owner") or info.get("airline") or "-", 12, 2):
        text(ln, x, y, WHITE)
        y += 10
    if info.get("country"):
        text(info["country"][:12], x, y, GREY)
        y += 10
    if info.get("orig") and info.get("dest"):
        text("%s>%s" % (info["orig"], info["dest"]), x, y, CYAN)
        y += 10
        text(info.get("orig_city", "")[:12], x, y, GREY)
        y += 10
        text(info.get("dest_city", "")[:12], x, y, GREY)


def draw_radar(state):
    cx, cy, R = 68, 70, 60
    rng = RANGES_NM[state["zoom"]]
    lcd.fill(BLACK)

    lcd.ellipse(cx, cy, R, R, DKGREEN)
    lcd.ellipse(cx, cy, R // 2, R // 2, DKGREEN)
    lcd.hline(cx - R, cy, 2 * R + 1, DKGREEN)
    lcd.vline(cx, cy - R, 2 * R + 1, DKGREEN)
    text("N", cx - 3, 2, DKGREEN)
    lcd.rect(cx - 1, cy - 1, 3, 3, CYAN)

    sel = state["sel_hex"]
    for ac in state["aircraft"]:
        if ac["dist"] > rng:
            continue
        px = int(cx + ac["dx"] / rng * R)
        py = int(cy - ac["dy"] / rng * R)
        col = ac_color(ac)
        lcd.fill_rect(px - 1, py - 1, 3, 3, col)
        if ac["trk"] is not None and not ac["gnd"]:
            t = math.radians(ac["trk"])
            lcd.line(px, py, int(px + 7 * math.sin(t)), int(py - 7 * math.cos(t)), col)
        if ac["hex"] == sel:
            lcd.rect(px - 4, py - 4, 9, 9, YELLOW)

    x = 138
    lcd.vline(x - 4, 0, H, DKGREY)
    text("%dnm" % rng, x, 2, CYAN)
    text("n=%d" % len(state["aircraft"]), x + 48, 2, GREY)

    ac = state["selected"]
    if state["panel"] == 1:
        draw_db_panel(x, ac)
    elif ac:
        info = get_info(ac)
        t = info.get("icao") or ac["type"] or "-"
        reg = info.get("reg") or ac["reg"]
        text(ac["cs"][:12], x, 20, YELLOW)
        text(t[:4] + " " + reg[:7], x, 32, WHITE)
        text("Alt " + fmt_alt(ac), x, 46, WHITE)
        text("Spd %s" % (int(ac["gs"]) if ac["gs"] is not None else "--"), x, 58, WHITE)
        text("Hdg %s" % (int(ac["trk"]) if ac["trk"] is not None else "---"), x, 70, WHITE)
        text("Dst %.1f" % ac["dist"], x, 82, WHITE)
        text("Brg %03d" % ac["brg"], x, 94, WHITE)
        if is_emergency(ac):
            text("SQK " + ac["sq"], x, 106, RED)
        elif info.get("orig") and info.get("dest"):
            text("%s>%s" % (info["orig"], info["dest"]), x, 106, CYAN)
    else:
        text("No aircraft", x, 40, GREY)

    text(state["status"][:12], x, 122, state["status_col"])


def draw_list(state):
    lcd.fill(BLACK)
    text("%-8s %-4s %-5s %3s %4s" % ("CALLSIGN", "TYPE", "ALT", "GS", "NM"), 12, 2, CYAN)
    lcd.hline(0, 11, W, DKGREY)
    acs = state["aircraft"]
    rows = 12
    idx = state["sel_idx"]
    top = max(0, min(idx - rows // 2, len(acs) - rows))
    y = 14
    for i in range(top, min(top + rows, len(acs))):
        ac = acs[i]
        col = ac_color(ac)
        if i == idx:
            lcd.fill_rect(0, y - 1, W, 10, DKGREY)
            text(">", 0, y, YELLOW)
        t = get_info(ac).get("icao") or ac["type"] or "-"
        gs = "%3d" % int(ac["gs"]) if ac["gs"] is not None else " --"
        line = "%-8s %-4s %-5s %s %4.1f" % (ac["cs"][:8], t[:4], fmt_alt(ac), gs, ac["dist"])
        text(line, 12, y, col)
        y += 10
    if not acs:
        text("No aircraft in range", 12, 50, GREY)
    text(state["status"][:6], W - 50, H - 9, state["status_col"])


def draw_detail(state):
    lcd.fill(BLACK)
    ac = state["selected"]
    if not ac:
        text("No aircraft selected", 12, 50, GREY)
        return
    big_text(ac["cs"][:12], 4, 3, RED if is_emergency(ac) else YELLOW, 2)
    lcd.hline(0, 22, W, DKGREY)

    pending = ac["hex"] not in INFO
    info = get_info(ac)
    dash = "..." if pending else "-"

    name = info.get("name") or ac["type"] or dash
    code = (info.get("icao") or ac["type"] or "-") + "  " + (info.get("reg") or ac["reg"] or "-")
    owner = info.get("owner") or info.get("airline") or dash
    if info.get("orig") and info.get("dest"):
        route = "%s > %s" % (info["orig"], info["dest"])
        cities = "%s > %s" % (info.get("orig_city", ""), info.get("dest_city", ""))
    else:
        route = dash
        cities = ""
    vs = ac["vs"]
    alt = fmt_alt(ac) + ("  %+d fpm" % vs if isinstance(vs, (int, float)) else "")
    spd = "%s kt  hdg %s" % (int(ac["gs"]) if ac["gs"] is not None else "--",
                             int(ac["trk"]) if ac["trk"] is not None else "---")
    rows = [
        ("Type", name, WHITE),
        ("Code", code, WHITE),
        ("Oper", owner, WHITE),
        ("Rte ", route, CYAN),
        ("    ", cities, GREY),
        ("Alt ", alt, WHITE),
        ("Spd ", spd, WHITE),
        ("Dist", "%.1f nm  brg %03d" % (ac["dist"], ac["brg"]), WHITE),
        ("Sqk ", "%s  hex %s" % (ac["sq"] or "----", ac["hex"].upper()),
         RED if is_emergency(ac) else WHITE),
    ]
    y = 26
    for label, val, col in rows:
        text(label, 4, y, GREY)
        text(val[:24], 44, y, col)
        y += 11
    text(state["status"][:6], W - 50, H - 9, state["status_col"])


state = {
    "aircraft": [],
    "sel_hex": None,
    "sel_idx": 0,
    "selected": None,
    "zoom": len(RANGES_NM) - 1,
    "view": VIEW_RADAR,
    "panel": 0,
    "status": "",
    "status_col": GREY,
}


def reselect():
    acs = state["aircraft"]
    if not acs:
        state["sel_idx"], state["selected"], state["sel_hex"] = 0, None, None
        return
    for i, ac in enumerate(acs):
        if ac["hex"] == state["sel_hex"]:
            state["sel_idx"] = i
            state["selected"] = ac
            return
    state["sel_idx"] = 0
    state["selected"] = acs[0]
    state["sel_hex"] = acs[0]["hex"]


def move_sel(d):
    acs = state["aircraft"]
    if not acs:
        return
    i = max(0, min(len(acs) - 1, state["sel_idx"] + d))
    state["sel_idx"] = i
    state["selected"] = acs[i]
    state["sel_hex"] = acs[i]["hex"]


def render():
    v = state["view"]
    if v == VIEW_RADAR:
        draw_radar(state)
    elif v == VIEW_LIST:
        draw_list(state)
    else:
        draw_detail(state)
    lcd.show()


net = {
    "radius": RANGES_NM[state["zoom"]],
    "fetch_now": True,
    "lookup_req": None,
    "aircraft": [],
    "rev": 0,
    "status": "Starting",
    "status_col": YELLOW,
}


def net_set(status, col):
    net["status"] = status
    net["status_col"] = col


def wifi_reconnect(timeout_s=15):
    wlan.active(True)
    if wlan.isconnected():
        return True
    net_set("WiFi", YELLOW)
    try:
        wlan.connect(SSID, PASSWORD)
    except Exception:
        return False
    t0 = time.ticks_ms()
    while not wlan.isconnected():
        if time.ticks_diff(time.ticks_ms(), t0) > timeout_s * 1000:
            return False
        time.sleep_ms(250)
    return True


def net_error(e, failed_key=None, failed=None):
    if isinstance(e, MemoryError):
        gc.collect()
        net_set("No RAM", RED)
    else:
        print("net error:", e)
        net_set(str(e)[:12], RED)
    if failed is not None:
        failed[failed_key] = time.ticks_ms()


def net_worker():
    failed = {}
    last_fetch = time.ticks_add(time.ticks_ms(), -REFRESH_MS)
    while True:
        now = time.ticks_ms()

        ac = net["lookup_req"]
        if ac is not None:
            net["lookup_req"] = None
            hx = ac["hex"]
            fa = failed.get(hx)
            if hx not in INFO and (fa is None or time.ticks_diff(now, fa) > 30000):
                try:
                    if not wifi_reconnect():
                        raise OSError("No WiFi")
                    net_set("Lookup", YELLOW)
                    if len(INFO) > 80:
                        INFO.clear()
                    INFO[hx] = lookup(ac)
                    failed.pop(hx, None)
                    net_set("adsb.fi", GREEN)
                except Exception as e:
                    net_error(e, hx, failed)

        if net["fetch_now"] or time.ticks_diff(now, last_fetch) >= REFRESH_MS:
            net["fetch_now"] = False
            net_set("Updating", YELLOW)
            try:
                if not wifi_reconnect():
                    raise OSError("No WiFi")
                acs = fetch(net["radius"])
                net["aircraft"] = acs
                net["rev"] += 1
                net_set("adsb.fi", GREEN)
            except Exception as e:
                net_error(e)
            last_fetch = time.ticks_ms()

        time.sleep_ms(100)


def main():
    if not wifi_connect():
        screen_msg(["WiFi failed", "Check SSID/PASSWORD", "in config.py"], RED)
        time.sleep(3)

    _thread.stack_size(16 * 1024)
    _thread.start_new_thread(net_worker, ())

    prev = {}
    held = {}
    seen_rev = 0
    last_status = None
    last_sel = None
    sel_time = time.ticks_ms()
    dirty = True

    while True:
        now = time.ticks_ms()

        btn = lcd.read_buttons()
        for name, down in btn.items():
            was = prev.get(name, False)
            fire = down and not was
            if fire:
                held[name] = time.ticks_add(now, 350)
            elif down and was and name in ("UP", "DOWN") \
                    and time.ticks_diff(now, held[name]) > 0:
                fire = True
                held[name] = time.ticks_add(now, 110)
            prev[name] = down
            if not fire:
                continue

            dirty = True
            if name == "UP":
                move_sel(-1)
            elif name == "DOWN":
                move_sel(1)
            elif name == "LEFT":
                state["view"] = (state["view"] - 1) % 3
            elif name == "RIGHT":
                state["view"] = (state["view"] + 1) % 3
            elif name == "A":
                state["zoom"] = (state["zoom"] + 1) % len(RANGES_NM)
                net["radius"] = RANGES_NM[state["zoom"]]
                net["fetch_now"] = True
            elif name == "B" and state["view"] == VIEW_RADAR:
                state["panel"] = 1 - state["panel"]
            elif name == "MIDDLE":
                net["fetch_now"] = True

        if net["rev"] != seen_rev:
            seen_rev = net["rev"]
            state["aircraft"] = net["aircraft"]
            reselect()
            dirty = True

        st = (net["status"], net["status_col"])
        if st != last_status:
            last_status = st
            state["status"], state["status_col"] = st
            dirty = True

        sh = state["sel_hex"]
        if sh != last_sel:
            last_sel = sh
            sel_time = now
        ac = state["selected"]
        if ac and sh not in INFO and net["lookup_req"] is None \
                and time.ticks_diff(now, sel_time) > 600:
            net["lookup_req"] = ac

        if dirty:
            render()
            dirty = False
        time.sleep_ms(20)


main()
