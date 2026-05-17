"""
proxy.py — Tubes Jarkom (Modul 8) — Proxy Server.

Tugas:
  - Menerima HTTP request dari client (port 8080, TCP)
  - Cek cache lokal (folder ./cache/) berdasar URL hash
      * HIT  → kirim langsung dari cache (log HIT)
      * MISS → forward ke web server (default 127.0.0.1:8000), simpan,
               lalu kirim ke client (log MISS)
  - Error mapping: koneksi ke upstream gagal → 502 Bad Gateway,
                   timeout upstream            → 504 Gateway Timeout
  - Konkurensi: thread-per-connection, cache dilindungi threading.Lock
"""

import argparse
import hashlib
import os
import socket
import threading
import time
from datetime import datetime


LISTEN_HOST = "0.0.0.0"
LISTEN_PORT = 8080
DEFAULT_UPSTREAM_HOST = "127.0.0.1"
DEFAULT_UPSTREAM_PORT = 8000
UPSTREAM_TIMEOUT = 5.0
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")

_log_lock = threading.Lock()
_cache_lock = threading.Lock()


def log(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _log_lock:
        print(f"[{ts}] {msg}", flush=True)


# ---------- Cache ----------

def cache_path_for(method: str, url_path: str) -> str:
    key = f"{method.upper()} {url_path}".encode("utf-8")
    h = hashlib.sha256(key).hexdigest()
    return os.path.join(CACHE_DIR, h)


def read_cache(path: str):
    with _cache_lock:
        if os.path.isfile(path):
            with open(path, "rb") as f:
                return f.read()
    return None


def write_cache(path: str, data: bytes) -> None:
    with _cache_lock:
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)  # atomic rename → cegah cache korup di tengah jalan


# ---------- HTTP helpers ----------

def build_error_response(status_line: str, message: str) -> bytes:
    body = f"<h1>{status_line}</h1><p>{message}</p>".encode("utf-8")
    return (
        f"HTTP/1.1 {status_line}\r\n"
        f"Content-Type: text/html; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\n"
        f"Connection: close\r\n"
        f"Server: TubesJarkom-Proxy/1.0\r\n"
        "\r\n"
    ).encode("utf-8") + body


def recv_request_headers(conn: socket.socket):
    """Baca sampai akhir header HTTP. Return (raw_bytes, request_line)."""
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(4096)
        if not chunk:
            break
        data += chunk
        if len(data) > 65536:
            break
    if not data:
        return None, None
    headers_part = data.split(b"\r\n\r\n", 1)[0]
    request_line = headers_part.split(b"\r\n", 1)[0].decode("utf-8", errors="replace")
    return data, request_line


def parse_status_code(resp_bytes: bytes):
    try:
        status_line = resp_bytes.split(b"\r\n", 1)[0].decode("utf-8", errors="replace")
        tokens = status_line.split()
        if len(tokens) >= 2 and tokens[1].isdigit():
            return int(tokens[1])
    except Exception:
        pass
    return None


def forward_to_upstream(host: str, port: int, raw_request: bytes) -> bytes:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(UPSTREAM_TIMEOUT)
    try:
        s.connect((host, port))
        s.sendall(raw_request)
        try:
            s.shutdown(socket.SHUT_WR)  # sinyal end-of-request ke upstream
        except OSError:
            pass
        chunks = []
        while True:
            chunk = s.recv(8192)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        s.close()


# ---------- Client handler ----------

def handle_client(conn: socket.socket, addr, upstream_host: str, upstream_port: int) -> None:
    client_ip, client_port = addr
    t0 = time.time()
    try:
        conn.settimeout(5.0)
        raw, request_line = recv_request_headers(conn)
        if not raw or not request_line:
            return

        parts = request_line.split()
        if len(parts) < 3:
            conn.sendall(build_error_response("400 Bad Request", "Malformed request line"))
            log(f"{client_ip}:{client_port}  \"{request_line}\"  400  -")
            return
        method, url_path, _http_ver = parts[0], parts[1], parts[2]
        method_u = method.upper()

        # Cache HIT? (hanya untuk GET)
        cached = None
        cache_key = cache_path_for(method_u, url_path)
        if method_u == "GET":
            cached = read_cache(cache_key)

        if cached is not None:
            conn.sendall(cached)
            dt = (time.time() - t0) * 1000
            log(f"{client_ip}:{client_port}  {method_u} {url_path}  HIT   {dt:7.2f} ms")
            return

        # Cache MISS → forward
        try:
            response = forward_to_upstream(upstream_host, upstream_port, raw)
        except socket.timeout:
            conn.sendall(build_error_response(
                "504 Gateway Timeout",
                f"Upstream {upstream_host}:{upstream_port} timeout",
            ))
            dt = (time.time() - t0) * 1000
            log(f"{client_ip}:{client_port}  {method_u} {url_path}  504  {dt:7.2f} ms")
            return
        except (ConnectionRefusedError, OSError) as e:
            conn.sendall(build_error_response(
                "502 Bad Gateway",
                f"Cannot reach upstream {upstream_host}:{upstream_port} ({e})",
            ))
            dt = (time.time() - t0) * 1000
            log(f"{client_ip}:{client_port}  {method_u} {url_path}  502  {dt:7.2f} ms  ({e})")
            return

        if not response:
            conn.sendall(build_error_response("502 Bad Gateway", "Empty upstream response"))
            dt = (time.time() - t0) * 1000
            log(f"{client_ip}:{client_port}  {method_u} {url_path}  502  {dt:7.2f} ms  (empty)")
            return

        status = parse_status_code(response)
        # cache hanya untuk GET 200 OK
        if method_u == "GET" and status == 200:
            try:
                write_cache(cache_key, response)
            except OSError as e:
                log(f"cache write fail for {url_path}: {e}")

        conn.sendall(response)
        dt = (time.time() - t0) * 1000
        tag = "MISS" if method_u == "GET" else "PASS"
        log(f"{client_ip}:{client_port}  {method_u} {url_path}  {tag}  status={status}  {dt:7.2f} ms")
    except socket.timeout:
        try:
            conn.sendall(build_error_response("408 Request Timeout", "Client read timeout"))
        except OSError:
            pass
    except Exception as e:
        log(f"{client_ip}:{client_port}  proxy error: {e}")
        try:
            conn.sendall(build_error_response("500 Internal Server Error", str(e)))
        except OSError:
            pass
    finally:
        try:
            conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        conn.close()


def run_proxy(host: str, port: int, upstream_host: str, upstream_port: int) -> None:
    os.makedirs(CACHE_DIR, exist_ok=True)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(64)
    log(f"Proxy listening on {host}:{port}  →  upstream {upstream_host}:{upstream_port}")
    log(f"Cache dir : {CACHE_DIR}")
    try:
        while True:
            conn, addr = srv.accept()
            t = threading.Thread(
                target=handle_client,
                args=(conn, addr, upstream_host, upstream_port),
                name=f"proxy-{addr[0]}:{addr[1]}", daemon=True,
            )
            t.start()
    finally:
        srv.close()


def main() -> None:
    ap = argparse.ArgumentParser(description="Tubes Jarkom — Proxy + Cache.")
    ap.add_argument("--host", default=LISTEN_HOST)
    ap.add_argument("--port", type=int, default=LISTEN_PORT)
    ap.add_argument("--upstream-host", default=DEFAULT_UPSTREAM_HOST,
                    help="Alamat web server tujuan (default 127.0.0.1).")
    ap.add_argument("--upstream-port", type=int, default=DEFAULT_UPSTREAM_PORT,
                    help="Port web server tujuan (default 8000).")
    args = ap.parse_args()

    try:
        run_proxy(args.host, args.port, args.upstream_host, args.upstream_port)
    except KeyboardInterrupt:
        log("Shutting down proxy...")


if __name__ == "__main__":
    main()
