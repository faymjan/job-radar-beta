#!/usr/bin/env python3
"""Local HTTPS reverse proxy for JobRadar Safari acceptance.

Listens on https://127.0.0.1:38443 and forwards all requests to
http://127.0.0.1:38081. Uses a self-signed certificate stored only on
this machine (never in Git). Production continues to enforce Secure,
HttpOnly, SameSite cookies; this proxy only provides the TLS layer so
Safari will store the Secure cookie on loopback.

Usage:
    python3 local_https_proxy.py

Certificate paths (mode 600, not in Git):
    ~/.config/jobradar/local-https-certs/jobradar-local.key
    ~/.config/jobradar/local-https-certs/jobradar-local.crt
"""

import http.server
import http.client
import ssl
import os
import sys
import urllib.parse

BACKEND_HOST = "127.0.0.1"
BACKEND_PORT = 38081
LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = 38443
CERT_DIR = os.path.expanduser("~/.config/jobradar/local-https-certs")
CERT_FILE = os.path.join(CERT_DIR, "jobradar-local.crt")
KEY_FILE = os.path.join(CERT_DIR, "jobradar-local.key")

HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade",
}


class ProxyHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _proxy(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else None

        conn = http.client.HTTPConnection(BACKEND_HOST, BACKEND_PORT, timeout=60)
        headers = {}
        for key, val in self.headers.items():
            if key.lower() in HOP_BY_HOP:
                continue
            headers[key] = val
        headers["Host"] = f"{BACKEND_HOST}:{BACKEND_PORT}"

        conn.request(self.command, self.path, body=body, headers=headers)
        resp = conn.getresponse()
        resp_body = resp.read()

        self.send_response(resp.status, resp.reason)
        for key, val in resp.getheaders():
            if key.lower() in HOP_BY_HOP:
                continue
            self.send_header(key, val)
        self.send_header("Content-Length", str(len(resp_body)))
        self.end_headers()
        self.wfile.write(resp_body)
        conn.close()

    do_GET = _proxy
    do_POST = _proxy
    do_PUT = _proxy
    do_DELETE = _proxy
    do_PATCH = _proxy
    do_OPTIONS = _proxy
    do_HEAD = _proxy

    def log_message(self, fmt, *args):
        sys.stderr.write(f"[proxy] {self.address_string()} - {fmt % args}\n")


def main():
    if not os.path.exists(CERT_FILE) or not os.path.exists(KEY_FILE):
        print(f"证书不存在: {CERT_FILE} / {KEY_FILE}", file=sys.stderr)
        sys.exit(1)

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=CERT_FILE, keyfile=KEY_FILE)

    server = http.server.HTTPServer((LISTEN_HOST, LISTEN_PORT), ProxyHandler)
    server.socket = ctx.wrap_socket(server.socket, server_side=True)

    print(f"本地 HTTPS 反向代理: https://{LISTEN_HOST}:{LISTEN_PORT} -> http://{BACKEND_HOST}:{BACKEND_PORT}")
    print(f"证书: {CERT_FILE}")
    print("按 Ctrl+C 停止")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n停止代理")
        server.shutdown()


if __name__ == "__main__":
    main()
