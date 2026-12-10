"""Browser-based virtual ESP32 HUB75 LED board emulator (zero external dependencies)."""

from __future__ import annotations

import argparse
import http.server
import socketserver
import webbrowser
from pathlib import Path

HTML_PATH = Path(__file__).with_name("emulator.html")


def make_handler(default_ws_url: str) -> type[http.server.BaseHTTPRequestHandler]:
    html_bytes = HTML_PATH.read_text(encoding="utf-8").replace(
        "__DEFAULT_WS_URL__", default_ws_url
    ).encode("utf-8")

    class EmulatorHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path not in ("/", "/index.html"):
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html_bytes)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(html_bytes)

        def log_message(self, format: str, *args: object) -> None:
            return  # Keep terminal output quiet

    return EmulatorHandler


class ReusableTCPServer(socketserver.TCPServer):
    allow_reuse_address = True


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Serve the HTML5 HUB75 LED board emulator (virtual ESP32 WebSocket client)."
    )
    parser.add_argument("--host", default="127.0.0.1", help="HTTP bind address (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8080, help="HTTP port (default: 8080).")
    parser.add_argument(
        "--ws-url",
        default="ws://127.0.0.1:8766",
        help="Default WebSocket server URL to connect to (default: ws://127.0.0.1:8766).",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not automatically open the emulator URL in a browser.",
    )
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    handler = make_handler(args.ws_url)
    with ReusableTCPServer((args.host, args.port), handler) as httpd:
        print(f"Hypestar LED Board Emulator running at {url}", flush=True)
        print(f"Default WebSocket target: {args.ws_url}", flush=True)
        print("Press Ctrl+C to stop.", flush=True)
        if not args.no_open:
            webbrowser.open(url)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nEmulator stopped.")


if __name__ == "__main__":
    main()
