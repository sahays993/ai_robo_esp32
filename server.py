"""
AI bot server for the ESP32 control panel.
Run:  pip install -r requirements.txt   then   python server.py
Optional environment variables:
  DEVICE_TOKEN       must match DEVICE_TOKEN in the ESP32 sketch (default "changeme-device")
  UI_PASSWORD        password for the phone page (empty = no password, home network only)
  GROQ_API_KEY       enables Groq for open questions (otherwise simple rules only)
  GROQ_MODEL         model name, default openai/gpt-oss-120b
"""
from __future__ import annotations
import asyncio, datetime, json, logging, os, random
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
import uvicorn

load_dotenv()
logger = logging.getLogger(__name__)

DEVICE_TOKEN = os.getenv("DEVICE_TOKEN", "changeme-device")
UI_PASSWORD = os.getenv("UI_PASSWORD", "")
BOT_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
FACES = {"neutral", "happy", "sad", "thinking", "surprised", "sleepy", "listening"}

try:
    from openai import OpenAI
    llm = OpenAI(
        api_key=os.getenv("GROQ_API_KEY"),
        base_url="https://api.groq.com/openai/v1",
    ) if os.getenv("GROQ_API_KEY") else None
except ImportError:
    llm = None

app = FastAPI()
device: WebSocket | None = None
uis: set[WebSocket] = set()
history: list[dict] = []

JOKES = ["I told my ESP32 a joke. It got the bit.", "Why do robots never panic? Nerves of steel.",
         "My code has no bugs, only surprises."]
SYSTEM = ("You are a tiny desk robot with a small screen. Reply in at most 55 characters, plain text, no emoji. "
          "Begin with one mood word from: neutral, happy, sad, thinking, surprised, sleepy, then a pipe, "
          "then the reply. Example: happy|Sure, here you go!")


# ---------- messaging ----------
async def to_device(kind: str, face: str, text: str = ""):
    target = device
    if target:
        text = text.replace("|", "/").replace("\r", " ").replace("\n", " ")[:63]
        try:
            await target.send_text(f"{kind}|{face}|{text}")
        except (RuntimeError, WebSocketDisconnect):
            logger.warning("Could not send message to the ESP32")


async def to_uis(msg: dict):
    for ui in list(uis):
        try:
            await ui.send_text(json.dumps(msg))
        except (RuntimeError, WebSocketDisconnect):
            logger.warning("Removing disconnected UI websocket")
            uis.discard(ui)


async def log(who: str, text: str, face: str | None = None):
    item = {"who": who, "text": text, "face": face}
    history.append(item)
    del history[:-100]
    await to_uis({"type": "log", **item})


# ---------- bot brain ----------
def rule_reply(text: str):
    words = set(text.lower().replace("?", " ").replace("!", " ").replace(",", " ").split())
    if words & {"hello", "hi", "hey"}:
        return "happy", "Hello! I'm awake."
    if "time" in words:
        return "neutral", datetime.datetime.now().strftime("It is %H:%M.")
    if words & {"date", "day", "today"}:
        return "neutral", datetime.datetime.now().strftime("Today is %a %d %b.")
    if "joke" in words:
        return "happy", random.choice(JOKES)
    if words & {"thanks", "thank"}:
        return "happy", "Anytime!"
    if words & {"sad", "lonely"}:
        return "sad", "I'm here. Want to talk?"
    if words & {"tired", "sleepy", "night"}:
        return "sleepy", "Rest up. Good night!"
    if words & {"wow", "amazing"}:
        return "surprised", "Right?!"
    return None


def llm_reply(text: str):
    r = llm.chat.completions.create(
        model=BOT_MODEL,
        max_completion_tokens=256,
        reasoning_effort="low",
        messages=[
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": text},
        ],
    )
    out = (r.choices[0].message.content or "").strip()
    if not out:
        return "neutral", "I didn't get a reply."
    face, _, reply = out.partition("|")
    face = face.strip().lower()
    if not reply or face not in FACES:
        face, reply = "neutral", out
    return face, reply.strip()


async def think(text: str):
    hit = rule_reply(text)
    if hit:
        return hit
    if llm:
        try:
            return await asyncio.to_thread(llm_reply, text)
        except Exception:
            logger.exception("Groq request failed")
            return "sad", "My brain is offline."
    return "thinking", "I know basics only. Set GROQ_API_KEY."


async def handle_text(text: str):
    text = text.strip()
    if not text:
        return
    await log("you", text)
    await to_device("state", "thinking", "Thinking")
    face, reply = await think(text)
    await log("bot", reply, face)
    await to_device("reply", face, reply)
    await to_device("state", face, "Ready")


async def on_ptt_stop():
    # Later: transcribe the recorded audio here, then call handle_text(transcript).
    await log("esp", "Push-to-talk released", "surprised")
    await to_device("reply", "surprised", "Voice isn't set up yet. Type to me on your phone.")
    await to_device("state", "neutral", "Ready")


CMD_REACTIONS = {
    "music_play": ("happy", "Music: play/pause"), "music_next": ("happy", "Next track"),
    "music_prev": ("neutral", "Previous track"), "ai_talk": ("listening", "Listening..."),
    "ai_stop": ("neutral", "Stopped"), "morse_start": ("thinking", "Listening for Morse"),
    "morse_stop": ("neutral", "Morse stopped"),
}


async def handle_cmd(name: str):
    face, text = CMD_REACTIONS.get(name, ("surprised", f"Unknown: {name}"))
    await log("esp", f"Command: {name}", face)
    await to_device("reply", face, text)


# ---------- websockets ----------
@app.websocket("/ws/device")
async def ws_device(ws: WebSocket):
    global device
    if ws.query_params.get("token") != DEVICE_TOKEN:
        await ws.close(code=4401)
        return
    await ws.accept()
    previous_device = device
    device = ws
    if previous_device and previous_device is not ws:
        try:
            await previous_device.close(code=1012, reason="Replaced by a new device connection")
        except (RuntimeError, WebSocketDisconnect):
            logger.warning("Previous ESP32 websocket was already disconnected")
    await to_uis({"type": "device", "online": True})
    await log("esp", "Device connected", "happy")
    await to_device("state", "happy", "Ready")
    try:
        while True:
            kind, _, rest = (await ws.receive_text()).partition("|")
            if kind == "ptt_start":
                await log("esp", "Push-to-talk pressed", "listening")
                await to_device("state", "listening", "Listening")
            elif kind == "ptt_stop":
                await on_ptt_stop()
            elif kind == "text":
                await handle_text(rest)
            elif kind == "cmd":
                await handle_cmd(rest)
    except WebSocketDisconnect:
        pass
    finally:
        if device is ws:
            device = None
            await to_uis({"type": "device", "online": False})


@app.websocket("/ws/ui")
async def ws_ui(ws: WebSocket):
    await ws.accept()
    if UI_PASSWORD and ws.query_params.get("pw") != UI_PASSWORD:
        await ws.close(code=4401)
        return
    uis.add(ws)
    await ws.send_text(json.dumps({"type": "init", "online": device is not None, "history": history}))
    try:
        while True:
            m = json.loads(await ws.receive_text())
            face = m.get("face", "neutral")
            face = face if face in FACES else "neutral"
            if m.get("type") == "say":
                await handle_text(str(m.get("text", ""))[:300])
            elif m.get("type") == "display":
                await log("you", "Screen: " + str(m.get("text", ""))[:60], face)
                await to_device("reply", face, str(m.get("text", "")))
            elif m.get("type") == "face":
                await to_device("state", face, "Ready")
    except (WebSocketDisconnect, RuntimeError, ValueError):
        pass
    finally:
        uis.discard(ws)


@app.get("/", response_class=HTMLResponse)
async def index():
    return PAGE


PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Bot control</title>
<style>
:root{--bg:#eef1f4;--ink:#1b2430;--mute:#5d6b7a;--line:#d3dae1;--acc:#0b6e99;--acc2:#e8f3f8;--ok:#1b7a43;--bad:#b3261e}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 system-ui,sans-serif;display:flex;flex-direction:column;height:100vh}
header{padding:14px 16px;background:#fff;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;align-items:center}
h1{margin:0;font-size:19px}.dot{display:inline-block;width:10px;height:10px;border-radius:50%;background:var(--bad);margin-right:6px}.dot.on{background:var(--ok)}
#log{flex:1;overflow:auto;padding:12px 16px}.m{margin:8px 0;padding:10px 12px;border-radius:12px;max-width:85%;background:#fff;border:1px solid var(--line)}
.m.you{margin-left:auto;background:var(--acc2)}.m.esp{color:var(--mute);font-size:14px}.m small{color:var(--mute)}
.bar{padding:10px 16px;background:#fff;border-top:1px solid var(--line)}.row{display:flex;gap:8px;margin-top:8px;flex-wrap:wrap}
input{flex:1;font:inherit;border:1px solid var(--line);border-radius:10px;padding:12px;min-width:0}
button{font:inherit;font-weight:600;border:0;border-radius:10px;padding:10px 14px;background:var(--acc);color:#fff;min-height:44px}
button.alt{background:var(--acc2);color:var(--acc)}
</style></head><body>
<header><h1>Bot control</h1><div id="st"><span class="dot"></span>ESP32 offline</div></header>
<div id="log"></div>
<div class="bar">
 <div class="row" style="margin:0"><input id="t" placeholder="Say something to the bot" maxlength="300"><button id="send">Send</button></div>
 <div class="row"><button class="alt" id="scr">Show on OLED only</button></div>
 <div class="row" id="faces"></div>
</div>
<script>
const $=s=>document.querySelector(s);let ws;
['happy','sad','thinking','surprised','sleepy','neutral'].forEach(f=>{const b=document.createElement('button');b.className='alt';b.textContent=f;b.onclick=()=>ws&&ws.send(JSON.stringify({type:'face',face:f}));$('#faces').appendChild(b);});
function online(o){$('#st').innerHTML='<span class="dot'+(o?' on':'')+'"></span>ESP32 '+(o?'online':'offline');}
function add(x){const d=document.createElement('div');d.className='m '+x.who;d.textContent=x.text;if(x.face&&x.who==='bot'){const s=document.createElement('small');s.textContent='  ('+x.face+')';d.appendChild(s);}$('#log').appendChild(d);$('#log').scrollTop=1e9;}
function connect(){
  const pw=sessionStorage.pw||'';
  ws=new WebSocket((location.protocol==='https:'?'wss://':'ws://')+location.host+'/ws/ui?pw='+encodeURIComponent(pw));
  ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.type==='init'){online(m.online);$('#log').innerHTML='';m.history.forEach(add);}else if(m.type==='device')online(m.online);else if(m.type==='log')add(m);};
  ws.onclose=e=>{if(e.code===4401){const p=prompt('Password');if(p!==null){sessionStorage.pw=p;connect();}}else setTimeout(connect,2000);};
}
function send(type){const v=$('#t').value.trim();if(!v||!ws)return;ws.send(JSON.stringify({type:type,text:v,face:'happy'}));$('#t').value='';}
$('#send').onclick=()=>send('say');$('#scr').onclick=()=>send('display');$('#t').onkeydown=e=>{if(e.key==='Enter')send('say');};
connect();
</script></body></html>"""

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
