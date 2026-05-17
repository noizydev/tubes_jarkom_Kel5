"""
client.py — Tubes Jarkom (Modul 8) — Client.

Dua mode:
  python client.py -mode tcp   → HTTP GET via proxy (default 127.0.0.1:8080)
  python client.py -mode udp   → UDP pinger ke server (default 127.0.0.1:9000),
                                 min. 10 paket, hitung RTT min/avg/max,
                                 packet loss %, jitter (σ ΔRTT), throughput.

Catatan: client TIDAK menghubungi web server secara langsung — semua HTTP
melewati proxy (kepatuhan topologi Client → Proxy → Server).
"""

import argparse
import socket
import statistics
import time


def http_get_via_proxy(proxy_host: str, proxy_port: int, path: str) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(10.0)
    t0 = time.time()
    try:
        sock.connect((proxy_host, proxy_port))
    except (ConnectionRefusedError, OSError) as e:
        print(f"[!] Tidak dapat tersambung ke proxy {proxy_host}:{proxy_port} → {e}")
        sock.close()
        return

    req = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {proxy_host}:{proxy_port}\r\n"
        f"User-Agent: TubesJarkom-Client/1.0\r\n"
        f"Accept: */*\r\n"
        f"Connection: close\r\n"
        "\r\n"
    ).encode("utf-8")
    sock.sendall(req)

    buf = b""
    try:
        while True:
            chunk = sock.recv(8192)
            if not chunk:
                break
            buf += chunk
    except socket.timeout:
        print("[!] Timeout menunggu response.")
        sock.close()
        return
    finally:
        sock.close()
    elapsed_ms = (time.time() - t0) * 1000

    if b"\r\n\r\n" not in buf:
        print("[!] Response tidak lengkap (header terpotong).")
        return

    headers_raw, body = buf.split(b"\r\n\r\n", 1)
    headers_text = headers_raw.decode("utf-8", errors="replace")
    lines = headers_text.split("\r\n")
    status_line = lines[0] if lines else "(no status)"

    print("=" * 64)
    print(f"GET {path}  via  {proxy_host}:{proxy_port}")
    print(f"{status_line}    (elapsed {elapsed_ms:.2f} ms)")
    print("-" * 64)
    for h in lines[1:]:
        if h.strip():
            print(f"  {h}")
    print("-" * 64)

    ctype = ""
    for h in lines[1:]:
        if h.lower().startswith("content-type:"):
            ctype = h.split(":", 1)[1].strip().lower()
            break
    text_like = ctype.startswith("text/") or "json" in ctype or "javascript" in ctype or "xml" in ctype
    if text_like or not ctype:
        print(body.decode("utf-8", errors="replace"))
    else:
        print(f"<{len(body)} byte biner — Content-Type: {ctype}>")
    print("=" * 64)


def udp_pinger(host: str, port: int, count: int, timeout: float, payload_size: int) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)

    rtts_ms = []
    lost = 0
    bytes_recv = 0

    print("=" * 64)
    print(f"UDP Ping → {host}:{port}   ({count} paket, timeout {timeout*1000:.0f} ms)")
    print("-" * 64)

    t_session_start = time.time()
    for seq in range(1, count + 1):
        ts = time.time()
        message = f"Ping {seq} {ts:.6f}"
        if payload_size > 0 and len(message) < payload_size:
            message = message + " " + ("X" * (payload_size - len(message) - 1))
        payload = message.encode("utf-8")

        t_send = time.time()
        try:
            sock.sendto(payload, (host, port))
            data, _ = sock.recvfrom(65535)
            t_recv = time.time()
            rtt = (t_recv - t_send) * 1000.0
            rtts_ms.append(rtt)
            bytes_recv += len(data)
            print(f"  seq={seq:<3}  size={len(data):<5}  rtt={rtt:8.2f} ms")
        except socket.timeout:
            lost += 1
            print(f"  seq={seq:<3}  Request timed out")
        except OSError as e:
            lost += 1
            print(f"  seq={seq:<3}  Error: {e}")
        time.sleep(0.05)  # jeda kecil supaya tidak satu-burst
    duration_s = time.time() - t_session_start
    sock.close()

    print("-" * 64)
    sent = count
    received = sent - lost
    loss_pct = (lost / sent) * 100.0 if sent else 0.0

    print("Statistik QoS:")
    print(f"  Sent         : {sent}")
    print(f"  Received     : {received}")
    print(f"  Lost         : {lost}  ({loss_pct:.2f}%)")
    if rtts_ms:
        rtt_min = min(rtts_ms)
        rtt_max = max(rtts_ms)
        rtt_avg = statistics.fmean(rtts_ms)
        if len(rtts_ms) >= 2:
            diffs = [abs(rtts_ms[i] - rtts_ms[i - 1]) for i in range(1, len(rtts_ms))]
            jitter = statistics.pstdev(diffs)
        else:
            jitter = 0.0
        throughput_kbps = (bytes_recv * 8 / 1000.0) / duration_s if duration_s > 0 else 0.0
        print(f"  RTT min/avg/max : {rtt_min:.2f} / {rtt_avg:.2f} / {rtt_max:.2f} ms")
        print(f"  Jitter (σ ΔRTT) : {jitter:.2f} ms")
        print(f"  Throughput   : {throughput_kbps:.2f} kbps "
              f"({bytes_recv} byte diterima / {duration_s:.2f} s)")
    else:
        print("  RTT min/avg/max : - (semua paket hilang)")
    print("=" * 64)


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Tubes Jarkom — Client (HTTP via Proxy / UDP QoS Pinger)."
    )
    ap.add_argument("-mode", choices=["tcp", "udp"], required=True,
                    help="tcp = HTTP GET via proxy; udp = QoS pinger ke server.")
    # TCP / HTTP
    ap.add_argument("--proxy-host", default="127.0.0.1")
    ap.add_argument("--proxy-port", type=int, default=8080)
    ap.add_argument("--path", default="/index.html",
                    help="Path HTTP yang diminta (default /index.html).")
    # UDP / QoS
    ap.add_argument("--server-host", default="127.0.0.1")
    ap.add_argument("--server-port", type=int, default=9000)
    ap.add_argument("--count", type=int, default=10,
                    help="Jumlah paket UDP (minimal 10 sesuai spek).")
    ap.add_argument("--timeout", type=float, default=1.0,
                    help="Timeout per paket UDP, dalam detik (default 1.0).")
    ap.add_argument("--payload-size", type=int, default=0,
                    help="Padding payload ke ukuran tetap (byte). 0 = tanpa padding.")
    args = ap.parse_args()

    if args.mode == "tcp":
        http_get_via_proxy(args.proxy_host, args.proxy_port, args.path)
    else:
        if args.count < 10:
            print("[!] Spesifikasi mensyaratkan minimal 10 paket — memaksa --count=10.")
            args.count = 10
        udp_pinger(args.server_host, args.server_port,
                   args.count, args.timeout, args.payload_size)


if __name__ == "__main__":
    main()
