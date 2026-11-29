#!/usr/bin/env bash
set -e

if [ -n "$TAILSCALE_AUTHKEY" ] && [ -n "$TAILSCALE_EXIT_NODE" ]; then
  tailscaled --tun=userspace-networking --socks5-server=localhost:1055 --outbound-http-proxy-listen=localhost:1055 &
  sleep 2
  tailscale up --authkey="$TAILSCALE_AUTHKEY" --exit-node="$TAILSCALE_EXIT_NODE" --accept-dns=false --hostname="showdrop-render"
fi

exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"