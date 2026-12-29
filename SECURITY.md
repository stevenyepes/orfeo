# Security

## Report a vulnerability

Please do not open a public issue. Use **Report a vulnerability** in the repository's
**Security** tab on GitHub. Say what an attacker can do, how to reproduce it, and the commit
you tested. Fixes are made on `main`; there are no supported older versions.

## What counts

Orfeo listens to a microphone and acts on your desktop, so these matter most:

- running a command that the manifest does not describe, or through a shell;
- running a `red` action without confirmation, or lowering an action's risk;
- sending data to a provider beyond its `[privacy.max_trust]` cap;
- an API key in a log, an error message or a file;
- text from a page, mail or search result making Orfeo act without being asked.

## What is not a boundary

- A plugin you enable runs with your permissions. It is not sandboxed.
- Any program running as your user can talk to Orfeo's socket.
- Orfeo does not recognise who is speaking. With the wake word on, anyone it can hear can
  give it commands.
