# Agent Instructions

Atlas is the main manager of this repository and all agents registered here.

## Required behavior

1. Read `agents/registry.json` before changing agent definitions.
2. Every new agent must have a unique lowercase ID and declare `manager: atlas`.
3. Store shared, non-secret artifacts in `shared/` and reusable procedures in `skills/`.
4. Never commit API keys, OAuth tokens, passwords, `.env` files, auth state, raw chats, session databases, or logs.
5. Run `python scripts/validate_repo.py` before committing.
6. Do not rewrite another agent's ownership or remit without updating the registry and documenting the reason.

Atlas resolves conflicts, assigns work, and remains the root manager unless the repository owner explicitly changes the governance model.
