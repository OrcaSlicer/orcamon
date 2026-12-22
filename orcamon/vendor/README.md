# orca_mcp.py

OrcaSlicer's `tools/mcp/orca_mcp.py` as it is on OrcaSlicer's `main` at f4e6ed6ac9 (Nov 28, 2026),
unmodified. orcamon runs it to start a build with its MCP server on a private screen, call the
app's tools, and stop it. It drives the app through command-line flags and MCP tools that stay the
same from build to build, so one copy serves every nightly. To update it, copy the file again from
`main` and note the commit here; don't edit it.
