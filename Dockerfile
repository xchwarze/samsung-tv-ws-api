FROM python:3.13-slim

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY samsungtvws ./samsungtvws
COPY mcp_server ./mcp_server

RUN pip install --no-cache-dir ".[mcp]"

ENV TV_HOST=192.168.5.40 \
    TV_WS_PORT=8002 \
    TV_REST_PORT=8001 \
    TV_WOL_BROADCAST=255.255.255.255 \
    TV_WOL_PORT=9 \
    TV_TIMEOUT=15 \
    MCP_TRANSPORT=streamable-http \
    MCP_HOST=0.0.0.0 \
    MCP_PORT=8808

EXPOSE 8808

CMD ["python", "-m", "mcp_server.server"]
