import os
import json
import uuid
import time
import threading
import base64 as _b64
from flask import Flask, request, jsonify, Response, send_from_directory

app = Flask(__name__)

ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "change-this-token")

clients = {}   # client_id -> {"last_seen": float, "queue": [...]}
results = {}   # command_id -> {"done": bool, ...}
lock = threading.Lock()


def new_client():
    return {"last_seen": time.time(), "queue": []}


@app.after_request
def cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Admin-Token"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return resp


@app.route("/admin/send", methods=["OPTIONS"])
@app.route("/admin/clients", methods=["OPTIONS"])
@app.route("/admin/result/<x>", methods=["OPTIONS"])
@app.route("/admin/upload", methods=["OPTIONS"])
def _preflight(x=None):
    return ("", 204)


# ================= CLIENT ENDPOINTS =================

@app.route("/register", methods=["POST"])
def register():
    data = request.get_json(force=True) or {}
    cid = data.get("client_id") or str(uuid.uuid4())
    with lock:
        clients.setdefault(cid, new_client())
        clients[cid]["last_seen"] = time.time()
    return jsonify({"client_id": cid})


@app.route("/poll", methods=["GET"])
def poll():
    cid = request.args.get("client_id")
    with lock:
        if cid not in clients:
            return jsonify({"command": None, "error": "unknown"}), 404
        clients[cid]["last_seen"] = time.time()
        q = clients[cid]["queue"]
        cmd = q.pop(0) if q else None
    return jsonify({"command": cmd})


@app.route("/result", methods=["POST"])
def result():
    data = request.get_json(force=True) or {}
    cid = data.get("command_id")
    if cid:
        with lock:
            results[cid] = {
                "done": True,
                "type": data.get("type"),
                "data": data.get("data"),
                "err": data.get("err"),
                "filename": data.get("filename"),
            }
    return jsonify({"ok": True})


# ================= ADMIN ENDPOINTS =================

def admin_ok():
    return request.headers.get("X-Admin-Token") == ADMIN_TOKEN


@app.route("/admin/clients")
def admin_clients():
    if not admin_ok():
        return jsonify({"error": "unauth"}), 403
    with lock:
        now = time.time()
        return jsonify({
            cid: {
                "last_seen": c["last_seen"],
                "ago": round(now - c["last_seen"], 1),
                "pending": len(c["queue"]),
            }
            for cid, c in clients.items()
        })


@app.route("/admin/send", methods=["POST"])
def admin_send():
    if not admin_ok():
        return jsonify({"error": "unauth"}), 403
    d = request.get_json(force=True) or {}
    cid = d.get("client_id")
    cmd = d.get("cmd")
    arg = d.get("arg", "")
    if cid not in clients:
        return jsonify({"error": "unknown client"}), 404
    cmd_id = str(uuid.uuid4())
    with lock:
        clients[cid]["queue"].append({"id": cmd_id, "cmd": cmd, "arg": arg})
        results[cmd_id] = {"done": False}
    return jsonify({"command_id": cmd_id})


@app.route("/admin/result/<cmd_id>")
def admin_result(cmd_id):
    if not admin_ok():
        return jsonify({"error": "unauth"}), 403
    r = results.get(cmd_id)
    if not r:
        return jsonify({"error": "not found"}), 404
    return jsonify(r)


@app.route("/admin/upload", methods=["POST"])
def admin_upload():
    if not admin_ok():
        return jsonify({"error": "unauth"}), 403
    cid = request.form.get("client_id")
    remote = request.form.get("remote_path")
    f = request.files.get("file")
    if cid not in clients:
        return jsonify({"error": "unknown client"}), 404
    if not remote or not f:
        return jsonify({"error": "missing remote_path or file"}), 400
    data = _b64.b64encode(f.read()).decode()
    cmd_id = str(uuid.uuid4())
    with lock:
        clients[cid]["queue"].append({
            "id": cmd_id, "cmd": "upload", "arg": remote, "data": data,
        })
        results[cmd_id] = {"done": False}
    return jsonify({"command_id": cmd_id, "size": len(data)})


@app.route("/admin/download/<cmd_id>")
def admin_download(cmd_id):
    r = results.get(cmd_id)
    if not r or not r.get("done"):
        return jsonify({"error": "not done"}), 404
    b64 = r.get("data") or ""
    if not b64:
        return jsonify({"error": "empty payload"}), 400
    try:
        raw = _b64.b64decode(b64)
    except Exception:
        return jsonify({"error": "bad base64"}), 400
    fname = r.get("filename") or f"file_{cmd_id[:8]}.bin"
    return Response(raw, mimetype="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


# ================= PANEL + HEALTH =================

@app.route("/")
def panel():
    return send_from_directory(".", "panel.html")


@app.route("/health")
def health():
    return "ok", 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))