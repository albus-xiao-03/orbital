# ORBITAL coordinator: reference

This file belongs to the `orbital-coordinator` skill. Its digest and size are registered with ORBITAL's host service with the rest of the skill, so `orbital-bridge skills check` reports any change to it.

## Next actions

The table below is machine-readable. Each outcome names a command, its exit code and, for `skills check`, the `result` its last line prints; `next` is your next action:

- `run_selection`: run `orbital-bridge selection` next;
- `report`: report the result to the user;
- `stop_and_report`: report the outcome, with everything the command printed about it, and do nothing more for this request until the user answers.

```json
{
  "format": 1,
  "skill": "orbital-coordinator",
  "outcomes": [
    {
      "command": "skills check",
      "exit": 0,
      "result": "match",
      "next": "run_selection",
      "say": "The installed files match the registered ones and no other copy was found."
    },
    {
      "command": "skills check",
      "exit": 1,
      "result": "mismatch",
      "next": "stop_and_report",
      "say": "Report the problems listed: the installed files differ from the registered ones, or no registration names this install id. The user reinstalls the skill."
    },
    {
      "command": "skills check",
      "exit": 1,
      "result": "shadowed",
      "next": "stop_and_report",
      "say": "Report the shadows listed: another copy of this skill can be loaded instead of this one. The user decides which copy to remove."
    },
    {
      "command": "skills check",
      "exit": 2,
      "next": "stop_and_report",
      "say": "A usage or configuration error: report the error printed. Nothing was checked."
    },
    {
      "command": "skills check",
      "exit": 4,
      "next": "stop_and_report",
      "say": "ORBITAL's host service could not be reached: the outcome of the check is unknown."
    },
    {
      "command": "skills check",
      "exit": 5,
      "next": "stop_and_report",
      "say": "The host service refused the request: report the refusal code printed."
    },
    {
      "command": "selection",
      "exit": 0,
      "next": "report",
      "say": "Report the engagement, the selected session and its revision, and the working state."
    },
    {
      "command": "selection",
      "exit": 2,
      "next": "stop_and_report",
      "say": "A usage or configuration error: report the error printed. Nothing was read."
    },
    {
      "command": "selection",
      "exit": 4,
      "next": "stop_and_report",
      "say": "ORBITAL's host service could not be reached: the selection is unknown."
    },
    {
      "command": "selection",
      "exit": 5,
      "next": "stop_and_report",
      "say": "The host service refused the request: report the refusal code printed."
    }
  ]
}
```
