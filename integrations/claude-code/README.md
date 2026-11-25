# Cairn plugin for Claude Code

Hooks, the Cairn MCP server (core tools), a `cairn` skill (the work loop) and `/cairn:cairn-log`.

Most people do not need the plugin: `cairn agent setup --client claude-code --project <slug>`
in your repo installs the same hooks and the MCP server for one repo. Use the plugin to have
Cairn in every repo.

Needs the `cairn` command on your PATH (`uv tool install .` in a clone of Cairn), a login
(`cairn login --url https://<server>`), an agent token (`cairn agent setup --project <slug>
--no-rules`, once per project) and `CAIRN_URL` in your environment (the MCP URL is
`${CAIRN_URL}/mcp?tools=core`). The hooks use your default project (`cairn use <slug>`, or
`CAIRN_PROJECT`). No token is in any file of the plugin: the MCP header comes from
`cairn agent headers`.

Try it without installing: `claude --plugin-dir integrations/claude-code`.

Every hook exits 0 and prints nothing when Cairn cannot be reached. Plugin hook timeouts do not
raise Claude Code's 1.5 s budget for SessionEnd hooks; when the automatic note does not arrive,
start Claude Code with `CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS=5000`, or rely on the server: a
session with no note gets the automatic note after 30 minutes without work.
