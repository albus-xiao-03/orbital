# ORBITAL worker: reference

## Identity and verification

ORBITAL identifies this skill by its revision and its install id, both written into `SKILL.md`, and by the digest and size of every file of the plugin that holds it: `SKILL.md`, this file and `.claude-plugin/plugin.json`.

Before each run, ORBITAL's launcher hashes every file of the plugin and compares each with the entries registered for the engagement. Any difference, an extra file included, refuses the run before it starts. These files must therefore never be edited, by you or by anyone else, while an engagement uses them.

The launcher also records, from its own observations, whether the skill was:

- installed: the comparison above passed;
- selected: the session's transcript shows this skill's text, expanded from the plugin's directory;
- invoked: a Skill tool call names it.
