# Licence note

This repository holds two small things, and none of the Counterparts software:

- the hosted package: a manifest, one MCP server address and one skill file;
- the memory provider in `counterparts-memory/`: a thin Python wrapper that starts the
  local Counterparts server and passes calls to it, with its tests in `tests/` and
  `scripts/`. `counterparts-memory/tool_schemas.json` is a copy of the tool names and
  descriptions the local server reports about itself.

The Counterparts software (the hosted service and the `counterparts` npm package) is
source-available under the Business Source License 1.1, which is not an OSI licence. Its
text is at https://github.com/mlapeter/counterparts/blob/master/LICENSE

The files in this repository are under the MIT licence (see `LICENSE`). That licence
covers this configuration, wrapper code and text only, not the Counterparts software the
wrapper starts.
