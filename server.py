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
DEVICE_MODES = {"ai", "morse"}
MORSE_DOT_DASH_MS = 300
MORSE_LETTER_GAP_MS = 600
MORSE_WORD_GAP_MS = 1400
MORSE_CODES = {
    ".-": "A", "-...": "B", "-.-.": "C", "-..": "D", ".": "E",
    "..-.": "F", "--.": "G", "....": "H", "..": "I", ".---": "J",
    "-.-": "K", ".-..": "L", "--": "M", "-.": "N", "---": "O",
    ".--.": "P", "--.-": "Q", ".-.": "R", "...": "S", "-": "T",
    "..-": "U", "...-": "V", ".--": "W", "-..-": "X", "-.--": "Y",
    "--..": "Z", "-----": "0", ".----": "1", "..---": "2",
    "...--": "3", "....-": "4", ".....": "5", "-....": "6",
    "--...": "7", "---..": "8", "----.": "9",
}
device_mode = "ai"
morse_text = ""
morse_pattern = ""
morse_key_down_ms: int | None = None
morse_last_release_ms: int | None = None
morse_flush_task: asyncio.Task | None = None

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


def _finish_morse_pattern():
    global morse_pattern, morse_text
    if not morse_pattern:
        return None
    decoded = MORSE_CODES.get(morse_pattern, "?")
    morse_text = (morse_text + decoded)[-300:]
    morse_pattern = ""
    return decoded


async def _publish_morse():
    await to_uis({"type": "morse", "text": morse_text, "pattern": morse_pattern})
    await to_device("state", "thinking", "Morse input")
    screen_text = (morse_text[-40:] + " " + morse_pattern).strip() or "Morse ready"
    await to_device("reply", "thinking", screen_text)


def _cancel_morse_flush():
    global morse_flush_task
    task = morse_flush_task
    morse_flush_task = None
    if task and not task.done():
        task.cancel()


async def _flush_morse_after_pause():
    global morse_flush_task
    current_task = asyncio.current_task()
    try:
        await asyncio.sleep(MORSE_LETTER_GAP_MS / 1000)
        if device_mode == "morse" and _finish_morse_pattern():
            await _publish_morse()
    except asyncio.CancelledError:
        return
    finally:
        if morse_flush_task is current_task:
            morse_flush_task = None


async def _finish_morse():
    global morse_key_down_ms, morse_last_release_ms
    _cancel_morse_flush()
    decoded = _finish_morse_pattern()
    morse_key_down_ms = None
    morse_last_release_ms = None
    if decoded:
        await _publish_morse()


async def set_device_mode(mode: str):
    global device_mode, morse_text, morse_pattern, morse_key_down_ms, morse_last_release_ms
    if mode not in DEVICE_MODES:
        logger.warning("Ignoring unsupported device mode: %s", mode)
        return
    if mode == device_mode:
        await to_device("mode", "neutral", device_mode)
        return
    if device_mode == "morse":
        await _finish_morse()
    if mode == "morse":
        _cancel_morse_flush()
        morse_text = ""
        morse_pattern = ""
        morse_key_down_ms = None
        morse_last_release_ms = None
        await _publish_morse()
    device_mode = mode
    await to_device("mode", "neutral", device_mode)
    await to_uis({"type": "mode", "mode": device_mode})


async def handle_morse_key(kind: str, value: str):
    global morse_pattern, morse_text, morse_key_down_ms, morse_last_release_ms, morse_flush_task
    if device_mode != "morse":
        return
    try:
        stamp = int(value) & 0xFFFFFFFF
    except ValueError:
        logger.warning("Ignoring invalid Morse timestamp: %r", value)
        return

    if kind == "morse_down":
        _cancel_morse_flush()
        if morse_key_down_ms is not None:
            return
        if morse_last_release_ms is not None:
            gap = (stamp - morse_last_release_ms) & 0xFFFFFFFF
            if gap >= MORSE_LETTER_GAP_MS:
                _finish_morse_pattern()
                if gap >= MORSE_WORD_GAP_MS and morse_text and not morse_text.endswith(" "):
                    morse_text = (morse_text + " ")[-300:]
        morse_key_down_ms = stamp
        return

    if kind != "morse_up" or morse_key_down_ms is None:
        return
    duration = (stamp - morse_key_down_ms) & 0xFFFFFFFF
    morse_pattern += "." if duration < MORSE_DOT_DASH_MS else "-"
    morse_key_down_ms = None
    morse_last_release_ms = stamp
    morse_flush_task = asyncio.create_task(_flush_morse_after_pause())
    await _publish_morse()


async def clear_morse():
    global morse_text, morse_pattern, morse_key_down_ms, morse_last_release_ms
    _cancel_morse_flush()
    morse_text = ""
    morse_pattern = ""
    morse_key_down_ms = None
    morse_last_release_ms = None
    await _publish_morse()


MUSIC_ACTIONS = {
    "previous": "Previous track",
    "toggle": "Play / pause",
    "next": "Next track",
}


async def handle_music(action: str):
    label = MUSIC_ACTIONS.get(action)
    if not label:
        logger.warning("Ignoring unsupported music action: %s", action)
        return
    await log("you", f"Music request: {label}")
    await log("bot", "No music player is configured yet.", "thinking")
    await to_device("reply", "thinking", "No music player configured")


async def handle_cmd(name: str):
    legacy_actions = {
        "music_prev": "previous",
        "music_play": "toggle",
        "music_next": "next",
    }
    action = legacy_actions.get(name)
    if action:
        await handle_music(action)
    else:
        logger.info("Ignoring legacy device command: %s", name)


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
    await to_device("mode", "neutral", device_mode)
    try:
        while True:
            kind, _, rest = (await ws.receive_text()).partition("|")
            if kind == "hello":
                await to_device("mode", "neutral", device_mode)
            elif kind == "morse_down" or kind == "morse_up":
                await handle_morse_key(kind, rest)
            elif kind == "ptt_start" and device_mode == "ai":
                await log("esp", "Push-to-talk pressed", "listening")
                await to_device("state", "listening", "Listening")
            elif kind == "ptt_stop" and device_mode == "ai":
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
    await ws.send_text(json.dumps({
        "type": "init",
        "online": device is not None,
        "history": history,
        "mode": device_mode,
        "morse_text": morse_text,
        "morse_pattern": morse_pattern,
    }))
    try:
        while True:
            m = json.loads(await ws.receive_text())
            if not isinstance(m, dict):
                continue
            face = m.get("face", "neutral")
            face = face if face in FACES else "neutral"
            if m.get("type") == "say":
                await handle_text(str(m.get("text", ""))[:300])
            elif m.get("type") == "mode":
                await set_device_mode(str(m.get("mode", "")))
            elif m.get("type") == "music":
                await handle_music(str(m.get("action", "")))
            elif m.get("type") == "morse_finish":
                await set_device_mode("ai")
            elif m.get("type") == "morse_clear":
                await clear_morse()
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
<meta name="viewport" content="width=device-width,initial-scale=1"><title>ESP32 Tasks</title>
<style>
:root{--bg:#eef1f4;--ink:#1b2430;--mute:#5d6b7a;--line:#d3dae1;--acc:#0b6e99;--soft:#e8f3f8;--ok:#1b7a43;--bad:#b3261e}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 system-ui,sans-serif}
header,.tabs,.panel{padding:14px 16px}header{background:#fff;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;align-items:center}
h1{margin:0;font-size:19px}.dot{display:inline-block;width:10px;height:10px;border-radius:50%;background:var(--bad);margin-right:6px}.dot.on{background:var(--ok)}
.tabs,.row{display:flex;gap:8px;flex-wrap:wrap}.tabs{padding-bottom:0}button{font:inherit;font-weight:600;border:0;border-radius:10px;padding:10px 14px;background:var(--acc);color:#fff;min-height:44px}
button.alt{background:var(--soft);color:var(--acc)}.panel{max-width:760px;margin:auto}.card{background:#fff;border:1px solid var(--line);border-radius:12px;padding:14px;margin:10px 0}
#log{height:48vh;min-height:180px;overflow:auto}.m{margin:8px 0;padding:10px 12px;border-radius:12px;max-width:85%;background:#fff;border:1px solid var(--line)}
.m.you{margin-left:auto;background:var(--soft)}.m.esp{color:var(--mute);font-size:14px}.m small{color:var(--mute)}
input{width:100%;font:inherit;border:1px solid var(--line);border-radius:10px;padding:12px;margin:8px 0}
.note{color:var(--mute);font-size:14px}.result{min-height:2em;font-size:20px;overflow-wrap:anywhere}
</style></head><body>
<header><h1>ESP32 Tasks</h1><div id="st"><span class="dot"></span>ESP32 offline</div></header>
<nav class="tabs"><button class="alt" data-tab="ai">AI Bot</button><button class="alt" data-tab="music">Music</button><button class="alt" data-tab="morse">Morse</button></nav>
<main>
<section class="panel" id="ai">
  <div class="card" id="log"></div>
  <div class="card"><input id="t" placeholder="Say something to the bot" maxlength="300"><button id="send">Send</button></div>
  <div class="card"><div class="note">Mood reactions are generated by Python and streamed to the ESP32 OLED.</div><div class="row" id="faces"></div></div>
</section>
<section class="panel" id="music" hidden>
  <div class="card"><h2>Music</h2><div class="row">
    <button class="alt" data-music="previous">Previous</button><button data-music="toggle">Play / pause</button><button class="alt" data-music="next">Next</button>
  </div><p class="note">Requests go to Python. Playback needs a music player integration, which is not configured.</p></div>
</section>
<section class="panel" id="morse" hidden>
  <div class="card"><h2>Morse reader</h2><p class="note">Start Morse, then tap D27 for dots and hold for dashes. Python decodes the timing.</p>
    <div class="row"><button id="morseStart">Start</button><button class="alt" id="morseFinish">Finish</button><button class="alt" id="morseClear">Clear</button></div>
    <p id="morseText" class="result"></p><p id="morsePattern" class="note"></p>
  </div>
</section>
</main>
<script>
const $=s=>document.querySelector(s);let ws;
function send(m){if(!ws||ws.readyState!==WebSocket.OPEN){$('#st').textContent='Connecting to Python server…';return false;}ws.send(JSON.stringify(m));return true;}
function online(o){$('#st').innerHTML='<span class="dot'+(o?' on':'')+'"></span>ESP32 '+(o?'online':'offline');}
function setMode(m){document.querySelectorAll('[data-tab]').forEach(b=>b.classList.toggle('alt',b.dataset.tab!==m));}
function showTab(id){document.querySelectorAll('.panel').forEach(p=>p.hidden=p.id!==id);setMode(id);}
function add(x){const d=document.createElement('div');d.className='m '+x.who;d.textContent=x.text;if(x.face&&x.who==='bot'){const s=document.createElement('small');s.textContent='  ('+x.face+')';d.appendChild(s);}$('#log').appendChild(d);$('#log').scrollTop=$('#log').scrollHeight;}
function updateMorse(m){$('#morseText').textContent=m.text||'';$('#morsePattern').textContent=m.pattern?'Current code: '+m.pattern:'';}
document.querySelectorAll('[data-tab]').forEach(b=>b.onclick=()=>showTab(b.dataset.tab));
['happy','sad','thinking','surprised','sleepy','neutral'].forEach(f=>{const b=document.createElement('button');b.className='alt';b.textContent=f;b.onclick=()=>send({type:'face',face:f});$('#faces').appendChild(b);});
document.querySelectorAll('[data-music]').forEach(b=>b.onclick=()=>send({type:'music',action:b.dataset.music}));
$('#send').onclick=()=>{const text=$('#t').value.trim();if(text&&send({type:'say',text:text})){ $('#t').value=''; }};
$('#t').onkeydown=e=>{if(e.key==='Enter')$('#send').click();};
$('#morseStart').onclick=()=>send({type:'mode',mode:'morse'});
$('#morseFinish').onclick=()=>send({type:'morse_finish'});
$('#morseClear').onclick=()=>send({type:'morse_clear'});
function connect(){
  const pw=sessionStorage.pw||'';
  ws=new WebSocket((location.protocol==='https:'?'wss://':'ws://')+location.host+'/ws/ui?pw='+encodeURIComponent(pw));
  ws.onopen=()=>online(false);
  ws.onmessage=e=>{
    const m=JSON.parse(e.data);
    if(m.type==='init'){online(m.online);$('#log').replaceChildren();m.history.forEach(add);updateMorse({text:m.morse_text,pattern:m.morse_pattern});showTab('ai');}
    else if(m.type==='device')online(m.online);
    else if(m.type==='log')add(m);
    else if(m.type==='morse')updateMorse(m);
    else if(m.type==='mode')$('#morseStart').textContent=m.mode==='morse'?'Morse active':'Start';
  };
  ws.onclose=e=>{if(e.code===4401){const p=prompt('Password');if(p!==null){sessionStorage.pw=p;connect();}}else setTimeout(connect,2000);};
}
connect();
</script></body></html>"""

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
