/*
  ESP32 Control Panel
  - Starts its own hotspot: "ESP32-Control" (password 12345678)
  - Phone opens the control page automatically (captive portal) or at http://192.168.4.1
  - WiFi page: scan networks, connect to any WiFi, forget saved WiFi
  - Menu: Music, AI Bot, Morse, WiFi
  - Connects to the Python server (server.py) over WebSocket, shows bot replies and a face on the OLED
  - Push-to-talk wire on D27 (touch)
  Board: ESP32 Dev Module. Libraries: Adafruit SSD1306, Adafruit GFX.
*/
#include <WiFi.h>
#include <WebServer.h>
#include <DNSServer.h>
#include <Preferences.h>
#include <WebSocketsClient.h>   // library: WebSockets by Markus Sattler
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <time.h>

const char* AP_SSID = "ESP32-Control";
const char* AP_PASS = "12345678";          // at least 8 characters
const char* DEFAULT_SERVER_HOST = "ai-robo-esp32.onrender.com";
const uint16_t DEFAULT_SERVER_PORT = 443;

const char RENDER_CA_CERT[] PROGMEM = R"cert(-----BEGIN CERTIFICATE-----
MIIB3DCCAYOgAwIBAgINAgPlfvU/k/2lCSGypjAKBggqhkjOPQQDAjBQMSQwIgYDVQQLExtHbG9i
YWxTaWduIEVDQyBSb290IENBIC0gUjQxEzARBgNVBAoTCkdsb2JhbFNpZ24xEzARBgNVBAMTCkds
b2JhbFNpZ24wHhcNMTIxMTEzMDAwMDAwWhcNMzgwMTE5MDMxNDA3WjBQMSQwIgYDVQQLExtHbG9i
YWxTaWduIEVDQyBSb290IENBIC0gUjQxEzARBgNVBAoTCkdsb2JhbFNpZ24xEzARBgNVBAMTCkds
b2JhbFNpZ24wWTATBgcqhkjOPQIBBggqhkjOPQMBBwNCAAS4xnnTj2wlDp8uORkcA6SumuU5BwkW
ymOxuYb4ilfBV85C+nOh92VC/x7BALJucw7/xyHlGKSq2XE/qNS5zowdo0IwQDAOBgNVHQ8BAf8E
BAMCAYYwDwYDVR0TAQH/BAUwAwEB/zAdBgNVHQ4EFgQUVLB7rUW44kB/+wpu+74zyTyjhNUwCgYI
KoZIzj0EAwIDRwAwRAIgIk90crlgr/HmnKAWBVBfw147bmF0774BxL4YSFlhgjICICadVGNA3jdg
UM/I2O2dgq43mLyjj0xMqTQrbO/7lZsm
-----END CERTIFICATE-----)cert";

// OLED (SPI) pins, same as your wiring
#define OLED_MOSI  23
#define OLED_CLK   18
#define OLED_DC    2
#define OLED_RESET 4
#define OLED_CS    -1
Adafruit_SSD1306 display(128, 64, OLED_MOSI, OLED_CLK, OLED_DC, OLED_RESET, OLED_CS);

WebServer server(80);
DNSServer dns;
Preferences prefs;

String pendingSsid, pendingPass;
bool trying = false;
unsigned long tryStart = 0;
String lastCmd = "none";
String oledText = "";
unsigned long lastDraw = 0;

const char* DEVICE_TOKEN = "changeme-device";   // must match DEVICE_TOKEN in server.py
const int TOUCH_PIN = 27;                       // push-to-talk wire
WebSocketsClient ws;
String srvHost, wsUrl;
int srvPort = 8000;
bool wsUp = false, wsStarted = false, pttDown = false;
int touchThresh = 0;
String botFace = "neutral", stateText = "Ready", botText = "";
bool ntpRequested = false;

const char PAGE[] PROGMEM = R"rawliteral(
<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ESP32 Control</title>
<style>
:root{--bg:#eef1f4;--ink:#1b2430;--mute:#5d6b7a;--card:#fff;--line:#d3dae1;--acc:#0b6e99;--acc2:#e8f3f8;--bad:#b3261e;--ok:#1b7a43}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;padding-bottom:76px}
header{padding:18px 16px 6px}
h1{margin:0;font-size:22px;letter-spacing:-.2px}
.sub{color:var(--mute);font-size:14px}
.page{padding:8px 16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px;margin:10px 0}
.card h2{margin:0 0 8px;font-size:17px}
.row{display:flex;gap:8px;flex-wrap:wrap}
button,input{font:inherit}
button{border:0;border-radius:10px;padding:12px 16px;background:var(--acc);color:#fff;font-weight:600;min-height:46px}
button.alt{background:var(--acc2);color:var(--acc)}
button.bad{background:#fbe9e7;color:var(--bad)}
button:active{transform:scale(.98)}
button:focus-visible,input:focus-visible{outline:3px solid #7cc4e3;outline-offset:2px}
input{width:100%;border:1px solid var(--line);border-radius:10px;padding:12px;background:#fff}
.net{display:flex;justify-content:space-between;width:100%;text-align:left;background:#fff;color:var(--ink);border:1px solid var(--line);margin-top:6px;font-weight:500}
.net.sel{border-color:var(--acc);background:var(--acc2)}
.dot{display:inline-block;width:10px;height:10px;border-radius:50%;background:var(--bad);margin-right:6px}
.dot.on{background:var(--ok)}
.menu{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.menu button{min-height:92px;font-size:17px;background:#fff;color:var(--ink);border:1px solid var(--line);border-radius:14px}
.log{min-height:90px;color:var(--mute);font-size:14px;white-space:pre-wrap}
nav{position:fixed;left:0;right:0;bottom:0;display:flex;background:#fff;border-top:1px solid var(--line)}
nav button{flex:1;background:none;color:var(--mute);border-radius:0;min-height:60px;font-size:13px}
nav button.on{color:var(--acc);box-shadow:inset 0 3px 0 var(--acc)}
.note{color:var(--mute);font-size:13px;margin-top:6px}
@media (prefers-reduced-motion:reduce){*{transition:none!important}}
</style></head><body>
<header><h1>ESP32 Control</h1><div class="sub" id="top">Connected to hotspot</div></header>

<section class="page" id="home">
  <div class="menu">
    <button onclick="show('music')">Music</button>
    <button onclick="show('ai')">AI Bot</button>
    <button onclick="show('morse')">Morse reader</button>
    <button onclick="show('wifi')">WiFi setup</button>
  </div>
  <div class="card"><h2>Device</h2><div id="homeSt">Loading…</div></div>
</section>

<section class="page" id="music" hidden>
  <div class="card"><h2>Music</h2>
    <div class="row">
      <button class="alt" onclick="cmd('music_prev')">Previous</button>
      <button onclick="cmd('music_play')">Play / pause</button>
      <button class="alt" onclick="cmd('music_next')">Next</button>
    </div>
    <div class="note">Buttons send commands to the ESP32 now. Audio playback comes in a later step.</div>
  </div>
</section>

<section class="page" id="ai" hidden>
  <div class="card"><h2>AI Bot</h2>
    <div class="row"><button onclick="cmd('ai_talk')">Push to talk</button><button class="alt" onclick="cmd('ai_stop')">Stop</button></div>
    <div class="note">Hold the wire on D27 to talk. Voice comes later, so type to the bot for now.</div>
  </div>
  <div class="card"><h2>Talk to the bot</h2>
    <input id="msg" maxlength="60" placeholder="Type a message">
    <div class="row" style="margin-top:8px"><button onclick="sendText()">Ask the bot</button></div>
  </div>
</section>

<section class="page" id="morse" hidden>
  <div class="card"><h2>Morse reader</h2>
    <div class="row"><button onclick="cmd('morse_start')">Start</button><button class="alt" onclick="cmd('morse_stop')">Stop</button></div>
    <div class="log" id="mlog">Decoded text will appear here.</div>
  </div>
</section>

<section class="page" id="wifi" hidden>
  <div class="card"><h2>Home WiFi</h2>
    <div id="wst">Checking…</div>
    <div class="row" style="margin-top:10px"><button class="bad" onclick="forget()">Forget saved WiFi</button></div>
  </div>
  <div class="card"><h2>Connect to a network</h2>
    <button class="alt" onclick="scan()">Scan for networks</button>
    <div id="list"></div>
    <div style="margin-top:10px"><input id="ssid" placeholder="Network name" autocapitalize="off" autocorrect="off">
    <input id="pass" type="password" placeholder="Password" style="margin-top:8px"></div>
    <div class="row" style="margin-top:10px"><button onclick="connectWifi()">Connect</button></div>
    <div class="note">The hotspot may drop for a few seconds while the ESP32 joins your WiFi. Reconnect to ESP32-Control if it does.</div>
  </div>
  <div class="card"><h2>AI server</h2>
    <div id="sst">Not set</div>
    <input id="shost" value="ai-robo-esp32.onrender.com" placeholder="Server hostname or IP" autocapitalize="off" autocorrect="off" style="margin-top:8px">
    <input id="sport" value="443" inputmode="numeric" style="margin-top:8px">
    <div class="row" style="margin-top:10px"><button onclick="saveServer()">Save server</button></div>
    <div class="note">For a local server use the same WiFi; for Render use its hostname and port 443.</div>
  </div>
</section>

<nav>
  <button data-p="home" onclick="show('home')">Home</button>
  <button data-p="music" onclick="show('music')">Music</button>
  <button data-p="ai" onclick="show('ai')">AI Bot</button>
  <button data-p="morse" onclick="show('morse')">Morse</button>
  <button data-p="wifi" onclick="show('wifi')">WiFi</button>
</nav>

<script>
const $=s=>document.querySelector(s);
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function api(u,o){
  const r=await fetch(u,o);
  const data=await r.json();
  if(!r.ok)throw new Error(data.error||'Request failed ('+r.status+')');
  return data;
}
function form(o){return {method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams(o)};}
function show(id){
  document.querySelectorAll('.page').forEach(p=>p.hidden=p.id!==id);
  document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('on',b.dataset.p===id));
  if(id==='wifi'||id==='home')refresh();
  window.scrollTo(0,0);
}
function statusLine(s){
  const line=document.createElement('span');
  const dot=document.createElement('span');
  dot.className='dot'+(s.connected?' on':'');
  line.appendChild(dot);
  let text='Not connected to any WiFi';
  if(s.trying)text='Connecting…';
  else if(s.connected)text=s.ssid+' · '+s.ip+' · '+s.rssi+' dBm';
  line.appendChild(document.createTextNode(text));
  return line;
}
async function refresh(){
  try{
    const s=await api('/status');
    $('#wst').replaceChildren(statusLine(s));
    const homeStatus=$('#homeSt');
    const note=document.createElement('div');
    note.className='note';
    note.textContent='Last command: '+s.cmd;
    homeStatus.replaceChildren(statusLine(s),note);
    $('#top').textContent='Connected to hotspot';
    const serverStatus=document.createElement('span');
    const serverDot=document.createElement('span');
    serverDot.className='dot'+(s.ws?' on':'');
    serverStatus.appendChild(serverDot);
    serverStatus.appendChild(document.createTextNode(
      s.server?s.server+(s.ws?' · connected':' · not reachable'):'Not set'
    ));
    $('#sst').replaceChildren(serverStatus);
  }catch(e){$('#top').textContent='Reconnecting to hotspot…';}
}
async function scan(){
  $('#list').innerHTML='<div class="note">Scanning…</div>';
  try{
    for(let i=0;i<15;i++){
      const r=await api('/scan');
      if(!r.scanning){
        const seen={};
        r.nets.sort((a,b)=>b.rssi-a.rssi).forEach(n=>{if(n.ssid&&!seen[n.ssid])seen[n.ssid]=n;});
        const list=Object.values(seen);
        $('#list').innerHTML=list.length?'':'<div class="note">No networks found. Try again.</div>';
        list.forEach(n=>{
          const b=document.createElement('button');
          b.className='net';
          b.textContent=n.ssid;
          const s=document.createElement('span');
          s.textContent=(n.open?'open':'locked')+' '+n.rssi+' dBm';
          b.appendChild(s);
          b.onclick=()=>{$('#ssid').value=n.ssid;$('#pass').focus();document.querySelectorAll('.net').forEach(x=>x.classList.remove('sel'));b.classList.add('sel');};
          $('#list').appendChild(b);
        });
        return;
      }
      await sleep(1000);
    }
    $('#list').innerHTML='<div class="note">Scan timed out. Try again.</div>';
  }catch(e){$('#list').innerHTML='<div class="note">Lost the hotspot. Reconnect and try again.</div>';}
}
async function connectWifi(){
  const ssid=$('#ssid').value.trim();
  if(!ssid){$('#wst').textContent='Enter or pick a network name first.';return;}
  $('#wst').innerHTML='<span class="dot"></span>Connecting…';
  try{await api('/connect',form({ssid:ssid,pass:$('#pass').value}));}
  catch(e){$('#wst').textContent=e.message;return;}
  for(let i=0;i<20;i++){
    await sleep(1500);
    try{
      const s=await api('/status');
      $('#wst').replaceChildren(statusLine(s));
      if(!s.trying){
        if(!s.connected){
          const note=document.createElement('div');
          note.className='note';
          note.textContent='Could not connect. Check the password.';
          $('#wst').appendChild(note);
        }
        return;
      }
    }catch(e){$('#wst').textContent=e.message;return;}
  }
}
async function saveServer(){
  const h=$('#shost').value.trim();
  if(!h){$('#sst').textContent='Enter your laptop address first.';return;}
  const p=Number($('#sport').value);
  if(/[\/\\?#\s]/.test(h)){$('#sst').textContent='Enter a hostname or IP address, not a URL.';return;}
  if(!Number.isInteger(p)||p<1||p>65535){$('#sst').textContent='Enter a port from 1 to 65535.';return;}
  try{await api('/server',form({host:h,port:String(p)}));$('#sst').textContent='Saved. Connecting…';}
  catch(e){$('#sst').textContent=e.message;}
}
async function forget(){try{await api('/forget',form({}));}catch(e){}refresh();}
async function cmd(c){try{await api('/cmd',form({c:c}));$('#top').textContent='Sent: '+c;}catch(e){$('#top').textContent=e.message;}}
async function sendText(){const t=$('#msg').value.trim();if(!t)return;try{await api('/text',form({t:t}));$('#top').textContent='Sent to bot';}catch(e){$('#top').textContent=e.message;}}
show('home');
setInterval(()=>{if(!$('#wifi').hidden||!$('#home').hidden)refresh();},5000);
</script>
</body></html>
)rawliteral";

void wsSend(const String& m) {
  if (!wsUp) return;
  String t = m;
  ws.sendTXT(t);
}

// Server -> ESP32 messages look like  kind|face|text   (kind = reply or state)
void wsEvent(WStype_t type, uint8_t* payload, size_t length) {
  if (type == WStype_CONNECTED) {
    wsUp = true;
    ws.sendTXT("hello|esp32");
  } else if (type == WStype_DISCONNECTED) {
    wsUp = false;
  } else if (type == WStype_TEXT) {
    String m;
    m.concat((const char*)payload, length);
    int a = m.indexOf('|'), b = m.indexOf('|', a + 1);
    if (a < 0 || b < 0) return;
    String kind = m.substring(0, a), face = m.substring(a + 1, b), text = m.substring(b + 1);
    botFace = face;
    if (kind == "reply") botText = text.substring(0, 63);
    else if (kind == "state") stateText = text.substring(0, 15);
  }
}

void manageWs() {
  bool online = WiFi.status() == WL_CONNECTED && srvHost.length();
  if (online && !wsStarted) {
    wsUrl = "/ws/device?token=" + String(DEVICE_TOKEN);
    if (srvPort == 443) {
      if (!ntpRequested) {
        configTime(0, 0, "pool.ntp.org", "time.nist.gov");
        ntpRequested = true;
      }
      if (time(nullptr) < 1735689600) {
        stateText = "Syncing time";
        return;
      }
      ws.beginSslWithCA(srvHost.c_str(), srvPort, wsUrl.c_str(), RENDER_CA_CERT);
    } else {
      ws.begin(srvHost.c_str(), srvPort, wsUrl.c_str());
    }
    ws.onEvent(wsEvent);
    ws.setReconnectInterval(3000);
    ws.enableHeartbeat(15000, 3000, 2);
    wsStarted = true;
  }
  if (!online && wsStarted) {
    ws.disconnect();
    wsStarted = false;
    wsUp = false;
  }
}

// Push-to-talk: touch the wire on D27 and hold. Keep your hand off it while the board boots.
void checkTouch() {
  static unsigned long last = 0;
  static int cnt = 0;
  if (touchThresh <= 0 || millis() - last < 30) return;
  last = millis();
  bool t = touchRead(TOUCH_PIN) < touchThresh;
  cnt = t ? min(cnt + 1, 5) : max(cnt - 1, 0);
  if (!pttDown && cnt >= 3) {
    pttDown = true;
    botFace = "listening";
    stateText = "Listening";
    Serial.println("PTT start");
    wsSend("ptt_start");
  } else if (pttDown && cnt == 0) {
    pttDown = false;
    botFace = "thinking";
    stateText = "Thinking";
    Serial.println("PTT stop");
    wsSend("ptt_stop");
    if (!wsUp) { botFace = "sad"; stateText = "No server"; }
  }
}

String jsonEscape(const String& s) {
  String o;
  for (size_t i = 0; i < s.length(); i++) {
    char c = s[i];
    if (c == '"' || c == '\\') { o += '\\'; o += c; }
    else if (c >= 32) o += c;
  }
  return o;
}

void sendJson(const String& body, int code = 200) {
  server.sendHeader("Cache-Control", "no-store");
  server.send(code, "application/json", body);
}

void handleRoot() {
  server.sendHeader("Cache-Control", "no-store");
  server.send_P(200, "text/html", PAGE);
}

void handleStatus() {
  bool connected = WiFi.status() == WL_CONNECTED;
  String j = "{\"connected\":";
  j += connected ? "true" : "false";
  j += ",\"trying\":";
  j += trying ? "true" : "false";
  j += ",\"ssid\":\"" + jsonEscape(connected ? WiFi.SSID() : String("")) + "\"";
  j += ",\"ip\":\"" + (connected ? WiFi.localIP().toString() : String("")) + "\"";
  j += ",\"rssi\":" + String(connected ? WiFi.RSSI() : 0);
  j += ",\"cmd\":\"" + jsonEscape(lastCmd) + "\"";
  j += ",\"ws\":" + String(wsUp ? "true" : "false");
  j += ",\"server\":\"" + jsonEscape(srvHost.length() ? srvHost + ":" + String(srvPort) : String("")) + "\"}";
  sendJson(j);
}

void handleScan() {
  int n = WiFi.scanComplete();
  if (n == WIFI_SCAN_FAILED) {            // no scan yet: start one
    WiFi.scanNetworks(true);
    sendJson("{\"scanning\":true}");
    return;
  }
  if (n == WIFI_SCAN_RUNNING) {
    sendJson("{\"scanning\":true}");
    return;
  }
  String j = "{\"scanning\":false,\"nets\":[";
  for (int i = 0; i < n; i++) {
    if (i) j += ",";
    j += "{\"ssid\":\"" + jsonEscape(WiFi.SSID(i)) + "\",\"rssi\":" + String(WiFi.RSSI(i)) +
         ",\"open\":" + (WiFi.encryptionType(i) == WIFI_AUTH_OPEN ? "true" : "false") + "}";
  }
  j += "]}";
  WiFi.scanDelete();
  sendJson(j);
}

void handleConnect() {
  String s = server.arg("ssid");
  if (s.length() == 0) {
    sendJson("{\"ok\":false,\"error\":\"Network name is required\"}", 400);
    return;
  }
  pendingSsid = s;
  pendingPass = server.arg("pass");
  trying = true;
  tryStart = millis();
  WiFi.disconnect();
  WiFi.begin(pendingSsid.c_str(), pendingPass.c_str());
  sendJson("{\"ok\":true}");
}

void handleForget() {
  prefs.remove("ssid");
  prefs.remove("pass");
  trying = false;
  WiFi.disconnect();
  sendJson("{\"ok\":true}");
}

void handleCmd() {
  lastCmd = server.arg("c");
  Serial.println("CMD: " + lastCmd);
  if (!wsUp) {
    sendJson("{\"ok\":false,\"error\":\"AI server is offline\"}", 503);
    return;
  }
  wsSend("cmd|" + lastCmd);
  sendJson("{\"ok\":true}");
}

void handleText() {
  String t = server.arg("t").substring(0, 120);
  Serial.println("TEXT: " + t);
  if (!wsUp) {
    botText = t.substring(0, 63);
    botFace = "neutral";
    sendJson("{\"ok\":false,\"error\":\"AI server is offline; text was shown locally\"}", 503);
    return;
  }
  wsSend("text|" + t);
  sendJson("{\"ok\":true}");
}

void redirectToRoot() {
  server.sendHeader("Location", "http://192.168.4.1/", true);
  server.send(302, "text/plain", "");
}

void handleServer() {
  String host = server.arg("host");
  host.trim();
  String portText = server.arg("port");
  portText.trim();
  bool validHost = host.length() > 0;
  for (size_t i = 0; i < host.length(); i++) {
    char c = host[i];
    if ((uint8_t)c <= 32 || c == '/' || c == '\\' || c == '?' || c == '#') validHost = false;
  }
  bool validPort = portText.length() > 0;
  for (size_t i = 0; i < portText.length(); i++) {
    if (portText[i] < '0' || portText[i] > '9') validPort = false;
  }
  long port = validPort ? portText.toInt() : 0;
  if (!validHost || !validPort || port < 1 || port > 65535) {
    sendJson("{\"ok\":false,\"error\":\"Enter a hostname or IP and a port from 1 to 65535\"}", 400);
    return;
  }
  srvHost = host;
  srvPort = (int)port;
  prefs.putString("srv", srvHost);
  prefs.putInt("sport", srvPort);
  if (wsStarted) { ws.disconnect(); wsStarted = false; wsUp = false; }
  sendJson("{\"ok\":true}");
}

void drawFace(const String& f) {
  const int W = SSD1306_WHITE;
  display.drawCircle(112, 16, 15, W);
  if (f == "sleepy") {
    display.drawLine(103, 12, 109, 12, W);
    display.drawLine(115, 12, 121, 12, W);
  } else if (f == "listening" || f == "surprised") {
    display.drawCircle(106, 12, 3, W);
    display.drawCircle(118, 12, 3, W);
  } else {
    display.fillCircle(106, 12, 2, W);
    display.fillCircle(118, 12, 2, W);
  }
  if (f == "happy") {
    display.drawLine(104, 20, 108, 24, W);
    display.drawLine(108, 24, 116, 24, W);
    display.drawLine(116, 24, 120, 20, W);
  } else if (f == "sad") {
    display.drawLine(104, 25, 108, 21, W);
    display.drawLine(108, 21, 116, 21, W);
    display.drawLine(116, 21, 120, 25, W);
  } else if (f == "surprised" || f == "listening") {
    display.drawCircle(112, 24, 3, W);
  } else if (f == "thinking") {
    display.drawLine(105, 25, 118, 22, W);
  } else {
    display.drawLine(105, 23, 119, 23, W);
  }
}

void drawScreen() {
  bool c = WiFi.status() == WL_CONNECTED;
  display.clearDisplay();
  display.setTextSize(1);
  display.setTextColor(SSD1306_WHITE);
  display.setCursor(0, 0);
  display.println(c ? WiFi.SSID().substring(0, 15) : String(trying ? "WiFi..." : "No WiFi"));
  display.println(wsUp ? "Server: ok" : (srvHost.length() ? "Server: --" : "No server"));
  display.println(stateText.substring(0, 15));
  display.println(c ? WiFi.localIP().toString() : String("AP 192.168.4.1"));
  drawFace(botFace);
  display.setCursor(0, 34);
  display.print(botText);
  display.display();
}

void setup() {
  Serial.begin(115200);
  if (!display.begin(SSD1306_SWITCHCAPVCC)) {
    Serial.println("OLED not found, continuing without it");
  }

  WiFi.mode(WIFI_AP_STA);
  WiFi.softAP(AP_SSID, AP_PASS);
  Serial.print("Hotspot IP: ");
  Serial.println(WiFi.softAPIP());

  prefs.begin("wifi", false);
  String s = prefs.getString("ssid", "");
  if (s.length()) {
    WiFi.begin(s.c_str(), prefs.getString("pass", "").c_str());
    trying = true;
    pendingSsid = "";                      // already saved
    tryStart = millis();
  }
  WiFi.setAutoReconnect(true);

  String savedServerHost = prefs.getString("srv", "");
  if (savedServerHost.length()) {
    srvHost = savedServerHost;
    srvPort = prefs.getInt("sport", DEFAULT_SERVER_PORT);
  } else {
    srvHost = DEFAULT_SERVER_HOST;
    srvPort = DEFAULT_SERVER_PORT;
  }

  long sum = 0;                              // touch calibration: keep your hand off D27 now
  for (int i = 0; i < 20; i++) { sum += touchRead(TOUCH_PIN); delay(10); }
  touchThresh = (sum / 20) * 7 / 10;         // touched = reading below 70% of idle
  Serial.printf("Touch idle %ld, threshold %d\n", sum / 20, touchThresh);

  dns.start(53, "*", WiFi.softAPIP());     // open the page automatically on phones

  server.on("/", handleRoot);
  server.on("/status", handleStatus);
  server.on("/scan", handleScan);
  server.on("/connect", HTTP_POST, handleConnect);
  server.on("/forget", HTTP_POST, handleForget);
  server.on("/cmd", HTTP_POST, handleCmd);
  server.on("/text", HTTP_POST, handleText);
  server.on("/server", HTTP_POST, handleServer);
  server.onNotFound(redirectToRoot);
  server.begin();
  drawScreen();
}

void loop() {
  dns.processNextRequest();
  server.handleClient();
  ws.loop();
  manageWs();
  checkTouch();

  if (trying) {
    if (WiFi.status() == WL_CONNECTED) {
      trying = false;
      if (pendingSsid.length()) {          // save only after a successful connection
        prefs.putString("ssid", pendingSsid);
        prefs.putString("pass", pendingPass);
        pendingSsid = "";
      }
    } else if (millis() - tryStart > 20000) {
      trying = false;
      WiFi.disconnect();
    }
  }

  if (millis() - lastDraw > 1000) {
    lastDraw = millis();
    drawScreen();
  }
}
