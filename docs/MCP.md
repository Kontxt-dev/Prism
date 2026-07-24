"""Docs for wiring Prism MCP into Cursor / Claude Desktop / ChatGPT."""

# Prism MCP (HTTP)

Prism exposes an MCP-compatible tool API at:

- `GET  /api/v1/mcp/tools`
- `POST /api/v1/mcp/tools/call`
- `GET  /api/v1/mcp/health`

## Auth

Use the same Bearer JWT as the Prism web app (`Authorization: Bearer <access_token>`).

## Tools

| Tool | Purpose |
|------|---------|
| `list_projects` | List projects for the user |
| `search` | Assemble code + memory + work evidence (same Assembler as extensions) |
| `fetch` | Fetch symbol graph context or focused re-search |
| `remember` | Write a durable fact into Prism memory |

## Example Cursor mcp.json snippet

```json
{
  "mcpServers": {
    "prism": {
      "url": "http://localhost:8000/api/v1/mcp",
      "headers": {
        "Authorization": "Bearer YOUR_ACCESS_TOKEN"
      }
    }
  }
}
```

If your host only supports stdio MCP, point a thin proxy at these HTTP tools.
Browser ChatGPT/Claude continue to use the Prism extensions, which call the same Assembler.
