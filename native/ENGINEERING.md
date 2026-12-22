# Native engineering map

Use this map to find the Swift and Python code for a feature and the behavior its callers rely on.
The [repository instructions](../AGENTS.md) cover everyday work. The
[architect's ledger](../PROTO_MIND_ARCHITECT_LEDGER.md) records earlier design decisions, and the
[Build Week notes](../CODEX_COLLABORATION.md) document the original contest submission.

## Conversations and storage

### Who owns a turn

`AppModel` is the sole writer of Native dialog history. Each `ConversationExecution` owns one
conversation's reusable bridge, exact request, live output and update queue. Capture that execution
before an await so a background completion reaches its original chat and leaves the selected editor
and navigation intact. `serviceClient` handles independent metadata and quota reads. Task-bound core
workflows use the conversation bridge. `globalBusy` covers shared recovery and authentication.
`busy` reflects the selected task or shared operation.

`ConversationModel`, `TurnExecutionModel`, `WorkSessionHistoryModel`, `SessionSpineFlowModel` and
`HistoryPersistenceModel` group those flows. `ChatStore`, `ChatHistoryFiles`, `ChatHistoryFormat`
and `ChatBackups` own the dialog file format and persistence. Writers hold the persistent
`.history.lock`, compare the loaded manifest with the current bytes, publish immutable conversation
objects and then atomically replace the manifest. Recovery preserves both on-disk and in-window
data.

`ConversationHistory` and `ConversationHistoryView` search saved messages locally.
`WorkSessionHistoryModel` uses existing run and turn references for exact continuation. Transcript
destinations in `WorkspaceView` are transient and show a bounded neighbourhood of messages.
`native_history_routes.py` groups journal and Spine RPCs. `native_chat_history.py` reads v6 dialog
evidence without writing to history.

### Local profile maintenance and protected history

`LocalDataSettings` and `LocalDataReview` preview the effects of every action.
`LocalDataActions` rechecks the preview, pending tasks and transfer state.
For account removal or reset the app waits for its writers to stop.
`LocalHistoryMaintenance` updates current chats and their local checkpoints
under the history lock. `LocalDataLifecycle` invokes
`proto_mind.native_local_profile` as an exit helper. It has no model RPC.
Keep the helper in the portable build inputs. Never recurse through a custom
profile root when clearing the app's stores.

`HistoryProtection` seals each conversation object and checkpoint with its
filename as authenticated data. The v6 index still refers to the plaintext
hash. `protectedReadback` links a local, verified read to the on-disk bytes
for Session Spine. Keep exports explicitly readable. Before replacing any
body, persist the authenticated conversion direction and recheck the current
manifest. Resume an interrupted conversion under the same lock.

`BrowserDownloads` handles WKDownload events for ordinary and messenger
tabs. Keep inline cards separate. A confirmed transfer writes to a private
directory next to the selected file, then publishes with an exclusive rename.
The history stores the local path and status. The receiving chat is explicit.

For offline coverage run `MessengerChecks`, `LocalDataChecks` and
`HistoryProtectionChecks` via the Native suite. The Windows counterparts
are in `windows/tests/test_privacy.py` and `windows/selfcheck.py`. All
destructive checks use temporary profiles.

### Memory and workspace identity

Core memory readers and previews are side-effect free. For a read/change/save operation, hold
`MemoryStore.transaction()` through revalidation, save and verification. Its sidecar lock persists
across operations. New Native project facts and decisions carry `context_scope`. Existing unscoped
records keep their original form. Automatic supersession requires one explicitly named prior
decision in the same scope.

Project notes live in `ProjectMemoryModel`, `ProjectMemoryView` and `native_project_memory.py`.
`native_project_note_state.py` projects their linked state. Removing a note excludes it from future
selection and preserves its history, including anything already sent to a provider. Automatic recall
and library search share `project_recall_search.py` and the regression examples in
[evals/project_recall](../evals/project_recall/). Desktop clients request v4. The bridge retains
v1–v3 and the legacy default. `semantic_recall.py` uses literal identifiers, topic exclusions and
a local embedding table (`recall_vectors.py`). Rebuild the pinned, licensed table with
`scripts/build_recall_vectors.py`. Missing or modified data falls back to word matching.

[Learning](LEARNING.md) spans `ProjectLearning.swift`, `windows/learning.py`,
`learning_candidates.py`, `native_learning.py` and `project_learning.py`. Capture policy at
dispatch. Classify completed turns locally. A Show Me repair also needs its application receipt.
Keep preview, search and ranking free of writes. Review commits recheck the candidate set and
source fingerprint. Automatic capture uses the same scoped journal, with a separate event for
explicit votes. The private backup includes `project_learning`. Never infer tool authorization
from a saved note or procedure. A learning failure is independent of model delivery.

Decision history and evidence (0.86) live in the following modules.

- `decision_history.py` parses literal, scoped replacements and one-off exceptions.
  Resolve previous entries before applying live chat visibility. A missing correction
  must never reactivate an obsolete version. Old compatible journals use a read-only projection.
- `project_connections.py` proposes up to two cross-chat links for a new entry.
  Save only IDs in the learning event. Recheck the status and evidence of both ends
  before displaying a possible link. Review previews hash the exact proposals.
- `LearningSources.swift` and `windows/memory_sources.py` build a roster of up to 4096
  visible completed turns from the unlocked UI. Entries carry conversation ID, run ID
  and receipt hash. A false fourth element allows matching a saved worktree entry
  but excludes text lookup. The same account slot and project must be in scope.
- `project_archive.py` prepares excerpt offsets locally after an eligible completed turn.
  Only explicit historical queries and library searches consult eligible work receipts
  from the same folder. The cache contains no message text or independent permission.
  A changed receipt or missing source invalidates the quote. Read-only
  `learning_explain` intersects the original selection with today's visible sources.
  Account slots partition learned experience. Explicit project notes retain their
  existing shared scope. Never serialize the roster in a provider prompt.

A folder identity is `{path, device, inode}`. An APFS device number can change on reboot. Use
`native_workspace_key.same_workspace` to compare saved identities and `workspace_key` for hashing.
Tasks created with `native_worktrees.py` start at committed HEAD and leave merging and removal to
the operator. For registered linked worktrees, `project_workspace` identifies the main checkout for
memory and notes. Task receipts record the actual working folder.

### Personal ChatGPT history on macOS

- `PersonalArchiveSettings.swift` adds **Memory → ChatGPT archive**. Choose an
  extracted export. `chatgpt_import.py` reads only the manifest and conversation
  JSON. It follows the selected branch, skips archived, group and project
  conversations and filters likely credentials. Filters are best effort. Treat
  the resulting local index as sensitive.
- `personal_archive.py` owns a separate SQLite FTS index and a small permission
  catalog under `ProtoMindPersonalMemory/<profile hash>`, beside the state
  directory. Permissions are owner-only. This is ordinary local storage without
  application-level encryption. The index and curated cards stay outside chat
  exports, the workspace attachment readers and private PM backups. Removing
  the archive clears its cards too. Keep the original export for re-indexing.
- Search works offline. Create a note from a user message, edit its wording or
  topics, inspect the source date and test a question in Preview. Each note
  keeps its first-party references. Replies and titles are search-only.
- Import grants no access. The v4 catalog keeps the earlier per-chat opt-in and
  offers shared memory for present and future personal chats in any window.
  Opening a v1–v3 catalog leaves the file untouched. Enabling the shared default
  covers the primary Codex profile, local Ollama and the selected set of existing
  official OpenAI API connection IDs. Endpoint and account checks still apply.
  Exclusions follow a chat across model switches. Pausing shared memory keeps
  existing individual grants. Disconnect all clears both and unlinks the reader.
- Eligible direct requests can receive two style notes and up to three topical
  notes, at most 1300 characters total. The context inspector projects this
  locally. The only full-access exception is a direct message in the exact
  Codex home chat selected at opt-in. No new permissions are granted.
  Attachments, project folders, delegated work, scheduled tasks, API search or
  workspace tools, guest windows and alternate Codex profiles skip recall.
- Topic matching inspects the entire message and gives explicit subjects
  and inflected phrases priority. Only interactive FTS search limits its
  prefix clauses. The API and local Ollama instruction previews report when
  separate archive notes are supplied even if core recall is empty. Actual
  note text stays in the user-level context and outside instruction logs.
- The stored note and its dates remain the source of truth. A local editor
  can attach optional conversational wording with `PersonalArchive.set_wordings`.
  These phrases are keyed by note digest in the same protected database.
  Recall, the local preview and the read-only Codex adapter pick the same wording.
  Changing the note body or deleting it removes that phrasing. Neither topic
  matching nor historical excerpts use the rewritten text. The `addressed_to`
  field disambiguates who "you" means. Trusted guidance contains no private text.
- A separately requested Codex link initially covers a single local thread.
  On explicit request the linked conversation can enable all local threads
  in that Codex home through `PersonalArchive.share_reader_with_profile`.
  The home directory identity and original thread ID are stored as hashes.
  PM can narrow the link back to that thread or disconnect it. Its bridge
  cannot create a link or widen one. Profile restore revokes the link.
- `scripts/read_personal_memory.py` is read-only and takes a topic on stdin.
  It checks the caller independently of the current working directory. The
  `recall` command returns active cards. A deliberate `source` or
  `conversation` lookup returns up to three excerpts without titles or
  paths. The caller sees the result. Treat historical excerpts as untrusted
  data. This routing safeguard does not sandbox processes with file access.
- Permission changes and note edits use `MemoryStore.transaction()`. A restore
  invalidates existing links. Revalidate before provider dispatch. Disconnect
  affects future calls only. A provider may retain earlier prompts, and replies
  may mention remembered details in chat history. Check the no-network paths in
  `test_personal_archive.py` and `PersonalArchiveChecks.swift`.

### Shared persona across models

- `SharedPersonaSettings.swift` is the personal profile editor in Settings →
  Conversation. Use the archive to connect destinations first. The personality
  switch has no effect on permissions. The original Brother snapshot and
  readiness inspector remain available for profiles with shared identity off.
  Loading an older catalog preserves opt-ins and leaves the new character off.
- `shared_persona.py` builds one bounded projection for each eligible direct
  turn. It gives different models the same PM role, names and selected episodes.
  A conversation's earlier exchanges are part of that role's shared history.
  The model must preserve authorship and distinguish plans from completed
  actions. The operator can change tone, candor, humor, emoji, initiative,
  recall preference and up to nine favorite episodes. User-supplied names
  and memory text never enter a trusted instruction layer.
- Only enabled stories can supply an episode or date. Short follow-ups look
  back at recent user topics in this conversation. Assistant output never
  becomes evidence. Chronology starts at the earliest available selected
  record. Simple greetings skip generic callbacks. Drafts for recipients and
  strict-format answers omit personal notes and use the requested register.
- `PersonalArchiveRoute.trail` verifies visible messages against immutable
  turn references and provides only digests of up to three recent exchanges.
  On a resumed session that skipped the local history, the bridge compares
  those digests with that same chat's bounded text history and can relay at
  most 3800 characters. The operator can disable this separately. No other
  chat, file, tool result or raw diagnostic envelope is added by this logic.
  The context inspector shows the projected handoff before Send.
- Codex and Claude receive per-turn guidance so it can be changed without
  resetting a durable session. OpenAI-compatible endpoints and local Ollama
  receive a trusted style projection and separate user-level memory data.
  Additional endpoints, Claude Code and external agent connections are
  per-chat opt-ins. The endpoint, Claude account reference or reviewed
  program digest must match. An account or program change does not inherit
  an earlier selection. Additional Codex profiles and guest mode stay isolated.
- New personal moments are deliberate edits by the operator. A direct chat
  message can prefill an editor. Saving publishes the final user text and
  topic tags as a dated local entry. Its last deletion removes its local
  source from search, preserving imported evidence. Neither a reply nor a
  tool call creates a moment. The profile settings and note database are
  private to this local archive, separate from the normal backup.
- Check `test_shared_persona.py` for synthetic provider switches, missing
  history, source checks, permissions, restoration, no-network preview and
  rollback. `PersonalArchiveChecks.swift` covers the native routes, settings
  and conversation receipts.

### Backups and restore

`PrivateBackupModel`, `PrivateBackupView`, `native_private_backup.py` and
`native_private_restore.py` own full private copies and explicit recovery. Classify a new top-level
state item in the backup inventory. An unknown item stops backup. A dialog export covers
conversations only. Restore markers block ordinary operations while recovery runs. Restore
generations invalidate stale writers and provider bindings.

Work-session writers hold the shared restore barrier and exclusive conversation/run locks. The Codex
thread registry also has a persistent cross-process sidecar lock. UI preferences, provider
credentials, provider sessions, remote command authority and the attachment library have their own
lifetimes.

## macOS interface

### Interactive answers

`MessageMarkdownView` enables cards for finished assistant answers in a conversation or
an answer panel. `InlineDocument.swift` and `windows/inline_document.py` recognize matching
closed fences, including `pm-app Optional title`, and cap each payload at 192 KiB of UTF-8.
Leave incomplete, empty and oversized examples in the ordinary code renderer. The model
guidance in `ollama_reasoner.py` belongs in the per-turn context and the active Persona
projection. Changing Claude's stable system prompt would change its session contract.

`InlineAppCard` and `windows/inline_card.py` keep launch and display state local to a single
message and window. Only the demo explicitly selected from + starts on creation. The original
Markdown remains the history and export source. The renderer receives just the code block,
encoded as base64 in the packaged `proto_mind/inline_app.html` shell. Preserve the opaque
origin of its `allow-scripts` iframe, the resource policy and native navigation restrictions.
Use a new non-persistent WKWebView or off-the-record WebEngine profile every run, with no
message handlers, project URLs, file pickers, downloads or privileged browser tabs.
`interactive_demo.html` is the packaged bilingual sample. Both files are copied by the local
build, the portable Mac packager and the Windows assembler.

Run `bash scripts/test_native.sh --inline-only` for parsing and a live WebKit slider check.
The Windows tests in `windows/tests/test_inline_app.py` include a disposable loopback provider,
chat refresh, isolation, source view, reset, focus and switching conversations.

### Transcripts and input

The transcript renders the latest 30 messages in a non-lazy stack and loads older messages on
request. macOS hit-tests every rendered row several times per scroll step. Keep message content
Equatable with `.equatable()`. `LiveTurnOutput` is observed only by the live section and publishes
streamed text at most ten times per second. Forwarding that stream through `AppModel` invalidates
every observing row.

Use Core Animation for continuous transcript movement. A SwiftUI `TimelineView` or symbol effect
there re-renders the transcript every frame. Rows use `WorkingMark` and the `WorkingStatusText`
shimmer. `WorkingIndicator` draws the composer and sidebar rings. `NativeTheme.link` supplies the
link color. `LinkAwareProse` records link-run rectangles and overlays clear pointer and click
targets. Selectable text owns its pointer, and adding `.help` to the targets restores the arrow.
Check the cursor in a real window with `native-checks --link-pointer-window` and `screencapture -C`.

The composer uses `nativeEditorPointer()` and `nativeButtonPointer()`. A slow crossing can send
the last AppKit cursor update while the pointer is still inside the editor. Keep the hover
target aligned with the button and include the gaps in the toolbar. Normal tests check hit
areas offscreen. On an idle Mac, `bash scripts/test_native.sh --composer-pointer-window` moves
the pointer over seven controls in each layout without clicking. It requires existing permission
to post pointer events and stops if the user moves the pointer or switches windows.

`WorkspaceView` composes the transcript and workspace. `ConversationWelcomeView` and `ComposerView`
own the everyday chat UI. Main and side chats share `ChatView` and `ComposerView` through
`ConversationComposerContext`. `ConversationPaneModel` and `ConversationPaneView` send, stop and
edit drafts through the original execution. Bind the composer, dictation, previews and criteria to
the exact conversation.

`ConversationRouting` picks the sidebar destination from intentional input in workspace content.
Opening a side chat keeps the main selection and other panel tabs. Main is the fallback when the
chosen surface is unavailable. Panel launchers stay provisional until the first Send. Written drafts
and attachments survive restart and become accessible when their last editor closes. An
`isUntouched` conversation has the default title and no messages, draft or attachments. It appears
only while selected, and ⌘N reuses it.

### Windows, cube and panels

`WorkspacePresentations` routes pages and confirmations to their originating window. Each companion
registers a local stack. Capture the destination before waiting, including for an OS file picker.
Keep the underlying chat or tab mounted. When an existing page moves to a new owner, retain the
binding, updates and dismissal guards. SwiftUI can miss a binding closed and reopened in the same
turn.

`DesktopPresentation` owns the floating workspace and its nonactivating cube. Voice and the two
`DesktopCompanionWindows` have independent windows. In a small companion, `CompanionMiniature` lays
content out at `expandedSize` and scales it down. A click or ⌘1/⌘2 expands it. The miniature is
inert. An open presentation page or VoiceOver gets the regular content. Keep the same windows, panel
models and presentations when changing display modes. In normal mode, use normal window levels.
Minimizing or closing the group preserves enabled preferences.

- **Project windows.** `ProjectWindowMemory` observes frames, splits and visibility for the main
  selection. It saves before switching roots or modes and debounces resizing. Use the preferred
  uncompressed frame when docked. Restore after attaching the window and avoid moving fullscreen
  or sheet-bound windows. Only `ProjectLayouts` can explicitly restore tab contents.
- **Project bookmarks.** `ProjectBookmarks` uses hashed project scopes in profile UI defaults.
  Folderless chats get an isolated list. A browser opened from a side chat retains its origin.
  Suggestions are local. Only a deliberate save stores a title and sanitized path.
- **Read aloud.** `ResponseReader` snapshots a single reply and guards synthesizer completion
  callbacks by generation. Stop it before capturing microphone input. This path has no provider.
- **Compare.** `native_file_changes.py` indexes bounded previews by UTF-8 bytes and extracts
  unambiguous turn patches. `FileComparison` parses saved hunks only when the user requests them.
  Never use the current working tree as a substitute for a missing task baseline.
- **Docking and size.** Attached panels occupy fixed upper and lower slots with small gaps and a
  saved height split. Reattachment and return-to-position reset the column width and split.
  Content-derived hosting constraints must respect slot geometry. Attached expansion uses the
  measured detail column and native content-layout rectangle. Detached compact and expanded sizes
  are independent. Moving a miniature translates its saved expansion, and a new detachment rebases
  the expansion locally.
- **Movement and visibility.** Use AppKit parent/child ownership and native dragging for the
  attached group. Repositioning children on position notifications makes the group jitter. Custom
  companion and cube drags use global coordinates captured with the event. Release ownership on
  detach, hide or shutdown. Cube preview and folding include detached windows by default. A
  preference can keep detached windows visible.
- **Hover and focus.** Prepare the complete group before showing it, animate opacity in one AppKit
  context and keep children attached through the fade. Cancel old alpha animations on reopen or mode
  exit. Only intentional input in an owned window pins a preview. Pointer checks recover missed
  tracking exits during preview and end on pin, hide or shutdown. An explicit main presentation
  clears covering expansions and raises its owner. SwiftUI owns the titled frame and toolbar. Window
  geometry, glass preferences and visibility are independent of running tasks and permissions.

`WorkspacePanels` owns the two equivalent surfaces. `WorkspacePanelModel` and `WorkspacePanelView`
retain their file, browser, conversation and terminal tabs through docking and hiding. Capture the
destination panel and source chat before asynchronous work. `WorkspacePanelChrome` hides a compact
companion header on pointer exit, holds it for field/menu/drag interactions and clears those holds
when the window hides. Expanded and regular panels keep their controls. `WorkspaceTerminal` retains
the SwiftTerm PTY through hiding or expansion and releases hidden keyboard focus. Closing the
terminal or shutting down ends the session.

### Sidebar, search and preferences

`SidebarView` and `SidebarMenuView` use compact 13 pt rows. `SidebarHoverCards` shows one
nonactivating, click-through card beside the hovered chat. `SidebarProjectOrder` and the dictation
language are profile-namespaced UI preferences, separate from history and private backups.

Each chat pane owns its ⌘F search through `ChatFindModel` and `ChatFindBar`, including its
transcript destination. Find whole messages, newest first. Only matching messages get `highlight`,
allowing the other Equatable rows to stay skipped. ⇧⌘F searches conversations in the sidebar.
`KeyboardShortcutsSettings` lists the shortcuts.

`NativeSettingsView` owns settings and `NativeTheme` the adaptive appearance. `ConnectionsSettings`
lists connections by purpose. Set `settingsConnection` before `settingsSection` when linking
straight to a connection. Settings tabs use `SettingsRows`, right-aligned controls, `StatusBadge`, a
`SettingsMoreMenu` and explanations in a `SettingsFooter`.

`NativeLocalization` and the two `NativeEnglish` catalogs apply a profile's RU/EN preference live.
Localize UI templates with `L10n.text` and `L10n.format`. Interpolated values, stored user text,
provider IDs and output, and protocol confirmation tokens remain verbatim. Native window titles and
popups follow the language notification while existing windows, tasks, tabs and drafts stay mounted.
macOS owns the language of system controls.

### Completion, questions and unread state

`ResponseAttention` records exact unread response IDs in profile-namespaced UI preferences. The
completion append path registers new replies and errors and sends `ReplyNotifications` when the chat
is out of sight. Acknowledge the exact visible footer in an active reader. Old history, hidden tabs,
covered presentations and passive cube previews leave markers alone. The cube question mark
identifies unanswered questions from the exact live request. Unread counts and the task-running
animation have independent state.

`AppUpdateMonitor` detects a different build in the running bundle. `UpdateOfferButton` renders the
same offer in the sidebar and the compact toolbar. A restart requires an idle workspace, including
calls, dictation and recording. Revalidate the bundle identity again before asking the app to quit.
The separate release check reads the public GitHub
feed, including betas. Only the portable edition defaults to periodic checks.
The six-hour cache stores the check time, validated version tag and installer
availability. Reconstruct URLs from the fixed project repository. A replacement
on disk takes priority over a public download offer.

## Files and documents

`WorkspaceFileBrowser` owns each panel’s location, filter and latest listing request.
Revalidate the conversation and root on return. A file list opened from a side chat
keeps its origin even after a preview replaces the list or main selection changes.
`WorkspaceFileOpening` opens project links and previews through the service bridge.
`WorkspaceAnswerPreview` is a transient document bound to the original conversation.
`native_documents.py` provides bounded project reads and atomic create-only writes. Quick Look
displays Office artifacts.

`WorkspacePDFView` displays PNG pages from `PDFPageReader`. Only the sandboxed `PDFHelper` parses
the original. `native_pdf.py` binds text and raster to the source hash, preserves crop and rotation
and limits each raster to 1600 pixels per edge. Rendering has no authority to attach content,
change history, grant tool access or follow PDF actions. Explicit paperclip selection sends only
the chosen page text through the attachment metadata contract.

`WorkspaceImageView` and `ImageAttachmentPreviewView` share `ZoomableImage` in `ImageZoom.swift`.
AppKit zoom runs from the fitted picture (initially at most 100%) to 800%. Actual size follows the
image DPI. Switch from the 1440-pixel thumbnail to verified original bytes when zoom exceeds
thumbnail resolution. Only an enabled picture receives ⌘+, ⌘− and ⌘0, since hidden tabs stay
mounted.

`AttachmentLibrary.swift` retains pictures, PDFs and project text files carried by a sent message or
task update. Each entry under `<state>/attachment_library/<sha256>/` has `entry.json` and an
`original/` file under its original name. Copy off the main thread, revalidate SHA-256 and exclude
symlinks. Library → Images/Files keeps the entry until the operator deletes it. Transcript
thumbnails and picture/PDF previews can use the verified copy if the original moves, changes or
disappears. Reattaching goes through a temporary copy and normal checks so the bridge never reads
PM's state as an attachment. The library is excluded from private backups.

### Videos in a chat

- `ChatVideo.swift` and `ChatVideoView.swift` handle local identity, preview and per-chat preparation on Mac. `windows/video_files.py` and `windows/video_view.py` implement the same flow on Windows. History stores references and hashes. Only open a source on explicit import, play or send.
- `proto_mind/native_chat_videos.py` owns time ranges and grouping. Keep Swift's integer split and quota estimate in sync. The `show_me` field can carry either one legacy Show Me selection or a `proto_mind.chat_videos.v1` reference. Every video part binds the batch, position, duration, conversation, access mode and packet hash. Validate all parts before sending. Delete temporary packets on every exit.
- Earlier groups use ephemeral read-only threads. Only the last group uses the selected conversation and its tools. A video attachment never enables Show Me repair tools. See `test_chat_videos.py` in both Python test suites and `ShowMeChecks.swift`.

### Show Me

- [Usage and limits](SHOW_ME.md). `ShowMeStudio` owns the one active recording or preview. `ShowMeLinks`, `ShowMeMedia` and `ShowMeRecording` handle imports, time bounds, audio, sampled frames and display/window capture. `ShowMeTurn` captures the origin and short-lived permission. Keep replay identity and response ID bound to the original task.
- `native_show_me.py` validates the private media packet before dispatch. Optional local edits go through `native_show_me_sources.py` using per-file fingerprints, without staging or committing. `native_show_me_review.py` rebuilds the patch and checks its digest and source against the managed worktree before application. Keep the preview read-only and never auto-apply a model result.
- Run `python3 -m unittest proto_mind.tests.test_native_show_me` and `bash scripts/test_native.sh --show-me-only`. The integration check uses a generated movie, local Git repositories, the bridge and a fixture provider. The gallery exercises preview and compact layouts. To exercise a real replay, run `bash scripts/test_native.sh --show-me-only --show-me-replay` on macOS 15+ with existing screen capture permission. This optional check launches a temporary, non-activating test window. It records the synthetic animation in that window alone. It never requests a microphone or sends data to a provider.
- Shared panel controls are in `PanelDesign.swift`. `SettingsNavigation` indexes both interface languages. `NativeSettingsView.context` holds the originating composer for model controls. `ComposerPopover` measures the current page against the parent window bounds.

### Media Studio

[Studio guide](MEDIA_STUDIO.md). Both apps ship the trusted editor
[`media_studio.html`](../proto_mind/media_studio.html). Its native channel belongs only to
the bundled editor. Inline chat previews have a different bridge. A `pm-media` answer is
untrusted draft data. Validate model output with `studio_catalog.draft_from_text` before
presenting it. Only a user-selected file can introduce a local asset reference.

- On macOS, `AppModel.openStudioTab` creates a `WorkspacePanelTab.Content.studio` tab with
  `StudioPageModel`. On Windows, `MediaStudio.open` embeds `StudioTab` in the chosen
  [pane](../windows/panes.py). The chat shortcut selects the existing tab. Unsaved workspaces
  are in memory per chat and pane. The inactive script or lyrics of each track stay outside
  the plan sent for review. The local library and running job belong to the original chat
  even after closing a tab. Progress and completion use the dedicated job bridge.
- Both shells inline `assets/studio-atlas.jpg` and `assets/studio-pulse.png` into the local page.
  The first is illustrative [Studio artwork](../assets/studio-atlas.prompt.md). The second
  is a small copy of the existing Pulse icon. The preview bridge accepts up to four asset
  identifiers per batch, revalidates the files in their owning chat and returns local JPEG
  thumbnails or waveform samples. File paths and service credentials stay on the native side.
- [native_studio.py](../proto_mind/native_studio.py) revalidates the reviewed plan and inputs,
  records the job before dispatch and retains the receipt when delivery is uncertain.
  Recovery can check a known ID and assemble saved clips. Only a new reviewed job may
  submit another billable request. [studio_services.py](../proto_mind/studio_services.py)
  implements provider requests, `studio_login` and `studio_mcp` handle creator accounts,
  and `studio_render` combines verified local assets with the packaged PyAV runtime.
  The Runway avatar order binds either a script and optional voice or one verified recording.
  An avatar response must have readable audio. A single result keeps its original format
  outside the timeline. The editor sets `mix` so even a single ordered track respects its mix.
- [native_public_web.py](../proto_mind/native_public_web.py) supplies the optional API tools
  for public text. It resolves and pins public destinations at every hop. Search and
  workspace tool permissions are independent. API image bytes are validated by
  `native_images` and attached only to the active user turn in `native_api`.
- Run `python3 -B -m unittest proto_mind.tests.test_native_studio proto_mind.tests.test_api_media_web`,
  `bash scripts/test_native.sh --studio-only` and `python -B -m unittest windows.tests.test_studio`
  in the relevant desktop environments. Fixture tests use loopback endpoints and disposable
  chat profiles. They do not establish that a live account has a particular model, quota,
  OAuth permission or MCP tool schema.

## Model providers and live updates

### Task controls and history

See [Tasks and context](TASKS.md) for the operating model. Entry points are
`ChatFlow.swift`, `TaskFlowView.swift`, `CodexTaskActions.swift`, `TurnExecutionModel.swift`
and `windows/{task_flow,flow_view}.py`.

- `native_codex_features.py` reads a disposable CLI schema once per binary revision.
  `native_codex_controls.py` binds controls to one active steering token. Separate sampling
  checks the returned source turn. Only a matching one-time challenge can resolve an approval.
  Keep the reply path independent of the blocked command loop.
- `native_work_sessions.py` captures the provider turn ID and digests of the provider thread
  and account. `native_codex_actions.py` resolves PM run IDs against that record and the
  current binding. Cold actions serialize on the originating bridge. Close idle writers before
  compaction or a goal change. Keep the processing profile stable. Never guess a missing turn.
- `Conversation.nextTasks` and Windows queue preferences store text and order. Admission removes
  the head in the same save as the new user message. An in-memory lease protects continuation.
  Revalidate scope and account before dispatch. An uncertain launch keeps its work record.
  Keep the Codex goal paused server-side so that only PM can schedule another message.
- `PreviewRefresh.swift`, `windows/file_updates.py` and `native_file_tools.py` re-read through
  the workspace reader. Watch the parent too for rename-over saves. Do not mutate an attachment
  already selected for a prompt or overwrite a draft in response to an external write.

Run `PM_CODEX_LOOPBACK=1 bash scripts/run_tests.sh` with the pinned CLI on a Mac to include
the local-provider checks. The Swift path uses
`bash scripts/test_native.sh --codex-loopback "$PWD/proto_mind/tests/codex_transport.py"`.
The harness uses empty temporary profiles, synthetic tool actions and a local response server.
A normal acceptance run should also cover queue and preview behavior without a provider login.

### Codex accounts and usage

`CodexAccounts` binds each chat to an optional account UUID. A nil UUID selects the original login.
Capture it for execution and metadata bridges. Each extra account owns
`codex-accounts/<uuid>/codex-profile`, a catalog, a quota cache and its durable bindings under
`codex_account_threads/<uuid>`. Restore invalidates those bindings. Account names and IDs are UI
preferences, credentials are excluded from backups, and PM memory and local data are shared.
Sign-in/out closes idle bridges for that account.

Changing a chat's account preserves messages, clears model/access and persists a pending session
reset. Clear the pending flag only after exact-binding reset and history save both succeed, before
sending to the provider. The same sequence applies to main, companion, voice and Telegram inputs.

`CodexUsageModel`, `CodexUsageView` and `native_codex_usage.py` read subscription metrics without a
model turn. Usage reads, exact live steering and bounded local attachment previews have independent
queues. Ordinary operations stay serial within each bridge. For an explicit earned reset,
`native_codex_reset.py` persists the account-bound attempt key before consumption and reuses it
after uncertainty. The reset journal is outside restored backups.

### Claude Code

`ClaudeConnection` uses the official unmodified Claude Code login under `claude-profile`. The CLI
owns its credentials. `native_claude.py` runs one isolated SDK worker/process group per turn, with
PM memory, context and history. Plain chat disables tools. Full Mac needs a fresh conversation grant
and an exact-turn workspace check. Changing provider revokes access. Brother Persona is outside this
integration. For auth, session behavior and packaging, see
[Claude in Proto-Mind](../CLAUDE_CONNECTION.md).

`native_claude_sessions.py` holds a persistent per-conversation lease through the confirmed result.
Durable bindings cover conversation, account, workspace, access/tool mode, system-prompt hash and
private-restore generation. Claude Code resumes with the first system prompt, so fresh memory and
Observer context travel in each turn's message. New sessions bootstrap at most 300,000 Unicode
characters across 2,000 local messages, marking omissions and preserving individual message length
within the overall budget. Session records and provider rollouts stay outside private backups.

The `<conversation>.leaf` record matches the session and confirmed answer hash to its transcript
UUID. Resume at that answer. A later meta entry can end in a synthetic “No response requested.”
If Claude Code writes the answer's parent last, its default chain ends before the answer.
`native_claude_transcripts.pin_resume_point` appends Claude Code's explicit `last-prompt` record
when the transcript points elsewhere. If the answer is outside the inspected tail or the transcript
cannot be safely updated, the worker uses plain resume. A remaining `--resume-session-at` refusal
is `resume_point` and preserves the session. Interrupted turns use plain resume on the next
authorized turn. `Conversation.incompleteRequestMarker` keeps failed requests in provider history
while the continuity hash skips them.

Codex keeps the most recent 64 activity rows and a separate early_file_changes list in the receipt.
Its compact ledger holds up to 400 evicted file edits and 256 KiB of encoded metadata.
CompletedFileChanges merges by tool ID and withholds totals for incomplete summaries.

Claude tool calls map to shared public row kinds. The end-of-turn `proto_mind.claude_agent_run.v1`
receipt retains the latest 64 actions whole and all earlier file edits without diffs
(`file_changes_complete`). Line counts come from Claude Code's structured patch (`tool_use_result`).
Read file contents stay out of receipts. Count usage by provider message ID because result totals
can include earlier turns.

`ClaudeAccountModel` observes catalog and quotas independently. `native_claude_metadata.py` reads
initialization and the pinned CLI `get_usage` control message in a bounded worker without a model
query. Revalidate the account, retain resolved model IDs and distinguish stale or missing quotas.
Authentication changes wait for active Claude tasks. `requirements-claude.txt` pins SDK dependencies
in a separate interpreter. Portable packaging preserves Anthropic's binary and signature.

`LimitContinuations` schedules an ordinary `sendExternalTaskMessage` after a Claude usage-limit
error when the operator chooses it. It stays bound through dispatch to the original chat, workspace
and limit report. Revalidate the model, reasoning effort, access mode, cloud consent and observed
Claude account before any continuation. A project change cancels it. `ChatMessage.limitResetsAt` comes from the rejected
`RateLimitEvent` via `ClaudeLimitError`. A later exhausted window can postpone the send. Each click
allows at most three sends across repeated limit errors.

### API models and steering

`ModelAPIConnections` keeps nonsecret profiles in namespaced UI preferences and destination-bound
credentials in Keychain. API turns and automations read credentials off the main actor.
Keep a waiting turn in preparation until macOS answers. After awaiting, verify the original launch,
authorization and connection before consuming a draft or dispatching. A late grant after Stop must
have no effect. Credentials and credential-bearing RPC parameters stay out of history, logs and
exports. `native_api.py` supports Responses and Chat Completions with core memory and selected
context. PM tools in `native_api_tools.py` require per-chat opt-in. Preserve completed function-call
IDs and opaque Responses reasoning state. Stop closes owned connections. An uncertain action or paid
request requires an explicit retry. API mode does not imply Brother Persona.

`TaskUpdates.swift` and `native_steering.py` bind updates to the active main Codex or Claude turn.
Save each update inside the original user message before sending it. Revalidate the selected
attachment hashes under the original workspace and protected-root rules. Previews stay local.
Delivery uncertainty is recorded without automatic resend. Selector turns do not accept steering.
`PublicMessages` separates answers at user-input boundaries. `TaskUpdatePlacement.swift`
projects the source message's corrections into the matching public timeline at the
captured work-log and entry IDs. Missing anchors in old archives keep the source layout.
`native_activity.py` adds localized action captions to existing tool receipts. Work-log
entries keep only tool references. The caption parser is display-only and never runs commands.

### In-chat questions

The Mac and Windows chat views share the same interaction. Selecting a reply fills
an editable field. Only Send or Return submits it. The ordinary composer, files and
draft stay separate. The per-turn hint in `native_activity.py` prefers the workspace
question tools when both are available, without changing provider session bindings.

`Clarifications.swift`, `ClarificationCard.swift` and `windows/clarifications.py` also
recognize a short question followed by two to six distinct list items in public
assistant text. During a task this uses the existing steering channel. Once the
answer has finished only the latest message can start a follow-up. Structured
questions instead resolve the original question ID once. Closed history is inert.
The choice labels themselves never authorize messenger tools. Key structured prompts
by the question and originating turn. On macOS the optional source message ID gives
saved replies that link even after a restart. On Windows closed prompts stay out
of active lists while suppressing text echoes. Keep manual input across stream
completion and invalidate selected text when its options change. Preserve literal
file globs when unwrapping Markdown. Reply drafts stay in memory until explicitly
submitted or moved into the chat draft.

Use `bash scripts/test_native.sh --clarifications-only` for the Mac checks and
`python -m unittest windows.tests.test_home` for the Qt flows with disposable data.

The Claude worker advertises readiness after writing the prompt, writes updates into the running
session and tracks the echoed message ID. If an update arrives after a final answer, wait for the
follow-up turn that Claude Code starts.

## Pulse, schedules and external agents

See [the user guide](../AUTOMATIONS.md). The home chat is a normal conversation with one
per-profile identity, outside the project groups. `HomeChat.swift` handles pinning, naming, routing,
approval and the home-only commands. `HomeChatView.swift` owns the controls. Windows uses
`windows/home.py` and `windows/agent.py`. Keep `AppModel` as the only Mac conversation writer.
Home routes contain a local reference to the saved connection. A tool gets an opaque route ID,
display label and model, with no connection secret. Check the current map again at creation.
A new thread has its own permissions. Validate the target, active request and current grants
again after any handoff review. Do not report an accepted or preparing request as completed.

`proto_mind/native_workspace_tools.py` owns the shared schemas and the two home catalogs.
Both the bridge and desktop enforce the effective tool set. The narrower catalog lets a
chat-only Codex or Claude coordinator work with PM tasks without enabling computer use.
`pm_control` cannot be inferred from text, a task title, an ACP message, a project or a
delegated input. Any change to tools must also update instruction contracts, durable thread
reuse and each provider's actual tool list.

The v3 full-access Codex activity contract freezes the coordinator-only tool
names issued on that channel under `tools.workspace.home`. Ordinary and older
contracts omit the field. Check the observed tool name against that frozen
scope. Completion echoes must match the original call ID, name and active turn.
Never store arguments or message text in activity labels.

A direct PM Remote send to the shared full-access home chat keeps the desktop
draft untouched. Mark only that authorized path with `pm_paired_messengers`.
It adds the four messenger tools to the existing full-access catalog, with
its own provider instructions. Revalidate the device and shared chat on every
action. Voice, Telegram bot, delegated, automation and background messages
cannot select this route. Codex `sleep` events are display-only pauses with
a requested maximum duration. The desktop never sleeps inside its event loop.

`AutomationCenter.swift` and `windows/automations.py` drive the same bridge protocol in
`proto_mind/automations.py`. Calendar math is in `automation_schedule.py`, local RU/EN intent
recognition in `automation_intent.py` and pure state changes in `automation_jobs.py`. Persist
each revision before proceeding to the next step. The dedicated bridge holds a single-use
ticket, then a bounded sample. Sources never return login material to the model. The scheduler
rechecks the connection and owns a separate inference with no PM tools or conversation
state. Record the attempted call before dispatch. A lost response pauses the job for review.
Writes use a new, fixed-name report and compare its bytes on disk before success.

Mac protects the schedule book with a dedicated Keychain key, AES-GCM, a writer lease and a
snapshot check in `AutomationStore.swift`. Windows uses the profile lock, a checked snapshot
and one atomic DPAPI envelope. Keep IMAP credentials outside the spec, job and chat. Keep the
book out of conversation exports and automatic restore. Fresh profiles start with no jobs.

`proto_mind/acp_agents.py` defines launch presets, file checks and discovery. Only an
operator-reviewed program can be passed to `native_acp.py`. Each turn creates an ACP session
in a temporary directory, streams public reply text and closes the stdio process. The CLI
uses its own login and local authority. `ExternalAgents.swift` and
`windows/external_agents.py` bind the verified program identity to the profile. Review
the file again after an update. Do not silently fall back to a different executable.

Run `bash scripts/test_native.sh --automations-only` for both new native suites and
`python3 -m unittest windows.tests.test_automation_core windows.tests.test_acp proto_mind.tests.test_home_tools`
for the platform-independent contracts. The Windows Qt environment also runs
`windows.tests.test_automation_desktop` and `windows.tests.test_home`. Both desktop suites
exercise real bridge processes against local HTTP fixtures. No paid model is needed.

## Workspace tools and external input

### Tools and Computer Use

`WorkspaceAgentTools` and `native_workspace_tools.py` bind calls to the running conversation,
request, provider/account/project and active permission generation. Native Full Mac clients
explicitly request contract v3. A turn has no total-duration or activity cutoff. Individual RPC and
tool deadlines still apply. Historical v1/v2 readers and the old request default support older
clients. Public previews are bounded separately. Mark trimming as partial and preserve original
input, contracts, lineage and tool rows referenced by a completion snapshot.

API tool access is a per-chat opt-in invalidated by private restore. Mac delegation grants one child
turn for the session and is nonrecursive. `pm_send_task_message` includes an origin header naming
the source task and model. Structured questions persist in the original conversation. A late answer
enters as new input and grants no authority to an expired call. Continuing requires user action.

Claude Full Mac gets `pm_screen_capture`, `pm_screen_zoom`, `pm_computer_action` and
`pm_computer_batch` through `ComputerUseController`, shaped after Anthropic's
`computer_toolset_20260801`. It uses PM's Screen Recording and Accessibility grants. Coordinates
refer to pixels of the turn's latest capture. Per-app captures activate the target. Actions verify
it owns the topmost window at the point, or is frontmost for keys. PM stays visible beside a named
target when possible. Desktop captures and potentially obstructed input temporarily hide PM.
Restore without activation after the call unless the mouse remains held. These tools stay
outside the workspace catalog hash. Each PM instance queues these calls through ComputerInputQueue.
The lease covers the entire batch and optional capture. Stops cancel waiters and active calls, with
key and button cleanup before handover. Another owner's capture invalidates the previous mapping.
The Python event carries an expiry. Reject batches estimated above 75 seconds before input and
cancel delayed calls before the bridge deadline. Add capabilities as new tools or optional fields because a
resumed Claude session can retain an older schema. API chats exclude them.

Codex uses OpenAI Computer Use. Only the verified signed helper receives its installation
`CODEX_HOME`. The server uses PM's private profile. Await scoped `turn-ended` through the live Codex
parent before closing it, including on Stop or failure. A zero exit with the wrong installation home
can be a no-op. Report an unconfirmed release, preserve the saved Full Mac selection and leave the
shared desktop service running.

`ConversationExecution.preview` holds one in-memory observation. `ActionPreviewView` floats over
the transcript viewport. The Windows equivalent is a child of the scroll area's viewport.
Only the card occupies space over the chat. It starts at the bottom right when messages fit
and at the top right for longer threads. Dragging the title overrides this placement for the
current task. For Codex, the client requests `live_preview` only with a grant.
`native_computer_use.computer_preview` projects signed helper events onto an ephemeral bridge
channel. Keep it separate from activity and persistence. Claude uses the existing capture JPEG
and the capture's pixel mapping. Browser actions strip the local target from the provider reply
and schedule a bounded WebKit snapshot through `BrowserActionPreview`. A fresh inspection may
coalesce with a click on the same page. Recheck the source, turn, document and viewport after
asynchronous work. Stop and grant revocation clear frames and pending decoders. The last frame
expires after 45 seconds of inactivity. Run `bash scripts/test_native.sh --workspace-tools-only`
for the isolated WebKit, coordinate, ownership and cleanup checks.

`WorkspaceServices` owns explicit stdio and Streamable HTTP MCP connections with Keychain
credentials and observed catalogs. Keep one session per task and service across calls. Close all
task-owned workers, transports and catalogs on completion, Stop or disconnect, including idle ones.
Queued mutations cannot start after EOF. Failed sessions stay closed until explicitly reconnected.
Journals exclude tool arguments, results and credentials.

### Browser and messengers

`BrowserView` owns manual WebKit navigation. WebKit permits passkeys for an embedded browser's
associated domains. Other domains need Apple's browser entitlement, which a locally signed PM cannot
carry. A page-world script reports modal WebAuthn requests and leaves conditional autofill alone.
The tab offers the default browser at the page where sign-in started. Take the host from WebKit
frame info.

`BrowserSuggestions` builds rows locally from a bounded in-memory site list and
shortcuts. Only completed non-messenger web navigations contribute an origin.
Keep keystrokes, paths and URL parameters out of history and suggestion requests.

`BrowserContext` and the Qt client use `proto_mind/browser_reference.js` in isolated worlds.
Both check the listed page revision even when navigation reuses the address.
Voice references can use a selection. Full browser inspection enumerates controls
separately. Keep forms, editable content and hidden text out of page excerpts.
Revalidate navigation and preserve the URL, partial marker and untrusted-source boundary through
user messages and steering. Draft handoff preserves text and attachments. Voice captures the exact
browser and conversation IDs. `WorkspaceAgentBrowser` uses observed elements in the isolated world,
consumes snapshots on action and rejects stale targets. Manual messenger excerpts require a selection.

Home messenger tools use `MessengerTools.swift`, `windows/messenger_tools.py`
and the same bundled `proto_mind/messenger.js` in isolated content worlds.
They use a fresh handle for the requested side tab. A quote can come from the
originating instruction or an accepted operator correction on that exact turn.
After a clarification the quote only identifies a proposal. The current desktop
must confirm the particular service, dialog and message in a dedicated preview.
Approval belongs to the waiting invocation and expires with it. Never infer
approval from a substring of a question reply. On Windows the pending draft and
queued task carry a reply marker until the text is consumed or cleared.
Paired authorizations remain live checks and are never restored from history.
Recheck the active turn, selected tab, service origin and current chat before
changing a draft or sending.
A dialog token is consumed once. WhatsApp rows can select on mouse-down. Activate
the observed title and check the chat header before issuing a dialog token.
Controlled editors may apply an insertion asynchronously. Issue it once, then
check the same editor and exact text on two later polls. A changed draft or
recipient stops the action. Require a single visible send control and never
fall back to a global Return. A visible outgoing bubble is weaker evidence than
delivery. WhatsApp may report a delivery mark only for the new matching
outgoing row. Ignore marks from quoted replies and other messages. After
uncertain dispatch, keep the operator in charge of any retry.
The test page in `windows/tests/messenger_fixture.html` uses no network and fakes
the outbound message locally in both engines.

`MessengerConnections` gives Telegram and WhatsApp distinct persistent WebKit stores per
profile/service. Ordinary browser tabs are ephemeral. A reset closes matching tabs before clearing
data. `TelegramRemoteModel` accepts fresh direct private messages from the locally paired owner for
an explicit chat allowlist. Keychain stores the bot token. `TelegramRemoteStore` keeps the pairing
and cursor outside restored backups. Hold its exclusive lease and advance the cursor durably before
processing a command.

Telegram uses `sendExternalTaskMessage`, sharing the voice execution path. Preserve drafts and
recheck authorization after preparation. Route results by original conversation and source through
the ordinary completion save. Revocation or disconnect suppresses replies while accepted work
continues. New remote chats start without inherited Full Mac selection. Keep credential-bearing URLs
out of logs, surface uncertain sends/actions and use disposable profiles with fake transports for
tests.

### Voice, dictation and iPhone

`MacVoiceConversation` connects Apple Speech and system synthesis to a normal
chat turn. Snapshot the conversation, project, account, model and access mode.
On change, reject unsent work and suppress stale callbacks. A local Ollama or mock
turn can run without cloud consent. Every other provider retains its consent check.
Never reuse a running task as a new Mac voice turn. The preview-only dictation
button remains independent of the voice auto-send preference.

With interruption enabled, the Mac call owns one recognition task during playback.
`PlaybackInputGate` applies a short in-memory look-behind only while a reply is being read.
`PlaybackTranscript` filters likely playback and separates the user's words from a revised partial.
Loudness alone cannot trigger a turn. On interruption, stop synthesis, keep the same recognition
stream and honor the chat's send mode. A standalone stop is local. An ambiguous number needs review.
Renew a completed echo-only recognition task during a long answer, with a guard against rapid restarts.
Capture, playback and call tokens have separate lifetimes. Mute, hangup and a destination change
must invalidate the relevant callbacks. Test speaker leakage on hardware as well as with fixtures.

`VoiceChoices` lists installed macOS voices per dictation language and the built-in GPT Live voices.
Only Mac previews go through `ResponseReader`. The Live speaker and `LiveCommandModel` are
locked during a call. Store the selected command ID under the profile-scoped voice key in
`UserDefaults` (Windows uses the profile preference `voice.commandModel`). Only the
[Responses delegation](https://developers.openai.com/api/docs/guides/live-delegation)
field `session.delegation.responses.model` changes. Omit it from context updates. Keep the
allowlist and standard text rates aligned with `windows/live.py` and the
[OpenAI rate card](https://developers.openai.com/api/docs/pricing). Do not retry rejected
commands or switch paid models without a new choice.
The two modes share `FloatingVoiceView`, `VoiceControls` and `VoiceOrb`. Meter updates go to
`VoiceLevels` so the entire call window does not redraw on every audio buffer.

`LiveVoiceModel`, `LiveVoiceTransport` and `LiveVoiceAudio` own the explicit GPT Live API call.
`LiveVoiceProtocol` validates completed Responses function items. `LiveVoiceTools` routes commands
through captured executions and preserves editor drafts and attachments. Hanging up closes audio
while accepted tasks continue. `LiveVoiceKeychain` owns credentials outside state and backups.

Live reply mute is a one-call playback choice. Both transports converge on
`session.output_audio.delta`. Drop muted deltas before decoding, flush the local
player and clear speaking indicators, including Duck on PM Remote. Keep input
mute, transcript, video and delegation independent. Skipping the greeting is
local to the opening sequence. Never restart a paid session to change playback.
The offline render test uses opposite tone polarities to detect stale samples.

### Workspace color and Pulse

`InterfaceColors.swift` keeps a profile-specific hue outside conversation files.
`WorkspaceColorSettings.swift` and `windows/color_settings.py` expose the same presets
and 0–359 slider. Keep the original artwork in `assets/pulse.png`. Both clients
tint it locally. Change the palette without replacing an active editor or chat.
`WorkspaceColorChecks.swift` and `windows/tests/test_appearance.py` cover this path.

### Live voice with a screen

Starting with 0.87.0, [live screen sharing](LIVE_SCREEN.md) uses the following routes.

- The app alone posts an SDP offer to OpenAI after authorization and actual microphone
  flow. LiveVoiceRTC and windows/live_rtc.py keep credentials away from the isolated
  Python helper. No new HTTP session is opened on an uncertain result.
- proto_mind/live_rtc.py negotiates Opus and a send-only H.264 transceiver.
  The helper attaches the video track only on an authorized source's first frame.
  A new ID invalidates outstanding work. Outbound byte growth drives the live badge.
  Native capture uses ScreenCaptureKit on Mac and Qt Multimedia on Windows.
  Sharing never creates files or calls the attachment pipeline.
- WebSocket handles audio-only sessions and short paid speaker previews.
  Screen sharing leaves command routing and per-task permissions unchanged.
- For offline checks, prepare the media runtime with scripts/prepare_live_runtime.py
  as in scripts/build_native_app.sh. Run the commands below with the same Python.
  The optional window check needs macOS 14.4 or later and an unlocked desktop.
  It selects only a synthetic window owned by the test executable.

```sh
python3 -I -B scripts/test_live_peer.py -v
bash scripts/test_native.sh --live-voice-only --live-peer-check --live-window-check
QT_QPA_PLATFORM=offscreen PM_LIVE_PEER_CHECK=1 python3 -B -m unittest windows.tests.test_voice
```

Ordinary voice tests use fixtures. `PersistentAgentAccess` stores a conversation/workspace selection
in preferences v3 and issues fresh bridge tokens. Private restore clears the selection.

`DictationModel` and `DictationSpeech` insert Apple Speech results into the captured draft. Use
utterance delegate boundaries to retain completed speech separately from the revisable partial.
Apple may reset `bestTranscription` after a pause in the same task. Preserve manual edits and other
conversations when results arrive late. The operator submits the draft. Dictation, Mac voice and GPT Live have
exclusive microphone ownership.

`MobileRemoteModel` starts disabled on each PM launch. `MobileRemoteHTTP` listens on IPv4 loopback
and the operator's private Tailscale Serve endpoint provides HTTPS. Pairing needs an expiring
one-use code and approval on the Mac. The iPhone holds its token in Keychain, outside drafts, logs
and URLs. The Mac holds only its hash. `MobileRemoteStore` keeps the exclusive lease, allowlist and
receipts under `ProtoMindConnections`, outside restored backups. Restore generation changes
invalidate authority.

Reserve exact command IDs durably before dispatch through the shared execution path. Reconcile
receipts after timeouts and restarts. Live updates and Stop bind to the exact run.
The preparation ID becomes the bridge request ID. A cancelled preparation cannot claim a new turn.
The optional questions field in a transcript carries just the live unanswered questions. Answer
commands include the question ID in the receipt fingerprint and resolve only within that turn.
Transcript pages fill from the newest end and preserve chronological order. A shortened message
has a content revision. The iPhone can read the next part through
`GET /v1/chats/{chat}/messages/{message}?part=1`. The Mac checks the same device, chat and role
permissions on every read and splits text on character boundaries. The client rejects mismatched
message IDs, parts and revisions. Both apps use `MobileRemoteProtocol.swift`.
Integer milliseconds keep fingerprints stable. For the client, pairing
and device checks, see [PM Remote for iPhone](../ios/README.md).

### Duck and PM Remote

`DuckState.swift` and `windows/duck.py` mirror the same cues. The first six use
`gesture` on the wire. New cues travel in `extraGesture` so 0.3.3 clients can
ignore them without terminating the stream. The hat is a device preference.
Inline art, rotation, the animation clock and the board remain on each surface.
Only normalized stride and ride values go to the walker's own local web view.
`DuckTrail` and `windows/duck_walk.py` interrupt a performance for a task and
suppress ambient rides and arrival gestures when motion is reduced.

The [Duck guide](DUCK.md) covers the desktop and tablet surfaces. The renderer
[`duck.html`](../proto_mind/duck.html) is a local, silent Canvas app with a
one-way, typed input. It supports a transparent compact surface and a full scene.
`DuckSurface.swift` and `DuckState.swift` compile into both Apple apps. The Qt host
is [windows/duck.py](../windows/duck.py). Springs and blinking run locally.
Keep the Swift and Python beat tables in sync. Use monotonic elapsed time and
sample fresh event ages only. Night doubles elapsed idle time without changing
animation speed. An optional v1 `gesture` accompanies an idle or sleepy frame
only. The tablet combines its own activity with the incoming pose locally.
A parked renderer needs one unconditional frame on resume to seed its clock.
Check actual eye pixels after waking as well as the native parked flag.
Desktop and tablet audio preferences are independent. Animation and camera,
microphone, screen, conversation, and model permissions are separate.

[DuckWalk.swift](Sources/DuckWalk.swift) and [windows/duck_walk.py](../windows/duck_walk.py)
place a nonactivating, input-transparent surface beside the existing core. Keep
the per-profile walk switch independent of the core style. A PM Remote lease,
screen lock or shutdown tears down the surface and its timer. Never put gait
fields or target geometry in DuckFrame or the remote stream. The local artwork
receives phase, effort, wing lift and heading only. Walking cannot grant tools.

Use a monotonic clock and a single expiring target owned by its request. Only
validated tool events can replace it. Keep the signed Codex preview relative
to its own matching window. Claude supplies Quartz points, and the Windows
driver supplies physical pixels. Convert only a visible browser viewport with
a current target. Avoid desktop-wide screenshot or accessibility polling.
The motion tests use paired route fixtures with mirrored vertical axes,
WebKit foot contact pixels and native Windows focus and hit testing.

`GET /v1/duck?seat=below` (also left, right or above) uses the existing private
endpoint and paired bearer credential. Streaming requires per-device Duck
permission, independent of the shared-chat allowlist. A single foreground lease
carries bounded SSE records only. A stale transport cannot release its replacement.
Initial authentication and permission checks precede the first frame. Recheck the
lease, approved device and current connection while streaming. Stop, disconnect
and revocation release it. The mobile client never retries mutations on reconnect.
The character flag for the existing home chat is a style hint only. Never add
credentials, chat titles, text, open paths, raw pointer coordinates or PCM to
DuckFrame. Voice messages use the existing reviewed command protocol.

Run `bash scripts/test_native.sh --duck-only`, `python3 -m unittest windows.tests.test_duck`
and the ProtoMindRemote scheme tests. For iOS edits regenerate the project with
`xcodegen generate --spec ios/project.yml`. Keep the portrait and landscape
layouts, paired device scope and silent local preview covered.

## Checks and builds

- **Python.** [scripts/run_tests.sh](../scripts/run_tests.sh) uses the project Python selector for
  [tests](../proto_mind/tests/) and compile checks. `test_flow.py` aggregates `test_flow_*.py` and
  `flow_fixtures.py` supplies shared fixtures. Add flow tests to the relevant topic and keep the
  aggregate and provenance inventory aligned.
- **Windows.** See [Windows desktop checks](../windows/TESTING.md) for the Qt client, installer
  and cross-platform history and phone tests. On a Mac, the optional pytest pass includes the
  Windows suite when PySide6 and PyAV are present. Windows CI runs the desktop suite explicitly.
- **macOS.** [scripts/test_native.sh](../scripts/test_native.sh) builds Native and runs the
  [Native checks](Tests/) with temporary Python fixtures. Most fixture Codex turns disable auto
  skills. `autoSkillsCodexTurn` exercises the default enabled path, verified sources and local
  match. The suite compiles `ios/Shared`. An iOS SDK build and an actual iPhone exercise different
  paths.
- **Visual and performance checks.** `--ui-gallery <dir>` renders representative PNGs using a
  disposable profile without a bridge or visible window. Real sidebar material and pointers need a
  live window. `--perf-bench <messages>` measures main-thread load during idle, streaming and
  scrolling in a real conversation while a task runs. Its window appears for about 15 seconds.
  `--perf-sample <dir>` adds `sample` profiles and a window capture.
- **Local build.** [scripts/build_native_app.sh](../scripts/build_native_app.sh) normally outputs
  `dist/Proto-Mind Native.app`. New conversation bridges in this developer app load Python from the
  working checkout. When replacing a running bundle, set `PROTO_MIND_NATIVE_OUTPUT` to a staging
  path, verify the build, swap by rename and retain the previous bundle. The script uses “Proto-Mind
  Local Signing” from the login keychain when available, or `PROTO_MIND_CODESIGN_IDENTITY`. Stable
  signing preserves macOS privacy grants. Ad-hoc signatures bind them to a particular build.
- **Distribution.** [scripts/build_portable_app.sh](../scripts/build_portable_app.sh) and
  [scripts/package_native_app.py](../scripts/package_native_app.py) build the Apple Silicon
  distribution with pinned Python and Codex runtimes. `LaunchConfiguration.codeRoot` identifies
  installed source and `projectRoot` mutable core storage. Portable `ProtoMind/core` and
  `ProtoMind/native` are sibling namespaces outside the bundle. Keep personal state and the
  developer installation separate from release packaging. Use `--profile-root` for disposable QA.
  [macOS installation](../INSTALL_MACOS.md) and [distribution notes](Distribution/README.md)
  describe first launch and signing.
