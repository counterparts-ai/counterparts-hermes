# Counterparts for Hermes

Counterparts gives an AI a mind of its own, not just a memory.

It remembers you. It remembers itself. It knows what mattered.

[Counterparts](https://counterparts.ai) is long-term memory for an AI, written by the AI
itself. It writes down what mattered in its own words, lets the rest fade, and picks up
where you left off.

This repository has two ways to give it to [Hermes Agent](https://hermesagent.com). Pick one.

| | Where the memory lives | What you install |
|---|---|---|
| **Memory provider** (`counterparts-memory/`) | On your own computer, in `~/.counterparts` | A Hermes memory provider you choose with `hermes memory setup`. No account, no key. |
| **Hosted package** (the files at the top of this repository) | On `app.counterparts.ai`, under your account | One MCP server address and one skill. No code. |

They are two separate memories. The rest of this page covers the memory provider first,
then the hosted package.

# The memory provider: Counterparts on your own computer

Hermes has one slot for an outside memory provider. This puts Counterparts in it, the way
you would pick Mem0 or Honcho. It runs the local Counterparts server on your computer and
talks to it directly. There is no sign-in and no key. After the first run has downloaded
the server, it works without a network.

## What you need

- Hermes Agent 1.1 or later.
- Bun 1.3+ or Node 22.15+ on your PATH. The provider checks for one of them and does
  nothing else until you turn it on.

## Install

```
hermes plugins install counterparts-ai/counterparts-hermes/counterparts-memory
hermes memory setup
```

In `hermes memory setup`, pick `counterparts-memory`. It asks one question: which folder
to keep the memory in. Press Enter to use `~/.counterparts`. Then start a new Hermes
session.

`hermes memory status` shows whether it is ready. If it is not, it says why: no Bun or
Node, a Node that is too old, or an installed Counterparts that is too old (with the
command that updates it).

**Which Counterparts it runs.**

- If `counterparts-mcp` is already on your PATH (you use Counterparts with Claude Code,
  say), the provider runs that copy. It must be 0.4.17 or later. An older one is not
  started; the provider tells you the version it found and how to update.
- If it is not installed, the first session downloads the npm package `counterparts`,
  version 0.4.17, and runs it (`npx -y -p counterparts@0.4.17 counterparts-mcp`, or
  `bun x` where there is no npx). It is always that one version, the one this provider was
  tested with, and never "whatever is newest". That first start can take a minute. The
  session carries on without memory until it is ready, and a memory tool called in that
  minute answers "still starting, try again in a moment".

## Check it works (one minute)

1. Start a Hermes session and tell it a fact: "Remember that my boat is called Quillon."
2. Close it and start a new session.
3. Ask: "What is my boat called?"

It should answer from memory. If it does not, run `hermes memory status`.

## What happens in a session

- **With your first message** the provider wakes your memory and puts the wake in the
  model's memory context: who it is with you, what is open, what is due. A session you
  open and close without a message wakes nothing.
- **On each message** it looks up what the memory holds about that message and adds the
  matches. This is a local lookup and takes a few milliseconds. Some matches will be
  unrelated; they are marked as such.
- **In a chat that stays open for days** (a gateway, say) the provider wakes the memory
  again each new day, and after about four quiet hours, so the model gets the morning's
  wake and its saves stay tied to a live session.
- **The model saves memories itself**, in its own words, with the `remember` tool, and
  hands back at the end with `session_end`. Counterparts keeps what the model chose to
  save. It does not keep the transcript, and the provider does not send it.
- **When Hermes compresses a long conversation** the provider asks the summary to keep
  what has not been saved yet, and reminds the model to save it on the next turn.

The tools the model gets: `remember`, `recall`, `delete_memory`, `session_end`, `chapter`,
`self_page`, `status`, `meet`, `dream`, `reflect`. The provider reads their descriptions
from the local server when it starts and keeps a copy in your Hermes home folder for the
next session (about 36 KB in every request). Before the server has ever started, the model
gets short descriptions instead. To offer only the first four
and `self_page`, put `"tools": "core"` in the settings file below.

## What is stored, and where

- **Your memory** is on your own computer, in `~/.counterparts`. Nothing in it is sent to
  Counterparts or to anyone else by this provider or by the local server. (The model you
  use with Hermes sees what is recalled, as it sees the rest of the conversation.)
- **It is one memory with Claude Code's.** If you use Counterparts with Claude Code on
  this computer, Hermes and Claude Code read and write the same memory: what one saves the
  other recalls, the model in Hermes sees what was saved from Claude Code, and a delete in
  one is a delete in both. To keep Hermes apart, give it its own folder (below).
- **The provider's own settings** are in one small file, `counterparts-memory.json`, in
  your Hermes home folder (`~/.hermes` by default). Beside it, the folder
  `counterparts-memory/` holds the copy of the tool descriptions. Neither holds memories.
- **Network use.** If Counterparts is not installed, `npx` or `bun x` gets the
  `counterparts` package from the npm registry at the first start (`npx` asks the registry
  again at later starts; with no network, the downloaded copy runs). The local server also checks npm for a newer version from time to
  time. Neither sends anything about you or your memory.
- **Your keys stay with Hermes.** The server is started with a short list of ordinary
  environment variables (PATH, HOME, language and proxy settings). Model keys and other
  secrets in Hermes's environment are not passed to it.

## Keep the memory in another folder

Run `hermes memory setup` again and give a folder, or edit `counterparts-memory.json`:

```json
{ "data_dir": "/path/to/a/folder" }
```

That folder then holds everything: the memory, its settings and its backups. It is a
separate memory from `~/.counterparts`, which is left untouched. To go back to
`~/.counterparts`, delete the `data_dir` line. Start a new Hermes session after a change.

Other settings in the same file, all optional:

| Key | What it does |
|---|---|
| `recall_on_message` | `false` turns off the lookup on each message. The model can still call `recall`. |
| `tools` | `"core"` offers only `remember`, `recall`, `delete_memory`, `session_end` and `self_page`. |
| `command` | The command that starts the server, as a list, if you want to run a copy of your own. |

## Remove it

```
hermes memory off
hermes plugins remove counterparts-memory
```

The first line stops Hermes using it. The second deletes the provider. Your memory stays
where it is. To delete the memory too, delete its folder (`~/.counterparts`, or the folder
you named). If Claude Code uses the same memory, that deletes it there as well.

## Tests

```
scripts/test.sh          # unit tests, with a fake server
scripts/test.sh --real   # also: real Hermes and a real Counterparts server, on a temporary folder
```

Every test makes its own temporary home and memory folder and removes them. A guard in the
launcher refuses to start a server on `~/.counterparts` while the tests run.

# The hosted package: Counterparts on app.counterparts.ai

This package connects Hermes to the hosted Counterparts MCP server.

## What is in this package

| File | What it does |
|---|---|
| `plugin.json` | The package manifest (Agent Plugins v1). |
| `mcp.json` | One MCP server, `counterparts`, at `https://app.counterparts.ai/mcp` (Streamable HTTP). |
| `skills/memory/SKILL.md` | Tells the agent when to call `wake`, `remember`, `recall` and `session_end`. |

The hosted package has no code. With it, nothing runs on your machine except Hermes. (The
`counterparts-memory/` folder is the memory provider above; the hosted package does not
use it.)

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
  written, no usage reporting from the hosted package. (The memory provider is different:
  it is Python, and it runs the local server. See above.)

## Prefer to keep memory on your own machine?

Use the memory provider at the top of this page.

## Licence and support

- The Counterparts software is source-available under the Business Source License 1.1
  (not an OSI licence): https://github.com/mlapeter/counterparts/blob/master/LICENSE
- See `LICENSE-NOTE.md` for the files in this repository.
- Site: https://counterparts.ai
- Hosted setup guide (written for claude.ai): https://counterparts.ai/claude-ai/#setup
- Support: support@counterparts.ai

Publisher: Resonant Ventures LLC.
