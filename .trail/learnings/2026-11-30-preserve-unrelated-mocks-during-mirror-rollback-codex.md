---
title: Preserve unrelated mocks during mirror rollback
author: Codex
date: 2026-11-30
branch: FAI-931-mcp-transport-catalog
id: l-c31798a8
scope: repo
status: active
src: agent
touches:
  - src/stuntdouble/mirroring/mirror_registry.py
  - tests/mirroring/test_mirror_registry.py
  - tests/mirroring/test_gateway_integration.py
---

## Decided
In MirroredToolRegistry.unregister_mirror, missing metadata does not establish ownership of a shared MockToolsRegistry entry. Only unregister that entry if this mirror has a local mock callable. Store the local callable after shared register() succeeds and before _save_metadata(), so an unsuccessful registration cannot claim a manual mock while metadata failures remain recoverable.

## Tried and ruled out
Returning immediately whenever metadata is absent would preserve manual mocks but leak registrations when metadata persistence fails. Checking the local cache without moving its insertion would still delete a manual mock when shared register() rejects the new registration.

## Watch out
Keep False for cleanup without metadata and True for normal removal. Exercise real registry resolution, another mirror's registration, repeated removal after manual replacement, registration rejection, and catalog rollback followed by retry. This change does not add synchronization for concurrent mutations of a shared tool name.
