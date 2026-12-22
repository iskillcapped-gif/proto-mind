# Proto-Mind 0.91.6 for macOS — beta

Requires an **Apple Silicon Mac (M1 or newer), macOS 14 or newer**. Intel Macs
are not supported by this package. The main workflow is available in English and Russian. Choose a language in
the welcome screen or Settings → Appearance; the interface updates immediately.
Technical core reports may still contain Russian.

## Before updating

Close the installed app before replacing it in Applications. Keep the original
Mac Keychain key for protected history. Private backups leave Studio media,
settings and automations on the device. Export your Studio work separately
before a full reset. For older Claude limit reports without an account ID,
check the login and continue the task manually.

## Install and connect

1. Open the DMG and drag **Proto-Mind.app** to **Applications**. Eject the DMG,
   then launch Proto-Mind from Applications.
2. Follow the welcome screen for your **own ChatGPT account with Codex access**,
   or open **Settings → Connections → Claude · Claude Code** for the official
   Claude sign-in. Choose the provider and model in the chat. Available models
   and limits depend on your account; subscription tasks do not require an API
   key. Claude Console/API login has separate billing.
3. Enable cloud processing when you are ready to send messages to a cloud model.
   This consent is separate from signing in. You can skip setup and reopen it
   from Menu → Settings → Models → first connection help.

Open **Pulse** in the sidebar to coordinate multiple chats. For a first
offline check, open **Automations → Reminder**, review the time and choose
**Save and enable**. Leave PM running. External ACP agents require separate
installation and sign-in with their own tools.
[Examples and privacy](https://github.com/iskillcapped-gif/proto-mind/blob/v0.91.6-beta/AUTOMATIONS.md)
· [Инструкция](https://github.com/iskillcapped-gif/proto-mind/blob/v0.91.6-beta/AUTOMATIONS_RU.md)

Python, Codex and the official Claude Code runtime are included. Homebrew, Node,
Xcode and the source repository
are not needed to run the app. Developer tools needed by your own projects
are still separate installations.

**This build is locally signed for beta testing, without Apple notarization.**
macOS may block a downloaded copy because the developer cannot be verified.
If you trust this beta, first try opening the copied app, then go to
**System Settings → Privacy & Security → Open Anyway** for Proto-Mind and confirm
the system prompt yourself. This makes an exception for this app only; do not
disable Gatekeeper or other system protections. If macOS reports malware or a
damaged app, stop instead of overriding that warning.

See [Apple's instructions](https://support.apple.com/en-us/102445). A Developer
ID-signed and notarized release is a separate distribution step. This beta has
been checked locally with a disposable profile; a second-Mac trial is still
pending.

## Compare two videos

Drop both files onto the chat, or choose **+ → Videos…**. Check their order
and click each speaker icon to choose which audio to send. Select a Codex
model that accepts images and, for sound, audio. Try asking “At what point
does the second recording differ from the first?”

You can attach up to six files of 2 GB each, up to two hours in total. PM
shows the request count before you send. Each request uses your account
quota. The model receives sampled frames with timestamps and the selected
audio. It can miss brief changes. For a closer look, use Show Me to select
a short interval. Keep the originals in place to replay them.

## Try an interactive answer

Select **+ → Interactive demo** in an empty chat to try the wave controls without
an account. For a generated answer, review the source before choosing **Run**.
Use example data. Closing the preview discards its controls and preserves the source.

[Send private feedback](https://virencore.com/feedback/) · [Оставить отзыв](https://virencore.com/ru/feedback/)

## Working in several chats

Hover over the cube and click the list button to open Task center. Choose a
reply to a pending question, open its chat, or stop an individual turn. Stopping
a task leaves any changes already made in place. The Mac input queue covers
Claude screen actions within this copy of Proto-Mind. Coordinate other apps
and Codex screen control separately.

Hover over the active project folder in the sidebar to save a window layout.
Click its colored icon to restore the layout. Right-click the folder to update
or forget it. New browser tabs reopen the site origin without paths or query
parameters. A restored terminal needs an explicit click on **Start shell**.

## Project tools

- **Window positions.** Changing the project in the main chat restores its
  window geometry and panel visibility, including detached windows. Open
  tabs remain in place. To keep the same positions across projects, disable
  **Settings → Appearance → Remember windows per project**. Manual layouts
  still work separately.
- **Bookmarks.** Click the star in a browser tab, check the displayed URL
  and save the page. You can search by title in the address field. Use the
  star again to rename or delete an entry. The local list holds up to 100
  links per project. Chats without a folder each have their own list.
  Bookmarks keep titles and paths. Query strings and fragments are removed
  except for the video ID of a YouTube watch page. The saved URL may reopen
  a more general page. Clearing recent sites leaves bookmarks intact.
- **Read aloud.** Click the speaker below a reply. macOS reads the answer
  using system speech. No microphone, model request or voice API key is
  needed. Click again or use Stop in the sidebar. Starting dictation or
  a voice conversation ends playback.
- **Compare.** After a task ends, use **Compare** beside a filename. The
  wide view lines up the two sides. Smaller panels show inline edits.
  Codex may provide a combined patch. Otherwise PM lists the saved edit
  steps. The task log can contain excerpts of edited files. Older logs,
  shell-only changes and binary files may have no text comparison. The
  view never reads your current files or resets any changes.

## Browser material and results

Starting in 0.77.1, the browser suggests recent sites and common destinations
locally. PM remembers up to 40 site origins in memory for this session, shared
between ordinary browser windows. Recent sites exclude paths, queries,
fragments, sign-in details and messenger tabs. Use **Clear recent sites** to
forget the list. Typing does not contact a search service. Selecting the search
row or submitting a multi-word query opens DuckDuckGo.

The folder icon in a panel opens that conversation’s project. Use the folder path
to go up or return to the root. Reopening the folder preserves your filter.
Right-click a file to copy its path or show it in Finder. Opening a document
previews it. Choose the paperclip to attach supported files to the original chat.

Open a page in a panel, optionally select a passage, then choose **Use in a task**.
Review the captured text and destination, add it to a draft and send. The source
link and bounded text snapshot are saved in the message. Forms, images and
embedded frames are excluded; no page is continuously shared. The same explicit
workflow is available through GPT Live. A completed response can be opened beside chat.

The DMG includes `DemoProject`, a fictional brief and a walkthrough. It contains
no account, API key or pre-generated answer.

## Optional features

- **Mac voice (0.77.1 and later).** Choose **Menu → Settings → Voice** and use
  the waveform button by the menu or the microphone on the cube. Apple Speech
  transcribes what you say and macOS reads the reply. For languages without
  on-device recognition Apple can process audio on its servers. The selected
  chat receives the text and retains the exchange in history. No separate voice
  fee or OpenAI voice key is required. The model’s usage limits and charges still
  apply. For a local model choose Ollama. By default, PM sends after a pause in
  ordinary chats and waits for **Send** with Full Mac access or API models.
  Switching chats ends Mac voice. Ending voice leaves accepted tasks running.
  The composer microphone still dictates a draft that you send yourself.
  Select an installed voice and use **Preview
  voice** to hear it. PM remembers the choice for each dictation language.
  **Interrupt by speaking** keeps the microphone on during replies. Start your
  correction while PM is speaking or say “Stop” to end playback without sending
  another message. You can also interrupt with the button. If the speakers are
  picked up by the microphone, try headphones or turn off **Interrupt by speaking**.
- **GPT Live.** Choose this mode in **Settings → Voice** for OpenAI’s real-time
  conversation and task controls. Audio is sent to OpenAI. This requires your
  own API key and is billed separately from ChatGPT. Existing profiles with a
  saved voice key keep this mode until you choose another one. Opening settings
  does not start the microphone. Choose the speaker and **Command model**
  before the next call. The command model handles spoken requests at its own
  API rates. Each chat keeps its own model, memory and permissions.
  Use the play button to hear an available OpenAI recording. Other speakers
  show an API label and require confirmation to generate a paid sample. The
  short greeting uses no microphone or chat data. Replay a generated sample
  from memory during this app session without another request.
- **Change the workspace color.** In **Settings → Appearance → Interface color**,
  select a preset or drag the slider. The workspace, cube and Pulse avatar
  change together. **Reset** returns to the default palette.
- **Share a window.** Select GPT Live 1.2
  with **Audio only** off. In a connected call, press the eye and choose
  a window or screen in the Mac picker. Drag over the preview to narrow
  the area, then press **Share**. Stop video with the orange square.
  [Privacy and API rates](https://github.com/iskillcapped-gif/proto-mind/blob/v0.91.6-beta/native/LIVE_SCREEN.md)
- **Manage a task by voice.** With Mac voice, say “Task status” or “Stop the
  task” in the current chat. Give a correction while a supported Codex or
  Claude task is taking updates. The chat’s access and send rules still
  apply. With GPT Live, ask for a project, a task or its status in your own
  words. Check the chat for delivery and results.
- **Fold the conversation.** Minimize the voice window to show the animated
  orb where the cube lives. Use its three buttons to reopen the call, mute
  the microphone or hang up. A normal workspace remains open. If the cube
  was already visible it returns when you expand or end the call.
- **Mac access:** use the access selector in the composer. Chat-only is the
  default. Full access allows operations on this Mac, including outside a
  selected project, and can be remembered when you explicitly choose it.
- **Screen control:** Codex additionally needs the signed Computer Use helper
  from Codex Desktop and its macOS permissions; that helper is not redistributed.
  Claude uses PM's own screen tools and requires Screen Recording and
  Accessibility permission for Proto-Mind. Both require explicit Mac access in
  the conversation. API/local routes do not inherit those screen tools.
- **Claude:** uses the unmodified Claude Code sign-in and the account's available
  models and usage limits. PM supports one Claude login; multiple ChatGPT
  accounts remain independent. See [Claude setup](https://github.com/iskillcapped-gif/proto-mind/blob/v0.91.6-beta/CLAUDE_CONNECTION.md).
- **Connected tools:** add your own MCP connections in Settings → Connections.
  Enabled services can perform actions on your behalf in authorized tasks.
- **Saved attachments:** Library → Images / Files keeps copies of sent pictures,
  PDFs and project text files until you delete them. Picture previews support
  zooming. These copies are outside the private-backup scope.
- **Personal memory.** In Settings → Memory, choose ChatGPT archive to index an
  extracted export locally. Importing an archive does not enable recall. Review the
  notes and the chats allowed to use them. Shared identity is optional. The index
  sits outside PM chat encryption and private backups.
  [Privacy and removal](https://github.com/iskillcapped-gif/proto-mind/blob/v0.91.6-beta/LOCAL_DATA.md#chatgpt-archive-and-shared-identity-on-macos)
- **Desktop character.** Choose Duck under Settings → Appearance. Right-click
  Duck or the cube and choose **Duck antics** to try 15 gestures or change
  the holiday hat. **Let Duck roam** keeps the cube in place. Scrolling
  wakes her after idle sleep.
  Click Duck or choose Wake to end a manual nap. You can return
  to the cube from the character’s menu. [Duck guide](https://github.com/iskillcapped-gif/proto-mind/blob/v0.91.6-beta/native/DUCK.md)
- **Media Studio.** Choose **Studio** in either side window. The six workspaces
  cover talking avatars, video, music, voiceovers, sound effects and local editing.
  **+ → Media Studio** in a chat is a shortcut to the same tab. Generating
  new clips or sound uses the connected service and can cost money. Supported API
  chats can take images and use web tools when enabled. [Setup and limits](https://github.com/iskillcapped-gif/proto-mind/blob/v0.91.6-beta/native/MEDIA_STUDIO.md)
- **iPad and iPhone preview.** PM Remote 0.3.5 is a separate Xcode project.
  It requires private Tailscale pairing. Authorize Duck and shared chats separately.
  This DMG contains only the desktop app. A paired device can use messenger
  actions if the shared home chat already has full access and PM controls enabled.
  See [PM Remote setup](https://github.com/iskillcapped-gif/proto-mind/blob/v0.91.6-beta/ios/README.md).
- **GitHub:** connect your own account in Settings → Connections. GitHub CLI
  (`gh`) is currently a separate prerequisite; follow the connection screen.
- **Local models:** install and run Ollama separately, then select it in
  Settings → Models. Cloud processing permission is not needed for Ollama.

## Your data and updates

The portable app keeps its profile in
`~/Library/Application Support/ProtoMind/`:

- `native/`: dialog history, preferences, project memory, private Codex profile;
- `core/`: cognitive memory and core-owned logs/exports.

The application bundle contains code and runtimes, never the maker's dialogs,
memory, login or API key. Replacing the app in Applications leaves your profile
in place. Choose **Proto-Mind → Check for Updates…** for a manual check.
From 0.77.1, the portable app checks the public GitHub release list on launch
and every six hours while running, reusing a recent check across restarts.
Turn this off in **Settings → Advanced**. The sidebar **Update** button opens
the release details when a newer Mac DMG is available. Download it, finish
running tasks, quit PM and replace the copy in Applications. An older release
needs one manual installation to gain this feature.

**Update** shows the version and the next
action. With the sidebar closed, look in the chat toolbar. If PM detects a new
copy at its running location, it offers **Restart**. Finish active tasks, calls,
dictation and recordings first. PM never replaces the application automatically.

Use Settings → Data and backups to create a private backup before an update.
Recovery currently requires the same profile paths; automatic migration to a
different macOS user or Mac is not implemented. These backups exclude service
credentials, provider history, the attachment library, source attachments and files in your working
projects. Deleting the app alone does not delete your profile.

In **0.83.0**, use **Settings → Data and backups** to check storage, remove a
local login, erase selected categories or reset the local profile. Review the
affected chats before applying. Type **RESET** only when you are ready to
remove the profile's chats, memory, local logins and PM keys. Keep important
exports outside the app's data directory. Deleting the history key also
prevents opening older protected backups that require it.

History encryption is optional and uses a key in the original Mac's Keychain.
It covers conversation objects, drafts and local history snapshots. Exports
are readable files. Project files, memory, service logs, previously created
backups and other profile data have separate protection. Enabling encryption
does not retroactively protect older copies.

**Guest window** starts a temporary PM profile under your current macOS user.
Quit the guest to remove its local data. Files you save elsewhere, project edits
and provider activity stay. In browser and messenger tabs, use **Downloads**
to follow transfers and add a saved file to the chat draft you select.

The development edition **Proto-Mind Native.app** uses its existing, separate
`ProtoMindNative` profile and repository-owned core memory. This beta does not
silently import or modify that profile. An explicit migration can be prepared
later if you want to move from the development edition.
