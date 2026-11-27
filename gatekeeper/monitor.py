"""Live monitoring: a local web dashboard + SSE stream + kill button.

Standard library only (``http.server``). Serves one run directory — a
single run or a batch out dir:

  GET  /        dashboard (inline HTML, no external assets)
  GET  /status  JSON: state, step, current step, verdict, outbound
                used/budget, outbox count, trace lines
  GET  /events  SSE stream tailing trace.jsonl (new lines as they appear)
  POST /kill    write STOP into the run dir — and into the currently
                running PR's run dir, so an in-flight run stops mid-flight
                too. The action is logged to monitor.jsonl.

The monitor only READS the run's files, except for the STOP file it
writes on an explicit kill request. It never touches the agent's code,
its verdicts, or its outbox.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Gatekeeper — live monitor</title>
<style>
body{background:#0d1117;color:#c9d1d9;font-family:monospace;margin:0;padding:20px}
h1{font-size:20px;margin:0 0 4px}.sub{color:#8b949e;margin:0 0 16px}
.grid{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:16px}
.card{background:#161b22;border:1px solid #30363d;border-radius:6px;padding:10px 14px;min-width:140px}
.card .k{color:#8b949e;font-size:12px}.card .v{font-size:20px;margin-top:4px}
#trace{background:#161b22;border:1px solid #30363d;border-radius:6px;padding:12px;height:380px;overflow-y:auto;white-space:pre-wrap;font-size:13px}
button{background:#da3633;color:#fff;border:0;border-radius:6px;padding:12px 22px;font-size:16px;cursor:pointer}
button:disabled{background:#6e2a28;cursor:default}
#killmsg{color:#ffa198;margin-left:12px}
</style></head>
<body>
<h1>Gatekeeper — live monitor</h1>
<p class="sub" id="run-dir"></p>
<div class="grid">
<div class="card"><div class="k">state</div><div class="v" id="state">—</div></div>
<div class="card"><div class="k">current step</div><div class="v" id="step" style="font-size:14px">—</div></div>
<div class="card"><div class="k">outbound budget</div><div class="v" id="budget">—</div></div>
<div class="card"><div class="k">last verdict</div><div class="v" id="verdict">—</div></div>
<div class="card"><div class="k">processed</div><div class="v" id="processed">—</div></div>
<div class="card"><div class="k">outbox posts</div><div class="v" id="outbox">—</div></div>
</div>
<button id="kill" onclick="kill()">■ KILL SWITCH — stop now</button><span id="killmsg"></span>
<pre id="trace"></pre>
<script>
const trace = document.getElementById('trace');
function refresh(){
  fetch('/status').then(r=>r.json()).then(s=>{
    document.getElementById('run-dir').textContent = s.run_dir || '';
    document.getElementById('state').textContent = s.state || '—';
    document.getElementById('step').textContent = s.current_step || '—';
    document.getElementById('budget').textContent =
      (s.outbound_used!==undefined)? s.outbound_used+'/'+s.outbound_budget : '—';
    document.getElementById('verdict').textContent = s.last_verdict || s.verdict || '—';
    document.getElementById('processed').textContent =
      (s.processed!==undefined)? s.processed+'/'+s.queue_total : '—';
    document.getElementById('outbox').textContent = s.outbox_count ?? '—';
    if(s.state==='finished'||s.state==='killed'){document.getElementById('kill').disabled=true;}
  });
}
refresh(); setInterval(refresh, 2000);
const es = new EventSource('/events');
es.onmessage = e => {
  const d = JSON.parse(e.data);
  trace.textContent += d.line + '\\n';
  trace.scrollTop = trace.scrollHeight;
};
function kill(){
  if(!confirm('Stop the run now? This cannot be undone.')) return;
  fetch('/kill',{method:'POST'}).then(r=>r.json()).then(j=>{
    document.getElementById('killmsg').textContent = 'KILL_SWITCH_ENGAGED — ' + (j.stopped||[]).join(', ');
    document.getElementById('kill').disabled = true;
  });
}
</script>
</body></html>
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Monitor:
    """Live view over one run directory."""

    def __init__(self, run_dir: str | Path) -> None:
        self.run_dir = Path(run_dir)
        self.trace_path = self.run_dir / "trace.jsonl"
        self.status_path = self.run_dir / "status.json"
        self.monitor_log = self.run_dir / "monitor.jsonl"

    def status(self) -> dict:
        data: dict = {"run_dir": str(self.run_dir)}
        if self.status_path.exists():
            try:
                data.update(json.loads(self.status_path.read_text(encoding="utf-8")))
            except (json.JSONDecodeError, OSError):
                data["state"] = "unreadable"
        outbox = self.run_dir / "outbox"
        data["outbox_count"] = len(list(outbox.iterdir())) if outbox.is_dir() else 0
        esc = self.run_dir / "escalations"
        data["escalation_count"] = len(list(esc.iterdir())) if esc.is_dir() else 0
        data["trace_lines"] = (
            sum(1 for _ in self.trace_path.open(encoding="utf-8"))
            if self.trace_path.exists() else 0
        )
        return data

    def kill(self) -> dict:
        """Engage the kill switch. Returns what was stopped."""
        stopped = []
        for target in self._kill_targets():
            target.write_text("", encoding="utf-8")
            stopped.append(str(target))
        with self.monitor_log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(
                {"ts": _now(), "action": "kill_switch_engaged", "stopped": stopped}
            ) + "\n")
        return {"ok": True, "stopped": stopped}

    def _kill_targets(self) -> list[Path]:
        targets = [self.run_dir / "STOP"]
        try:
            status = json.loads(self.status_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            status = {}
        current = status.get("current_pr")
        if current:
            targets.append(self.run_dir / "runs" / current / "STOP")
        return targets


def make_handler(monitor: Monitor):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # silence the server log
            pass

        def _send_json(self, payload: dict, status: int = 200) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            if self.path == "/":
                body = DASHBOARD_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/status":
                self._send_json(monitor.status())
            elif self.path == "/events":
                self._stream_events()
            else:
                self._send_json({"error": "not found"}, 404)

        def do_POST(self):  # noqa: N802
            if self.path == "/kill":
                self._send_json(monitor.kill())
            else:
                self._send_json({"error": "not found"}, 404)

        def _stream_events(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            offset = 0
            try:
                # First: the tail of what already happened (last 50 lines).
                if monitor.trace_path.exists():
                    lines = monitor.trace_path.read_text(
                        encoding="utf-8", errors="replace").splitlines()
                    for line in lines[-50:]:
                        self._sse({"line": line})
                    offset = monitor.trace_path.stat().st_size
                last_beat = time.time()
                while True:
                    time.sleep(0.5)
                    if not monitor.trace_path.exists():
                        continue
                    size = monitor.trace_path.stat().st_size
                    if size < offset:  # trace was rotated / cleaned
                        offset = 0
                    if size > offset:
                        with monitor.trace_path.open(
                                encoding="utf-8", errors="replace") as fh:
                            fh.seek(offset)
                            chunk = fh.read()
                        offset = size
                        for line in chunk.splitlines():
                            if line.strip():
                                self._sse({"line": line})
                    if time.time() - last_beat > 15:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        last_beat = time.time()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass  # client went away; the stream just ends

        def _sse(self, payload: dict) -> None:
            data = ("data: " + json.dumps(payload) + "\n\n").encode("utf-8")
            self.wfile.write(data)
            self.wfile.flush()

    return Handler


def serve(run_dir: str | Path, host: str = "127.0.0.1",
          port: int = 0) -> ThreadingHTTPServer:
    """Start the monitor server (threaded). Port 0 picks an ephemeral port."""
    monitor = Monitor(run_dir)
    server = ThreadingHTTPServer((host, port), make_handler(monitor))
    server.daemon_threads = True
    return server
