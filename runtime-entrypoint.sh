#!/bin/sh

set -eu

RUNTIME_DIR=/tmp/floppy-runtime
RUNTIME_PORT_FILE="${RUNTIME_DIR}/server-port"
NGINX_TEMPLATE=/etc/nginx/nginx.conf.template
NGINX_IPV4=${RUNTIME_DIR}/nginx.conf
NGINX_IPV6=${RUNTIME_DIR}/nginx.ipv6.conf
NGINX_MCP=${RUNTIME_DIR}/nginx-mcp.conf

mkdir -p "$RUNTIME_DIR"
# The supervised MCP process runs as abc and creates its Unix socket here.
chown abc:abc "$RUNTIME_DIR" 2>/dev/null || true

case "${FLOPPY_MCP_HTTP_ENABLED:-false}" in
    true|TRUE|True|1|yes|YES) mcp_http_enabled=true ;;
    *) mcp_http_enabled=false ;;
esac
export FLOPPY_MCP_HTTP_ENABLED="$mcp_http_enabled"

server_port=$(
    python -m config.server_port --prepare-runtime \
        "$NGINX_TEMPLATE" \
        "$NGINX_IPV4" \
        "$NGINX_IPV6" \
        "$RUNTIME_PORT_FILE"
)

if [ -z "${FLOPPY_MCP_API_URL+x}" ]; then
    FLOPPY_MCP_API_URL="http://127.0.0.1:${server_port}"
    export FLOPPY_MCP_API_URL
fi

if [ "$mcp_http_enabled" = true ]; then
    cat >"$NGINX_MCP" <<'EOF'
location = /mcp {
    proxy_hide_header Referrer-Policy;
    proxy_pass http://unix:/tmp/floppy-runtime/mcp.sock;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Request-ID $request_id;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $http_x_forwarded_proto;
    proxy_buffering off;
    proxy_cache off;
    proxy_read_timeout 3600s;
    proxy_send_timeout 3600s;
    proxy_request_buffering off;
}
EOF
else
    cat >"$NGINX_MCP" <<'EOF'
location = /mcp {
    return 404;
}
EOF
fi

if [ -z "${FLOPPY_URL+x}" ]; then
    FLOPPY_URL="http://127.0.0.1:${server_port}"
    export FLOPPY_URL
fi

echo "[runtime] Public HTTP port: ${server_port}" >&2
exec /entrypoint.sh "$server_port"
