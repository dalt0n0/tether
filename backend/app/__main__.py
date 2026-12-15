"""Container entry point: `python -m app`.

Serves HTTPS on the backend port too when TLS_CERT_FILE and TLS_KEY_FILE are set, so the hop from the
reverse proxy to Tether is encrypted (the proxy pins this certificate; see deploy/traefik-tether.yaml).
"""
import os
import ssl

import uvicorn


def main() -> None:
    cert, key = os.environ.get("TLS_CERT_FILE", ""), os.environ.get("TLS_KEY_FILE", "")
    tls = {}
    if cert and key:
        tls = {"ssl_certfile": cert, "ssl_keyfile": key, "ssl_version": ssl.PROTOCOL_TLS_SERVER,
               "ssl_ciphers": "ECDHE+AESGCM:ECDHE+CHACHA20"}  # TLS 1.2+ (Python default), forward secrecy only
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, proxy_headers=True,
                forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1"),
                server_header=False, ws_max_size=4 * 1024 * 1024, **tls)


if __name__ == "__main__":
    main()
