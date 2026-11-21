# Domain Docs

How the engineering skills should consume this repo's domain documentation when exploring the codebase.

## Before exploring, read this

- **`GLOSSARY.md`** at the repo root.

If it doesn't exist, **proceed silently**. The `/domain-modeling` skill (reached via `/grill-with-docs` and `/improve-codebase-architecture`) creates it lazily when terms actually get resolved.

## No ADRs

This repo is a POC and keeps no Architecture Decision Records. Don't create `docs/adr/` or write ADRs, even when a skill such as `/domain-modeling` would normally offer one. Record decisions that matter in the feature's spec under `.scratch/<feature>/` instead.

Older code comments and docs may still cite `ADR-00NN`. Those records were removed on purpose, so treat the citations as historical and don't recreate them.

## Use the glossary's vocabulary

When your output names a domain concept (in an issue title, a refactor proposal, a hypothesis, a test name), use the term as defined in `GLOSSARY.md`. Don't drift to synonyms the glossary explicitly avoids.

If the concept you need isn't in the glossary yet, that's a signal: either you're inventing language the project doesn't use (reconsider) or there's a real gap (note it for `/domain-modeling`).
