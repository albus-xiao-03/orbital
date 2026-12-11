---
name: orbital-worker
description: Applies only to a task delegated to Claude Code through ORBITAL, whose brief starts by invoking this skill. Do not use it for any other task.
---

# ORBITAL worker

ORBITAL skill identity: revision `{{ORBITAL_SKILL_REVISION}}`, install id `{{ORBITAL_SKILL_INSTALL_ID}}`.

## Purpose and scope

This skill applies only to a task delegated to you through ORBITAL: a task whose brief starts with the line that invokes this skill. Nothing in it applies to any other task, conversation or session.

A delegated task is the work its brief describes. ORBITAL started this session for it, and your final answer returns to the coordinator through ORBITAL. Do the work the brief asks for, within the constraints it sets, and end with your answer.

`reference.md`, beside this file, explains how ORBITAL identifies and verifies this skill.
