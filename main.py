# main.py - 水門管理システム メインプログラム
# Raspberry Pi Pico W / MicroPython

import network
import socket
import utime
import json
import config
from machine import RTC
from gate import GateController, MODE_JP

gate = GateController()
server_ip = "192.168.4.1"
ZONES_FILE = "zones.json"

# =============================================================================
# 運転時間帯 永続化
# =============================================================================

def load_zones():
    try:
        with open(ZONES_FILE) as f:
            data = json.load(f)
        if isinstance(data, list) and len(data) == 24:
            return data
    except Exception:
        pass
    # zones.json がなければ config.py のデフォルトを使用
    hours = [False] * 24
    for s, e in config.OPERATION_ZONES:
        for h in range(s, e + 1):
            hours[h] = True
    return hours


def save_zones(hours):
    try:
        with open(ZONES_FILE, "w") as f:
            json.dump(hours, f)
    except Exception as e:
        print("zones save error:", e)


gate.zone_hours = load_zones()

# =============================================================================
# WiFi / AP
# =============================================================================

def connect_wifi():
    global server_ip
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    wlan.connect(config.WIFI_SSID, config.WIFI_PASSWORD)

    for _ in range(20):
        if wlan.status() >= 3:
            break
        utime.sleep(1)

    if wlan.status() == 3:
        server_ip = wlan.ifconfig()[0]
        print("WiFi接続成功 IP:", server_ip)
        return True

    print("WiFi接続失敗 → APモードへ")
    wlan.active(False)
    return False


def start_ap():
    global server_ip
    ap = network.WLAN(network.AP_IF)
    ap.active(False)
    ap.config(ssid=config.AP_SSID, password=config.AP_PASSWORD)
    ap.active(True)

    while not ap.active():
        utime.sleep_ms(100)

    utime.sleep_ms(500)  # AP が完全に起動するまで待機
    server_ip = ap.ifconfig()[0]
    print("APモード SSID:{} IP:{}".format(config.AP_SSID, server_ip))


def sync_ntp():
    try:
        import ntptime
        ntptime.host = config.NTP_SERVER
        ntptime.settime()  # UTC を RTC にセット
        # UTC → JST に変換して RTC を上書き (以降 utime.localtime() が JST を返す)
        t = utime.localtime(utime.time() + config.TIMEZONE_OFFSET * 3600)
        RTC().datetime((t[0], t[1], t[2], t[6], t[3], t[4], t[5], 0))
        print("NTP同期完了")
        return True
    except Exception as e:
        print("NTP同期失敗:", e)
        return False

def set_rtc_time(t_str):
    # t_str: "YYYY-MM-DDTHH:MM" (JST) → そのまま RTC に保存
    try:
        date, tp = t_str.split("T")
        y, mo, d = [int(x) for x in date.split("-")]
        h, mi   = [int(x) for x in tp.split(":")]
        RTC().datetime((y, mo, d, 0, h, mi, 0, 0))
        return True
    except Exception as e:
        print("時刻設定エラー:", e)
        return False

# =============================================================================
# 時刻ユーティリティ
# =============================================================================

def jst():
    t = utime.localtime()  # RTC が JST を保持しているので変換不要
    return t[0], t[1], t[2], t[3], t[4], t[5]


def time_str():
    y, mo, d, h, mi, s = jst()
    return "{}-{:02d}-{:02d} {:02d}:{:02d}:{:02d}".format(y, mo, d, h, mi, s)


def zone_str():
    _, _, _, h, _, _ = jst()
    if gate.zone_hours[h]:
        return "{}時 運転中".format(h)
    return "運転時間外"

# =============================================================================
# HTML生成
# =============================================================================

def build_zone_buttons(zone_hours):
    parts = []
    for h in range(24):
        cls = "zon" if zone_hours[h] else "zoff"
        parts.append(
            "<button class='zh {}' data-h='{}' onclick='ztog(this)'>{:02d}</button>".format(
                cls, h, h))
    return "".join(parts)


def build_html(st, zone_hours):
    g  = st["gate"]
    m  = MODE_JP.get(st["mode"], st["mode"])
    w  = "あり" if st["water"] else "なし"
    s1 = "ON" if st["s1"] else "OFF"
    s2 = "ON" if st["s2"] else "OFF"
    mo = "動作中" if st["motor"] else "停止"
    logs = "<br>".join(st["log"]) if st["log"] else "—"

    wc = "#c0392b" if st["water"] else "#27ae60"
    gc = {"開": "#238636", "開中": "#d29922", "閉": "#da3633", "閉中": "#d29922"
          }.get(g, "#6e7681")

    html = (
        "<!DOCTYPE html><html lang='ja'><head>"
        "<meta charset='UTF-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>水門管理</title>"
        "<style>"
        "*{box-sizing:border-box;margin:0;padding:0}"
        "body{font-family:sans-serif;background:#0d1117;color:#e6edf3;padding:12px}"
        "h1{text-align:center;color:#58a6ff;font-size:1.3em;margin:8px 0}"
        ".sub{text-align:center;color:#8b949e;font-size:.78em;margin-bottom:14px}"
        ".card{background:#161b22;border:1px solid #30363d;border-radius:10px;"
        "padding:12px;margin-bottom:10px}"
        ".card h2{color:#58a6ff;font-size:.85em;margin-bottom:8px}"
        ".row{display:flex;justify-content:space-between;padding:5px 0;"
        "border-bottom:1px solid #21262d;font-size:.88em}"
        ".row:last-child{border:none}"
        ".tag{padding:2px 9px;border-radius:12px;font-size:.82em;font-weight:bold}"
        ".btn{display:block;width:100%;padding:14px;margin:6px 0;border:none;"
        "border-radius:8px;font-size:1em;font-weight:bold;cursor:pointer;"
        "color:#fff;-webkit-tap-highlight-color:transparent;"
        "transition:transform .12s,filter .12s,box-shadow .12s;"
        "box-shadow:0 4px 6px rgba(0,0,0,.4)}"
        ".btn:active{transform:scale(.95);filter:brightness(.75);"
        "box-shadow:0 1px 3px rgba(0,0,0,.4)}"
        ".o{background:#238636}.c{background:#da3633}"
        ".a{background:#1f6feb}.s{background:#9e6a03}"
        ".log{font-size:.72em;color:#8b949e;line-height:1.7}"
        ".ip{text-align:center;color:#3d444d;font-size:.7em;margin-top:12px}"
        ".dt{width:100%;padding:10px;background:#0d1117;color:#e6edf3;"
        "border:1px solid #30363d;border-radius:8px;font-size:.9em;margin-bottom:8px}"
        ".t{background:#6e40c9}"
        ".zhgrid{display:grid;grid-template-columns:repeat(6,1fr);gap:4px;margin-bottom:8px}"
        ".zh{padding:9px 0;border:none;border-radius:6px;font-size:.85em;"
        "font-weight:bold;cursor:pointer;color:#fff;width:100%}"
        ".zon{background:#238636}.zoff{background:#21262d;color:#6e7681}"
        "</style>"
        "<script>"
        "var zmod=false;"
        "function cmd(c){"
        "var x=new XMLHttpRequest();"
        "x.open('GET','/api/'+c);"
        "x.onload=function(){setTimeout(function(){location.reload()},1200)};"
        "x.send();}"
        "function settime(){"
        "var v=document.getElementById('dt').value;"
        "if(!v)return;"
        "var x=new XMLHttpRequest();"
        "x.open('GET','/api/settime?t='+encodeURIComponent(v));"
        "x.onload=function(){setTimeout(function(){location.reload()},1200)};"
        "x.send();}"
        "function ztog(b){zmod=true;b.classList.toggle('zon');b.classList.toggle('zoff');}"
        "function savezones(){"
        "var h=[];"
        "document.querySelectorAll('.zh.zon').forEach(function(b){h.push(b.dataset.h);});"
        "var x=new XMLHttpRequest();"
        "x.open('GET','/api/setzones?h='+h.join(','));"
        "x.onload=function(){zmod=false;setTimeout(function(){location.reload()},1200);};"
        "x.send();}"
        "window.onload=function(){var n=new Date();"
        "document.getElementById('dt').value="
        "n.getFullYear()+'-'+String(n.getMonth()+1).padStart(2,'0')+'-'+"
        "String(n.getDate()).padStart(2,'0')+'T'+"
        "String(n.getHours()).padStart(2,'0')+':'+"
        "String(n.getMinutes()).padStart(2,'0');};"
        "setTimeout(function(){if(document.activeElement.id!=='dt'&&!zmod)"
        "location.reload()},5000);"
        "</script>"
        "</head><body>"
        "<h1>&#x6C34;&#x9580;&#x7BA1;&#x7406;&#x30B7;&#x30B9;&#x30C6;&#x30E0;</h1>"
        "<div class='sub'>{ts}<br>{zs}</div>"
        "<div class='card'><h2>&#x72B6;&#x614B;</h2>"
        "<div class='row'><span>&#x6C34;&#x9580;</span>"
        "<span class='tag' style='background:{gc}'>{g}</span></div>"
        "<div class='row'><span>&#x5236;&#x5FA1;&#x30E2;&#x30FC;&#x30C9;</span>"
        "<span class='tag' style='background:#30363d'>{m}</span></div>"
        "<div class='row'><span>&#x6C34;&#x4F4D;</span>"
        "<span class='tag' style='background:{wc}'>{w}</span></div>"
        "<div class='row'><span>&#x30BB;&#x30F3;&#x30B5;&#x30FC;&#xFF11;</span>"
        "<span>{s1}</span></div>"
        "<div class='row'><span>&#x30BB;&#x30F3;&#x30B5;&#x30FC;&#xFF12;</span>"
        "<span>{s2}</span></div>"
        "<div class='row'><span>&#x30E2;&#x30FC;&#x30BF;&#x30FC;</span>"
        "<span>{mo}</span></div></div>"
        "<div class='card'><h2>&#x64CD;&#x4F5C;</h2>"
        "<button class='btn o' onclick='cmd(\"open\")'>"
        "&#x5F37;&#x5236; &#x958B;&#x9580;</button>"
        "<button class='btn c' onclick='cmd(\"close\")'>"
        "&#x5F37;&#x5236; &#x9589;&#x9580;</button>"
        "<button class='btn a' onclick='cmd(\"auto\")'>"
        "&#x81EA;&#x52D5;&#x30E2;&#x30FC;&#x30C9;</button>"
        "<button class='btn s' onclick='cmd(\"stop\")'>"
        "&#x7DCA;&#x6025;&#x505C;&#x6B62;</button></div>"
        "<div class='card'><h2>&#x6642;&#x523B;&#x8A2D;&#x5B9A;</h2>"
        "<input type='datetime-local' id='dt' class='dt'>"
        "<button class='btn t' onclick='settime()'>&#x8A2D;&#x5B9A;</button></div>"
        "<div class='card'><h2>&#x904B;&#x8EE2;&#x6642;&#x9593;&#x5E2F;&#x8A2D;&#x5B9A;</h2>"
        "<div class='zhgrid'>{zone_buttons}</div>"
        "<button class='btn t' onclick='savezones()'>&#x4FDD;&#x5B58;</button></div>"
        "<div class='card'><h2>&#x64CD;&#x4F5C;&#x5C65;&#x6B74;</h2>"
        "<div class='log'>{logs}</div></div>"
        "<div class='ip'>{ip}</div>"
        "</body></html>"
    )
    html = html.replace("{ts}", time_str())
    html = html.replace("{zs}", zone_str())
    html = html.replace("{gc}", gc)
    html = html.replace("{g}", g)
    html = html.replace("{wc}", wc)
    html = html.replace("{w}", w)
    html = html.replace("{m}", m)
    html = html.replace("{s1}", s1)
    html = html.replace("{s2}", s2)
    html = html.replace("{mo}", mo)
    html = html.replace("{logs}", logs)
    html = html.replace("{zone_buttons}", build_zone_buttons(zone_hours))
    html = html.replace("{ip}", server_ip)
    return html

# =============================================================================
# HTTPリクエスト処理
# =============================================================================

def _send(cl, content_type, body):
    if isinstance(body, str):
        body = body.encode("utf-8")
    header = "HTTP/1.1 200 OK\r\nContent-Type: {}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n".format(
        content_type, len(body))
    cl.sendall(header.encode() + body)


def handle(cl):
    try:
        cl.settimeout(3.0)
        req = b""
        while True:
            try:
                chunk = cl.recv(512)
                if not chunk:
                    break
                req += chunk
                if b"\r\n\r\n" in req:
                    break
            except Exception:
                break

        line = req.decode("utf-8", "ignore").split("\r\n")[0]

        if "/api/open" in line:
            gate.force_open()
            _send(cl, "application/json", '{"ok":true}')
        elif "/api/close" in line:
            gate.force_close()
            _send(cl, "application/json", '{"ok":true}')
        elif "/api/auto" in line:
            gate.set_auto()
            _send(cl, "application/json", '{"ok":true}')
        elif "/api/stop" in line:
            gate.emergency_stop()
            _send(cl, "application/json", '{"ok":true}')
        elif "/api/status" in line:
            st = gate.get_status()
            st["time"] = time_str()
            st["zone"] = zone_str()
            _send(cl, "application/json", json.dumps(st))
        elif "/api/settime" in line:
            t_val = ""
            if "t=" in line:
                raw = line.split("t=")[1].split(" ")[0].split("&")[0]
                t_val = raw.replace("%3A", ":").replace("%3a", ":")
            ok = set_rtc_time(t_val) if t_val else False
            _send(cl, "application/json", '{{"ok":{}}}'.format("true" if ok else "false"))
        elif "/api/setzones" in line:
            hours = [False] * 24
            if "h=" in line:
                raw = line.split("h=")[1].split(" ")[0].split("&")[0]
                raw = raw.replace("%2C", ",").replace("%2c", ",")
                for tok in raw.split(","):
                    tok = tok.strip()
                    if tok:
                        try:
                            hv = int(tok)
                            if 0 <= hv < 24:
                                hours[hv] = True
                        except Exception:
                            pass
            gate.zone_hours = hours
            save_zones(hours)
            _send(cl, "application/json", '{"ok":true}')
        else:
            html = build_html(gate.get_status(), gate.zone_hours)
            _send(cl, "text/html;charset=utf-8", html)

    except Exception as e:
        print("HTTP error:", e)
    finally:
        cl.close()

# =============================================================================
# エントリーポイント
# =============================================================================

def main():
    print("main start")
    # WiFi接続 (失敗時APモード)
    if not connect_wifi():
        print("connect_wifi not -> start_ap")
        start_ap()
        print("start_ap ok")
    else:
        sync_ntp()


    print("Webサーバー起動")
    # Webサーバー起動
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", 80))
    srv.listen(3)
    srv.setblocking(False)
    print("Webサーバー起動: http://{}/".format(server_ip))
    print("スマートフォンでアクセスしてください")

    last_ctrl = 0

    while True:
        # 非ブロッキングでHTTP接続を受け付け
        try:
            cl, _ = srv.accept()
            handle(cl)
        except OSError:
            pass

        now = utime.time()

        # 制御ループ: 1秒ごと
        if now - last_ctrl >= 1:
            _, _, _, h, _, _ = jst()
            gate.update(h)
            last_ctrl = now

        utime.sleep_ms(50)


main()
