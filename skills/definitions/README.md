# Declarative skill definitions

Shipped JSON definitions are non-secret, read-only templates. Each filename is
`<id>.json`; IDs use lowercase `[a-z][a-z0-9-]*`, at most 100 characters. `owner`
must be a registered agent. Templates have `status: "draft"`, `enabled: false`
and a positive integer `revision`. Copy a template's editable definition fields
through `SkillCatalog.create(owner, payload)` to obtain a private draft. Shipped
IDs never override private records; a collision fails catalog loading.

Private definitions live in the configured DATA directory at `skills/<id>.json`.
The catalog writes a readable `Agents/<owner>/Skill-<id>.md` Obsidian summary
through AgentMemory's verified ownership boundary. This is not another lesson
index. Catalog reads and writes share a process-wide per-directory lock. An undo
journal records both previous files before either changes. Failed writes restore
both; if rollback fails, the retained journal blocks reads until recovery succeeds.
A retained journal on reopening rolls back the incomplete transaction.

## Editable definition

```json
{
  "name": "Check example",
  "description": "Open the example page and check its heading.",
  "trigger": "check example",
  "parameters": {},
  "steps": [
    {"action": "open", "target": "https://example.com"},
    {"action": "verify_text", "target": "Example Domain"}
  ],
  "checks": [1]
}
```

`name`, `description`, and `trigger` have limits of 80, 2000, and 200 characters.
Names and triggers must contain text. `parameters` maps up to 16 lowercase names
(`[a-z][a-z0-9_]*`, maximum 40 characters) to one of:

- `{"type":"string","min_length":1,"max_length":200}`: max_length is required,
  1..1000; min_length defaults to zero and cannot exceed max_length.
- `{"type":"enum","values":["Enter","Tab"]}`: 1..50 distinct nonempty strings,
  each at most 1000 characters.

Steps contain a literal supported `action` and optional text `target`, `value`,
`app`. There are 1..8 steps. Whole-field `${parameter}` values are accepted only
in target/value/app; partial substitution and expressions are rejected. Parameter
values are literal text and cannot contain placeholder syntax. All declared
parameters are required; unknown parameters are rejected. Rendered fields are
bounded before the existing plan parser and shared engine `validate_steps` run,
so engine truncation cannot silently alter skill arguments. Target/value/app
limits are 200/1000/80. Only desktop actions may select app `notepad`.

Checks are distinct zero-based step indexes identifying literal `verify_text` or
`desktop_verify_text` actions with nonempty rendered target text. Checks may be
empty in a draft; an empty-check skill cannot be verified. Schema validation
proves supported data, not successful execution.

## Catalog and downstream integration

`SkillCatalog(data_dir, shipped_dir, agent_memory, agent_catalog)` implements
list/create/update/render/resolve/set_enabled. Public create/update reject ID,
owner, revision, status, enabled, provenance, permissions, and unknown fields.
IDs are allocated by the server. Every update/render/enable requires an exact
integer expected_revision. Step/check/parameter edits reset status to draft and
disable the skill. Atlas can list every owner's records for supervision; render,
resolve, update, and enable require the selected agent to own the skill.

`render` permits a draft for the later explicitly human-authorized test endpoint.
It does not dispatch. It returns `{"owner": agent_id, "plan": canonical_task_plan,
"snapshot": captured_skill}`. The snapshot is a detached deep copy containing
`parameters_values` and `rendered_steps`; later edits do not mutate it. This fits
CoreRuntime's existing resolve_skill seam. Normal resolve requires verified and
enabled. Invocation syntax is `run skill <id>` followed optionally by a JSON
parameter object. Triggers match exactly. Duplicate enabled owner triggers ask
for an explicit ID; parameterized triggers request parameter values via that
explicit invocation. No implicit lookup crosses owners.

Task 2's trusted migration code may call `_import_legacy(owner, payload,
source_key, source_hash)`. IDs derive from owner plus source_key, source_hash is
SHA-256 hex, and imported records always start draft/disabled. A repeated source
and hash returns the current record, preserving human edits. A changed hash or
collision raises CatalogConflict for explicit review; it never overwrites an
existing record. This internal entry point is not a public payload ID permission.

Task 3 owns `record_run(skill_snapshot, task_snapshot)` and API integration.
It must verify only real completed outcomes whose declared explicit checks passed,
whose owner and captured revision still match the current skill, and whose actual
steps match captured rendered steps. Failed/cancelled runs or edited revisions
cannot promote the current record. Promotion must be an internal catalog mutation
under its lock and two-file transaction, never a create/update status field or a
model's claimed verification. There is deliberately no promotion method or run
endpoint in this catalog task. Enabling remains an explicit human API action;
execution must retain ordinary permissions and approvals.
