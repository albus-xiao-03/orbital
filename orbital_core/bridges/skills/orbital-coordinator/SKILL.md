---
name: orbital-coordinator
description: Coordinate work delegated from Codex to Claude Code through ORBITAL. Use only when the user names this skill, or asks Codex to delegate work to Claude through ORBITAL.
---

# ORBITAL coordinator

ORBITAL skill identity: revision `{{ORBITAL_SKILL_REVISION}}`, install id `{{ORBITAL_SKILL_INSTALL_ID}}`.

This revision of the skill covers activation only. Nothing in it sends work to Claude.

## Activation

Use this skill only when the user names it in a message, or asks you to delegate work to Claude through ORBITAL. Then:

1. Check that the installed files of this skill are the ones registered with ORBITAL's host service, and that no other copy of it can be loaded instead:

   ```
   orbital-bridge skills check --skill orbital-coordinator --revision {{ORBITAL_SKILL_REVISION}} --install-id {{ORBITAL_SKILL_INSTALL_ID}}
   ```

2. Read the selection:

   ```
   orbital-bridge selection
   ```

3. Report both results to the user: the check's `result`, with every problem and shadow it lists, and the engagement, the selected session and its revision, and the working state.

`reference.md`, beside this file, maps every outcome of these two commands to your next action. Follow it; no outcome there leads to a delegation.
