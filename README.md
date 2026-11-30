# ESP32 Control Panel

A small ESP32-based control panel with an OLED, a phone-friendly web interface, and an optional Python/Groq chat server.

## Features and current limitations

- The ESP32 starts a Wi-Fi hotspot named `ESP32-Control` and serves its control page at `http://192.168.4.1`.
- The Wi-Fi page can scan for networks, connect to one, and configure the Python server address.
- The OLED displays connection status, bot replies, and a simple face.
- Text chat can use local rule-based replies or Groq when an API key is configured.
- The touch input on GPIO 27 reports push-to-talk start/stop, but audio recording and transcription are not implemented.
- Music and Morse controls currently provide interface/server feedback only; they do not play audio or decode Morse.

## Hardware

The sketch targets an **ESP32 Dev Module** and a 128×64 SSD1306 SPI OLED.

| OLED signal | ESP32 pin |
| --- | --- |
| MOSI / DIN | GPIO 23 |
| SCK / CLK | GPIO 18 |
| DC | GPIO 2 |
| RESET | GPIO 4 |
| CS | Not connected (`-1` in the sketch) |

Connect OLED power and ground according to the display module's specifications. For push-to-talk input, connect a touch wire to GPIO 27. Keep it untouched while the ESP32 starts so the sketch can calibrate the touch threshold.

## Flash the ESP32

1. Install the Arduino IDE and an ESP32 board package.
2. Install these Arduino libraries:
   - Adafruit GFX Library
   - Adafruit SSD1306
   - WebSockets by Markus Sattler
3. Open `esp32_control_panel_v2.ino`, select **ESP32 Dev Module**, choose the correct serial port, and upload.

The sketch also uses libraries included with the ESP32 Arduino core: WiFi, WebServer, DNSServer, and Preferences.

## Run the Python server

Python 3.10 or later is required. From the project directory, create and install into a virtual environment:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Create a local `.env` file in the project directory. It is ignored by Git; **do not put API keys in the sketch or commit them**.

```dotenv
GROQ_API_KEY=
GROQ_MODEL=llama-3.3-70b-versatile
DEVICE_TOKEN=changeme-device
UI_PASSWORD=
```

Add your Groq API key to `GROQ_API_KEY` to enable AI replies. With the key blank, the server uses its built-in rule-based replies. `GROQ_MODEL` is optional and defaults to `llama-3.3-70b-versatile`.

`DEVICE_TOKEN` must match the `DEVICE_TOKEN` value in `esp32_control_panel_v2.ino`. If you change it in `.env`, update the sketch and upload it again. `UI_PASSWORD` is optional; when non-empty, the server-hosted chat page prompts for it. An empty value leaves that page unprotected.

Start the server:

```powershell
.\.venv\Scripts\python.exe server.py
```

The server listens on port `8000` and all network interfaces. Keep the terminal open while using the panel.

## Connect the device and phone

1. Join the `ESP32-Control` hotspot (password: `12345678`). The control page may open automatically; otherwise visit `http://192.168.4.1`.
2. Open **WiFi setup**, scan for your network, select it, enter its password, and connect.
3. Find the computer's local-network IP address. In **AI server**, enter that address and port `8000`, then save.
4. Ensure the computer and ESP32 are connected to the same Wi-Fi network. The status page should report the server connection.
5. To use the server-hosted chat page from a phone on that same network, open `http://<computer-ip>:8000/`.

The ESP32 hotspot remains available while it joins the configured Wi-Fi network. The phone may need to switch between that hotspot and the home network to access the corresponding page.

## Render deployment

The Python server is deployed as a Render Web Service at <https://ai-robo-esp32.onrender.com>. The current service uses Render's free instance, which may spin down after inactivity.

For another deployment, use:

- **Build command:** `pip install -r requirements.txt`
- **Start command:** `uvicorn server:app --host 0.0.0.0 --port $PORT`
- **Environment variables:** add `GROQ_API_KEY`, `DEVICE_TOKEN`, and optionally `UI_PASSWORD` in Render's dashboard. Do not upload `.env`.

On a fresh firmware setup, the ESP32 defaults to `ai-robo-esp32.onrender.com` on port `443`. Join the ESP32 hotspot and configure Wi-Fi; the server address can be changed under **WiFi setup → AI server**. The firmware uses TLS with CA verification on port 443 and waits for the system clock to synchronize; other ports use plain WebSocket for local development. Previously saved server settings are preserved.

## Security notes

- The hotspot password (`12345678`) and device token (`changeme-device`) are development defaults. Change them before using the device in an untrusted setting; if you change the token, keep the server and firmware values in sync.
- The Python server binds to `0.0.0.0` so the ESP32 and phone can reach it. Use it only on a trusted network, and set `UI_PASSWORD` if the server-hosted chat page should require a password.
- Keep `.env` private. If an API key is exposed, revoke it and use a newly generated key.

## Troubleshooting

- **Server does not start:** activate/use `.venv` and reinstall with `python -m pip install -r requirements.txt`.
- **ESP32 cannot reach the server:** verify both devices are on the same Wi-Fi, the configured computer IP and port are correct, and the computer firewall allows incoming connections on port `8000`.
- **Only basic replies are available:** confirm `GROQ_API_KEY` is set in `.env`, then restart the Python server.
- **OLED is blank:** check the SPI wiring and that the Adafruit SSD1306 and GFX libraries are installed.
