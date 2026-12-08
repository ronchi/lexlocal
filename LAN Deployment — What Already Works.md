This is a deployment and licensing question rather than a code change, but it's important enough to address thoroughly.

---

## LAN Deployment — What Already Works

The app already has everything needed for basic LAN use. You launch it with:

```bash
python app.py --lan --port 7860
```

The `--lan` flag binds to `0.0.0.0` so any device on the network can reach it at `http://<server-ip>:7860`. The Settings tab shows the LAN URL automatically.

---

## What Needs Attention for Reliable Production Use

### 1. Concurrency
Gradio runs a single Python process. Multiple users can connect simultaneously, but **long-running operations** (ingestion, CourtListener downloads, LLM inference) block each other because Ollama processes one request at a time. For a small team (2–5 attorneys) this is usually acceptable — they'll queue naturally. For larger teams, you'd want to run multiple Ollama instances or use a queue. No code changes required for small teams.

### 2. Authentication
Right now anyone on the LAN can access the app with no login. Gradio has built-in basic auth — one line change in `app.py`:

```python
demo.launch(
    server_name=host,
    server_port=args.port,
    auth=[("attorney1", "password1"), ("attorney2", "password2")],
    auth_message="Access to Justice — Please log in",
    ...
)
```

For more serious access control, put an nginx reverse proxy in front and handle auth there.

### 3. Ollama Must Be Running First
The app assumes Ollama is reachable at its configured URL. On the server, Ollama should be started as its own service before the app starts.

### 4. The `--share` Flag
Do **not** use `--share` in production — that tunnels your app through Gradio's public servers, which would send client data outside your network.

---

## Auto-Restart After Shutdown or Power Failure

### On Linux (systemd — recommended)

Create `/etc/systemd/system/access-to-justice.service`:

```ini
[Unit]
Description=Access to Justice Legal AI
After=network.target ollama.service
Wants=ollama.service

[Service]
Type=simple
User=youruser
WorkingDirectory=/path/to/access_to_justice
ExecStart=/path/to/access_to_justice/bin/python app.py --lan --port 7860
Restart=always
RestartSec=10
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
```

Then:
```bash
sudo systemctl daemon-reload
sudo systemctl enable access-to-justice   # start on boot
sudo systemctl start access-to-justice    # start now
sudo journalctl -u access-to-justice -f   # watch logs
```

### On macOS (launchd)

Create `~/Library/LaunchAgents/com.atj.app.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>             <string>com.atj.app</string>
    <key>ProgramArguments</key>
    <array>
        <string>/path/to/bin/python</string>
        <string>/path/to/app.py</string>
        <string>--lan</string>
        <string>--port</string>  <string>7860</string>
    </array>
    <key>WorkingDirectory</key>  <string>/path/to/access_to_justice</string>
    <key>RunAtLoad</key>         <true/>
    <key>KeepAlive</key>         <true/>
    <key>StandardOutPath</key>   <string>/tmp/atj.log</string>
    <key>StandardErrorPath</key> <string>/tmp/atj-err.log</string>
</dict>
</plist>
```

```bash
launchctl load ~/Library/LaunchAgents/com.atj.app.plist
```

---

## Licensing Summary

| Component | License | Notes |
|---|---|---|
| Gradio | Apache 2.0 | ✓ Free for commercial/internal use |
| LlamaIndex | MIT | ✓ No restrictions |
| LangChain | MIT | ✓ No restrictions |
| LanceDB | Apache 2.0 | ✓ Free for commercial/internal use |
| Ollama | MIT | ✓ No restrictions |
| Docling | MIT | ✓ No restrictions |
| EasyOCR | Apache 2.0 | ✓ No restrictions |
| httpx | BSD | ✓ No restrictions |
| **PyMuPDF (fitz)** | **AGPL 3.0** | ⚠️ See below |
| CourtListener API | Free (ToS) | ✓ Free for legal research; requires attribution; token required for production volume |

### The PyMuPDF / AGPL Issue

PyMuPDF is the only component with a potentially complicated license. AGPL requires that if you run the software as a **network service** and users interact with it over a network, you must make the **complete source code** available to those users.

**For your situation** (attorneys at the same firm accessing a LAN server), this is almost certainly fine — you can share the source internally without issue, and AGPL is primarily aimed at preventing companies from taking open-source code, running it as a SaaS product, and never releasing their modifications.

If you want to be completely clean, you have two options:
1. Purchase a [PyMuPDF commercial license](https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright) (~$700/year for a small team) — eliminates the AGPL obligation
2. Replace PyMuPDF with `pypdf` (MIT licensed) for native text extraction — you'd lose the OCR fallback path, but most CourtListener PDFs have native text layers and wouldn't need it

---

## Summary Recommendation

For a small law firm on a LAN with no external exposure:

1. **Run as-is** with `--lan` — it works today
2. **Add basic auth** — one-line change, keeps unauthorized users out
3. **Set up systemd/launchd** for auto-restart — copy the template above
4. **PyMuPDF licensing** — for internal use you're fine; buy the commercial license if your firm wants belt-and-suspenders compliance
5. **No internet required** after setup — everything runs locally, which is exactly right for a legal practice handling confidential client files