# Working on Proto-Mind

Proto-Mind is a personal macOS assistant. The [SwiftUI/AppKit app](native/Sources/) is the primary
interface, the [Python core](proto_mind/) handles cognition, providers and persistence, and
[PM Remote](ios/) is the iPhone client.

## Working agreements

- Start with the user's goal and current evidence. Use engineering judgment to fix defects, simplify
  workflows, refactor, add useful dependencies and revise these instructions. Routine improvements
  within scope have the operator's standing approval.
- Describe what actually happened. A model can finish its response before a file is saved or a
  task's outcome is verified. Keep those states distinct in the interface and in reports.
- A clean commit or branch point is enough for code changes. When engineering work could alter
  personal state, back up the affected data first. Keep permission, memory-policy and schema changes
  understandable and recoverable. Use disposable profiles for tests and fault injection.

## Shared state and running tasks

- **Memory.** Keep plain reads and previews free of writes. Hold `MemoryStore.transaction()` through
  revalidation, save and verification. Keep its persistent lock. New Native project facts and
  decisions carry `context_scope`. Preserve older unscoped records. Automatic supersession requires
  one explicitly named predecessor in the same scope.
- **Dialog history.** `AppModel` is the sole writer. Under the persistent `.history.lock`, compare
  the loaded manifest with current bytes, publish immutable conversation objects, then replace the
  manifest atomically. Recovery preserves both on-disk and in-window data. Dialog exports cover
  conversations only.
- **Active work.** For asynchronous chat work, capture the originating `ConversationExecution` and
  any account, workspace or window it depends on before awaiting. Edits, output, Stop and completion
  belong to that task even after the user switches windows. Use the independent `serviceClient` for
  metadata and quotas.
- **Permissions and retries.** Bind tool access to the authorized chat and turn. Keep credentials in
  their designated stores and out of logs and exports. When delivery of a paid request or an action
  is uncertain, preserve its receipt or delivery state and leave the retry decision to the operator.

## Find the relevant code

The [engineering map](native/ENGINEERING.md) has entry points and implementation notes by topic.
Jump to [storage and recovery](native/ENGINEERING.md#conversations-and-storage),
[windows and chat UI](native/ENGINEERING.md#macos-interface),
[files](native/ENGINEERING.md#files-and-documents),
[model providers](native/ENGINEERING.md#model-providers-and-live-updates) or
[workspace tools and remote input](native/ENGINEERING.md#workspace-tools-and-external-input) as
needed.

The [README](README.md) describes the product. The
[evolution roadmap](PROTO_MIND_EVOLUTION_ROADMAP.md) records priorities and the
[Native release history](NATIVE_MACOS_ROADMAP.md) records shipped changes. Older milestones and
contest notes are historical context.

## Verify and build

Choose checks for the behavior that changed. Start focused and broaden where components meet. The
Python suite runs with `bash scripts/run_tests.sh` and the macOS suite with
`bash scripts/test_native.sh`. See [checks and builds](native/ENGINEERING.md#checks-and-builds) for
UI, performance, iPhone and portable-build details.

The local app runs from `dist/Proto-Mind Native.app` and new bridges load Python from this checkout.
To replace a running build, point `PROTO_MIND_NATIVE_OUTPUT` at a staging bundle, verify it, then
swap by rename and keep the previous bundle.
