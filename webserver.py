"""
webserver.py — Tubes Jarkom (Modul 8) — Komponen Web Server.

Menjalankan dua layanan secara paralel:
  1. HTTP/TCP server pada port 8000  (SOCK_STREAM, thread-per-connection)
  2. UDP echo server pada port 9000  (SOCK_DGRAM)

Aset HTML/resource dilayani dari direktori yang sama dengan file ini.
"""

import argparse
import os
import socket
import threading
import time
from datetime import datetime


TCP_HOST = "0.0.0.0"
TCP_PORT = 8000
UDP_HOST = "0.0.0.0"
UDP_PORT = 9000

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_INDEX = "index.html"

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".htm":  "text/html; charset=utf-8",
    ".css":  "text/css; charset=utf-8",
    ".js":   "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png":  "image/png",
    ".jpg":  "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif":  "image/gif",
    ".svg":  "image/svg+xml",
    ".ico":  "image/x-icon",
    ".txt":  "text/plain; charset=utf-8",
    ".pdf":  "application/pdf",
}

_log_lock = threading.Lock()


def log(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _log_lock:
        print(f"[{ts}] {msg}", flush=True)


# ---------- HTTP/TCP ----------

def guess_mime(path: str) -> str:
    _, ext = os.path.splitext(path.lower())
    return MIME_TYPES.get(ext, "application/octet-stream")


def build_response(status_line: str, body, content_type: str = "text/html; charset=utf-8") -> bytes:
    if isinstance(body, str):
        body = body.encode("utf-8")
    headers = (
        f"HTTP/1.1 {status_line}\r\n"
        f"Content-Type: {content_type}\r\n"
        f"Content-Length: {len(body)}\r\n"
        f"Connection: close\r\n"
        f"Server: TubesJarkom-WebServer/1.0\r\n"
        f"Date: {datetime.utcnow().strftime('%a, %d %b %Y %H:%M:%S GMT')}\r\n"
        "\r\n"
    ).encode("utf-8")
    return headers + body


def safe_resolve(url_path: str):
    """Map URL path -> file path on disk; tolak path traversal."""
    if "?" in url_path:
        url_path = url_path.split("?", 1)[0]
    rel = url_path.lstrip("/")
    if rel == "":
        rel = DEFAULT_INDEX
    abs_path = os.path.abspath(os.path.join(BASE_DIR, rel))
    # tetap berada di dalam BASE_DIR
    if abs_path != BASE_DIR and not abs_path.startswith(BASE_DIR + os.sep):
        return None
    return abs_path


def handle_http_client(conn: socket.socket, addr) -> None:
    client_ip, client_port = addr
    try:
        conn.settimeout(5.0)
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = conn.recv(4096)
            if not chunk:
                break
            data += chunk
            if len(data) > 65536:
                break

        if not data:
            return

        header_text = data.split(b"\r\n\r\n", 1)[0].decode("utf-8", errors="replace")
        request_line = header_text.split("\r\n", 1)[0]
        parts = request_line.split()
        if len(parts) < 3:
            conn.sendall(build_response("400 Bad Request", "<h1>400 Bad Request</h1>"))
            log(f"{client_ip}:{client_port}  \"{request_line}\"  400")
            return

        method, url_path, _http_ver = parts[0], parts[1], parts[2]
        if method.upper() != "GET":
            conn.sendall(build_response("405 Method Not Allowed",
                                        f"<h1>405 Method Not Allowed</h1><p>{method}</p>"))
            log(f"{client_ip}:{client_port}  {method} {url_path}  405")
            return

        file_path = safe_resolve(url_path)
        if file_path is None:
            conn.sendall(build_response("403 Forbidden", "<h1>403 Forbidden</h1>"))
            log(f"{client_ip}:{client_port}  GET {url_path}  403")
            return
        if not os.path.isfile(file_path):
            conn.sendall(build_response("404 Not Found",
                                        f"<h1>404 Not Found</h1><p>{url_path}</p>"))
            log(f"{client_ip}:{client_port}  GET {url_path}  404")
            return

        try:
            with open(file_path, "rb") as f:
                body = f.read()
            conn.sendall(build_response("200 OK", body, content_type=guess_mime(file_path)))
            log(f"{client_ip}:{client_port}  GET {url_path}  200  ({len(body)} bytes)")
        except OSError as e:
            conn.sendall(build_response("500 Internal Server Error",
                                        f"<h1>500 Internal Server Error</h1><p>{e}</p>"))
            log(f"{client_ip}:{client_port}  GET {url_path}  500  ({e})")
    except socket.timeout:
        log(f"{client_ip}:{client_port}  read timeout")
    except Exception as e:
        log(f"{client_ip}:{client_port}  error: {e}")
    finally:
        try:
            conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        conn.close()


def run_tcp_server(host: str, port: int) -> None:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(64)
    log(f"HTTP/TCP server listening on {host}:{port}  (serving from {BASE_DIR})")
    try:
        while True:
            conn, addr = srv.accept()
            t = threading.Thread(
                target=handle_http_client, args=(conn, addr),
                name=f"http-{addr[0]}:{addr[1]}", daemon=True,
            )
            t.start()
    finally:
        srv.close()


# ---------- UDP Echo ----------

def run_udp_echo(host: str, port: int) -> None:
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    log(f"UDP echo server listening on {host}:{port}")
    while True:
        try:
            payload, addr = srv.recvfrom(65535)
            srv.sendto(payload, addr)
            preview = payload[:60].decode("utf-8", errors="replace")
            log(f"UDP echo {addr[0]}:{addr[1]}  ({len(payload)} bytes)  '{preview}'")
        except Exception as e:
            log(f"UDP error: {e}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Tubes Jarkom — Web Server (HTTP/TCP + UDP Echo).")
    ap.add_argument("--host", default=TCP_HOST)
    ap.add_argument("--tcp-port", type=int, default=TCP_PORT)
    ap.add_argument("--udp-port", type=int, default=UDP_PORT)
    args = ap.parse_args()

    t_tcp = threading.Thread(target=run_tcp_server,
                             args=(args.host, args.tcp_port),
                             name="tcp-acceptor", daemon=True)
    t_udp = threading.Thread(target=run_udp_echo,
                             args=(args.host, args.udp_port),
                             name="udp-echo", daemon=True)
    t_tcp.start()
    t_udp.start()
    log("Server siap. Tekan Ctrl+C untuk berhenti.")
    try:
        while t_tcp.is_alive() and t_udp.is_alive():
            time.sleep(1)
    except KeyboardInterrupt:
        log("Shutting down web server...")


if __name__ == "__main__":
    main()
