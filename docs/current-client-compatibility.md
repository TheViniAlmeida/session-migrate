# Current client compatibility

## OpenCode 2.5.1 (December 2026)

OpenCode **2.5.1** (`@opencode/cli-linux-x64@2.5.1`, ELF SHA-256
`68a16c6e3c1ee6d1872bfdc8d5f42aeedfed863cfff3fc4a69e895678d9e025b`) is an exact
validated client. The 2.3 and 2.4 series were not examined and stay unsupported;
other 2.5.x releases select the 2.5 schema with an `unvalidated_target_version`
warning, and native title/audit proofs require the exact 2.5.1 release.

The native commands are `opencode session import [--directory D] FILE` and
`opencode session export [ID]`, each with `--standalone` or `--server URL`; the
historical `opencode import/export` commands no longer exist. The migrator already
used the `session` commands for every 2.x client.

Stock 2.5.1 imports the 2.2.5 transfer and cold-exports it as stock 2.2.5 does:
the same message IDs, order and bodies, including marked `synthetic` context and
`parentID`. A native gate compares every message and `info` field. The only
differences allowed are the ones the same fixture also shows in stock 2.2.5:
the generated `projectID`, the import clock `time.updated`, the default
`info.model.variant` that may be added, and two runtime markers dropped on import,
the session `time.busy` and a compaction's `time.completed`. These are
pre-existing accounted losses. As in 2.2.5, the CLI list returns root sessions
only; absence of an exact ID is proved by the stock `Session not found` export
diagnostic.

What changes for 2.5.1:

- Version detection, `--target-cli-version 2.5.1`, connected `--server`
  identity (`/api/info` version and PID) and OpenChamber discovery.
- Audit, usage and native-title proofs for the exact client.
- Reading and auditing `parentID`, `time.busy` (accounted as a loss when
  present) and synthetic context in 2.5.1 exports, and exact-export existence checks for children.

What stays pinned to 2.2.5: writing a session parent, Claude native-context and
reviewed-portability projections, and tree publication. Their provider-replay
lowering was proven only against 2.2.5; a 2.5.1 destination for them needs its
own gate. A 2.2.5 artifact is still not installed through a 2.5.1 CLI, since the
installer binds the transfer series of the artifact to the observed client.

The stock ELF is about 274 MB. The prepared-operation client binding hashes the
whole executable, so its bound was raised from 256 MiB to 512 MiB.

The `opencode-v25` native selector installs the exact package and runs the
shared v2 gates plus `tests/test_opencode_v25_native.py`: cold standalone
transfer, connected-server import/API/discovery, a resumed persistent child
through the loopback provider stub, exact-export child existence and the 2.2.5
context transfer round-trip.

## Claude Code 2.1.293 resume rewrite

After a resume, Claude Code 2.1.293 can re-append an earlier block of the same
transcript just before a `compact_boundary`. Each copy repeats a record with the
same `uuid`, and differs only in wrapper fields. Before this change the reader
refused the whole file with `Claude transcript contains a duplicate record UUID`.

`RESUME_REWRITE_VERSIONS = {"2.1.293"}` extends the existing
[duplicate envelope contract](claude-desktop-309.md#duplicate-envelope-contract)
to that exact client, with one more condition:

- Only `user`, `assistant`, `attachment` and `system`/`stop_hook_summary`
  records qualify; a repeated `compact_boundary` stays an error.
- `uuid`, `parentUuid`, `type`, `sessionId`, `timestamp`, `version`, `message`
  and every other field must be type-exact equal. Only `slug`, `promptId`,
  `cwd` and `toolUseResult` may differ (`toolUseResult` stays compared when a
  truncated-file reminder is present).
- Physically adjacent copies must repeat their originals in strictly increasing
  order, and an original may be rewritten once. A reordered or repeated copy is
  an error, even when each pair is equal.
- The first occurrence is kept. Each omitted copy is an OPAQUE
  `duplicate_resume_rewrite_envelope` event, counted in the manifest as
  `opaque:duplicate_resume_rewrite_envelope` without content. A copy whose `cwd`
  differs is counted as `duplicate_envelope_cwd_conflict` and requires an explicit
  destination `--cwd`, as for Desktop 2.1.309.
- The audit marks every copy `duplicate_envelope_unproven`/`duplicate_envelope_loss`;
  coverage stays UNKNOWN. 2.1.293 is not added to the validated or readable
  registries, so no writer, audit or tree authority is granted.

Other versions, including 2.1.284–2.1.304 transcripts that show rewrites with
changed parents or messages, keep the strict refusal. They need their own
evidence before any acceptance.

## November 2026 releases

DEV14 adds OpenCode **2.2.5**, Claude Code **2.1.317 / 2.1.318** and Codex
**0.166.0**, checked on 5 November 2026. The existing exact contracts below are
retained. OpenCode recognizes the 2.2 transfer schema, but native title and audit
proofs are pinned to 2.2.5. GitHub's generic OpenCode `releases/latest` still
points to the older 1.x series; the explicit 2.2.5 release is the target.

OpenCode 2.2.5 keeps the 2.1 public transfer shape, supports `time.busy`, and
moves some storage internally into blobs without exposing those details to the
migrator. The current checks cover CLI standalone and connected `--server`
import/export, authenticated API identity, session/message listing, cold reopen,
and an independently resumed persistent child with `parentID`. The importer
requires the parent to exist first. Omitting `parentID` from the list API includes
children; the ordinary CLI list returns roots only.

Native `parentID` also makes the session a subagent in the stock UI, where the
human composer is disabled. DEV18 defaults new tree publications to independent
roots and retains the organization in the migration journal. Legacy resumes keep
their recorded mode; see the [editable-tree contract](native-claude-context.md).

Codex 0.166.0 has per-content `content_item_metadata.provenance` in addition to
`content_item_kinds`. Typed provider context remains opaque rather than becoming
a user message. Literal user text is not filtered by a text-prefix guess.
Unknown provenance retains the audit's UNKNOWN classification. The native client
can read compressed `.jsonl.zst` rollouts, including inherited fork history;
DEV16 now reads compressed rollouts and resolves shared `history_base` dependencies
inside the selected root, with physical/composite hashes and strict bounded decoding.
The multi-component projection retains UNKNOWN coverage for ancestor private context.
See the [tree and storage guide](tree-migration.md) for decoder requirements and limits.

Claude 2.1.317/318 retains the historical portable writer contract. Independent
fork and cold-resume tests confirm that a CLI fork is a separate persistent
session, while its transcript does not provide a proven parent-session pointer.
Desktop nesting metadata requires a separate evidence-backed adapter. DEV16
implements persistent tree migration through explicit inventories and proven native
metadata, with an operator-declared manifest when a client does not expose its links.
See the [tree migration guide](tree-migration.md).

The `claude-nov`, `codex-nov` and `opencode-v22` CI selectors keep the October
selectors intact; the keyboard migration matrix also includes OpenCode 2.2.5.

November primary releases: [OpenCode 2.2.5](https://github.com/anomalyco/opencode/releases/tag/v2.2.5),
[Claude 2.1.318](https://github.com/anthropics/claude-code/releases/tag/v2.1.318),
[Codex 0.166.0](https://github.com/openai/codex/releases/tag/rust-v0.166.0).

## Claude Desktop 2.1.309 source projection

The [309 reader contract](claude-desktop-309.md) admits exact-309 tree inventories
and narrowly matching duplicate envelopes. This is separate from the validated
client registry: coverage stays UNKNOWN, native writer/usage certification is not
added, conflicting content/ancestry and missing active parents remain errors.
Reviewed trees for OpenCode 2.2.5 can archive genuinely open tool calls through
a versioned proof of `ImportedIncompleteTool`; explicit losses and typed native
export verification are required, without granting full-history authority.

DEV18 adds a separate [closed native-context contract](native-claude-context.md)
for supported preserved compact checkpoints, material carriers and the original
summary. It requires the exact OpenCode 2.2.5 destination. Unknown active carriers,
unsupported controls and ambiguous ordering are refused. The five reported real
compaction sources are not certified; their active-region shapes are still needed.
DEV19 adds a separate, explicit [reviewed-portability contract](reviewed-portability.md)
for these active runtime/ordering differences; DEV20 extends it to supported inline
PNG tool results. The reviewed route preserves the conversation and archives the
selected source capture while retaining PARTIAL/UNKNOWN coverage. Real continuation
and a separate fictitious image canary were verified by the authorized migration
flow on 6 November; neither establishes strict runtime equivalence.
This does not change the Codex or Claude writer version contracts above.

## October contracts retained

DEV13 adds exact tested contracts for Claude Code **2.1.303 / 2.1.306** and
Codex **0.163.0**. The published stable versions checked on 21 October 2026
were Claude 2.1.306 and Codex 0.163.0. Historical Claude 2.1.209, Codex
0.144.4 and the Codex 0.153.4 paginated reader retain separate coverage.

The conservative writer defaults remain Claude 2.1.209 and Codex 0.144.4.
They describe the existing portable writer contract. Exact current destination
metadata can be requested through `--target-cli-version` or the TUI's target
CLI version field. Both historical and current headers were consumed by the
current native clients in isolated cold-resume tests. Codex still receives a
legacy-shaped artifact; its own clients may migrate stored history on paths
that perform migration. An `exec resume` in the native gate retained legacy
mode, so the migrator does not assume a rewrite always happens.

## Reviewed behavior

- Codex's provider-owned environment blocks are distinguished by the structured
  `content_item_kinds` metadata. They do not become user messages when a recent
  client appends to a legacy transcript. A user's literal text beginning with
  `<environment_context>` remains a user message without that metadata.
- A Claude selected ancestry that crosses a sidechain is refused, including a
  `last-prompt` reference into a child branch. A child conversation is not
  silently substituted for the primary conversation.
- Latest exact clients are registered consistently in source/target projection,
  schema-level USER emission and usage extraction. Codex usage supports the
  native legacy/paginated schema actually observed, preserving separate
  request, turn and cumulative counters. Cache writes use their explicit field;
  missing counters remain unknown.
- A Codex image backed only by a provider `file_id` is an explicit omission;
  the parser does not construct a fake or empty image URL.

Provider-owned request records, encrypted content, annotations, retained
context and unsupported compaction state retain their conservative audit/loss
gates. Mixed Claude client versions remain readable without acquiring a
single-client authority proof. Version recognition does not prove native
turn closure, in-place update, complete replay-state equivalence or billing.

## Claude custom project namespaces

Publication to Claude refuses a nonempty `CLAUDE_CODE_PROJECT_DIR_NAME` before
creating destination state. The stock 2.1.306 namespace probe returned success
and a model reply but persisted only a latch record in the selected namespace;
it did not establish resumable native history. That diagnostic remains separate
from the positive migration gates. Convert-only output does not publish to a
native namespace and remains available.

## Reproducible native gates

The native CI selectors `claude-current` and `codex-current` install exact
published packages and validate their ELF digests. Each runs six assigned
cases, with skipped assigned tests rejected. Historical selectors remain.
Tests create only disposable Git repositories and private HOME/XDG/client
stores, use explicit Haiku or fake model identifiers, and send inference only
to a loopback protocol stub in a private network namespace. No permission or
sandbox bypass flags are needed.

The gates cover fresh native capture, a second process resuming that capture,
writer artifacts with historical/current metadata, tool history, compaction,
unique canonical messages and ordinals, and Codex app-server listing/reading.
The application does not upgrade the operator's Claude/Codex installations.

Sources: [Claude 2.1.306 release](https://github.com/anthropics/claude-code/releases/tag/v2.1.306),
[Codex 0.163.0 release](https://github.com/openai/codex/releases/tag/rust-v0.163.0),
and the [official OpenAI changelog](https://learn.chatgpt.com/docs/changelog).
The native format details were additionally checked against the installed
stock clients and the Codex tag commit `83086188ae0614bd882818ff1aa23f3194962012`.
