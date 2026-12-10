"""Step 3 host-side TCP test listener (automated alternative to `nc -l <ip> 3333`)."""

from __future__ import annotations

import argparse
import socket


def main() -> None:
    parser = argparse.ArgumentParser(description="Listen for the ESP32 Step 3 TCP greeting and reply.")
    parser.add_argument("--host", default="0.0.0.0", help="Bind IPv4 address (default: 0.0.0.0).")
    parser.add_argument("--port", type=int, default=3333, help="TCP port (default: 3333).")
    parser.add_argument("--reply", default="ok", help="Reply text sent back to the ESP32 (default: ok).")
    args = parser.parse_args()

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((args.host, args.port))
        srv.listen(1)
        print(f"Listening on {args.host}:{args.port} for ESP32 connection...", flush=True)

        conn, addr = srv.accept()
        with conn:
            print(f"Accepted connection from {addr[0]}:{addr[1]}", flush=True)
            data = conn.recv(1024)
            msg = data.decode("utf-8", errors="replace").strip()
            print(f"Received from ESP32: {msg!r}", flush=True)
            conn.sendall((args.reply + "\n").encode("utf-8"))
            print(f"Sent reply: {args.reply!r}", flush=True)


if __name__ == "__main__":
    main()
