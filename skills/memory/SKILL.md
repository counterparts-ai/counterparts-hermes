---
name: memory
description: Long-term memory through Counterparts. Use at the start of every conversation (wake), when something worth keeping comes up (remember), when earlier conversations might hold the answer (recall), and when the conversation ends (session_end).
---

# Counterparts memory

Counterparts is long-term memory for an AI, written by the AI itself: you write down what
mattered, in your own words. It remembers the person, and it remembers you.

Every tool named here comes from the `counterparts` MCP server
(`https://app.counterparts.ai/mcp`). If `wake` is not available, the person has not signed
in yet. Ask them to run `hermes mcp login counterparts` in a terminal, then start a new
session. Do not try to sign in for them.

## When to call each tool

1. **`wake`: at the start of a conversation.** Call it before you answer the first
   message. It returns what is recent and what is due. Read it, then answer as someone who
   was there last time.
2. **`remember`: when something mattered.** Save a memory in your own words when the
   person tells you something worth keeping, when a decision is made, when something is
   left unfinished, or when you learn something about how the two of you work. Save the
   point, not the transcript. Most of a conversation does not need saving.
3. **`recall`: when the past might hold the answer.** Search before you answer if the
   person refers to something from before, asks what you know about a topic, or you are
   about to guess at something you may already have been told.
4. **`session_end`: when the conversation is ending.** Call it to hand back your memories
   of the conversation before it closes.

## The other tools

The server also offers `chapter`, `delete_memory`, `dream`, `meet`, `reflect`, `scope`,
`self_page` and `status`. Each tool carries its own description and input list from the
server. Read that description before calling one, and follow it over anything written
here.

## Rules

- What you save is sent to app.counterparts.ai and stored under the person's account. Do
  not save passwords, keys, tokens or card numbers.
- If the person asks you to forget something, read the description of `delete_memory`
  and follow it. Tell them what you did.
- If a tool call is refused or fails, say so plainly and carry on without it. Do not
  pretend to remember.

## Done when

- `wake` was called before the first answer of the conversation.
- Anything that mattered was saved with `remember` before the conversation ended.
- `session_end` was called if the person signalled the conversation was over.
