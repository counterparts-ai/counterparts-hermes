# Counterparts for Hermes

Counterparts gives an AI a mind of its own, not just a memory.

It remembers you. It remembers itself. It knows what mattered.

This package connects [Hermes Agent](https://hermesagent.com) to the hosted
[Counterparts](https://counterparts.ai) MCP server: long-term memory for an AI, written by
the AI itself. It writes down what mattered in its own words, lets the rest fade, and picks
up where you left off.

## What is in this package

| File | What it does |
|---|---|
| `plugin.json` | The package manifest (Agent Plugins v1). |
| `mcp.json` | One MCP server, `counterparts`, at `https://app.counterparts.ai/mcp` (Streamable HTTP). |
| `skills/memory/SKILL.md` | Tells the agent when to call `wake`, `remember`, `recall` and `session_end`. |

There is no code here. Nothing runs on your machine except Hermes.

## Install

Once listed in the Hermes plugin catalog:

```
hermes plugins install counterparts
hermes mcp login counterparts
```

Answer `y` when Hermes asks to enable the plugin. Sign-in opens your browser. You make
your Counterparts account by email during that sign-in; there is no key to copy. It is free
while in beta. Then start a new Hermes session.

Without the catalog, the same server can be added by hand:

```
hermes mcp add counterparts --url https://app.counterparts.ai/mcp --auth oauth
```

## The tools

The server offers 12 tools: `chapter`, `delete_memory`, `dream`, `meet`, `recall`,
`reflect`, `remember`, `scope`, `self_page`, `session_end`, `status`, `wake`.

- `wake` is called at the start of a conversation to read what is recent and due.
- `remember` saves a memory.
- `recall` searches.
- `session_end` hands back memories at the end.

## What you should know before installing

- **Where your data goes.** Every tool call goes to `app.counterparts.ai`. What the agent
  saves as memory is stored there, under your account. Privacy policy:
  https://counterparts.ai/privacy/
- **Sign-in.** OAuth in your browser. Hermes keeps and refreshes the token; this package
  never sees it and asks for no environment variables.
- **Approvals.** The package marks the server `untrusted`, so Hermes asks before each tool
  call until you approve the tool for the session or always. In unattended runs (cron, the
  messaging gateway) calls that nobody can approve are refused.
- **What the pin covers.** The catalog pins this package's files to one commit. The tools
  themselves are served by the remote server and can change without a new pin.
- **No local code.** No Python, no shell commands, no background processes, no files
  written, no usage reporting from this package.

## Prefer to keep memory on your own machine?

Counterparts also has a local version, the npm package `counterparts`, which runs as a
stdio MCP server and needs bun or Node 22.15+. It is a separate memory from the hosted one.
This package does not install it. To add it to Hermes by hand:

```
hermes mcp add counterparts-local --command npx --args -y -p counterparts counterparts-mcp
```

## Licence and support

- The Counterparts software is source-available under the Business Source License 1.1
  (not an OSI licence): https://github.com/mlapeter/counterparts/blob/master/LICENSE
- See `LICENSE-NOTE.md` for the files in this package.
- Site: https://counterparts.ai
- Hosted setup guide (written for claude.ai): https://counterparts.ai/claude-ai/#setup
- Support: support@counterparts.ai

Publisher: Resonant Ventures LLC.
