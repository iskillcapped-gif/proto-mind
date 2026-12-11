# Proto-Mind for macOS — beta

Requires an **Apple Silicon Mac (M1 or newer), macOS 14 or newer**. Intel Macs
are not supported by this package. The main workflow is available in English and Russian. Choose a language in
the welcome screen or Settings → Appearance; the interface updates immediately.
Technical core reports may still contain Russian.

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

## Browser material and results

Open a page in a panel, optionally select a passage, then choose **Use in a task**.
Review the captured text and destination, add it to a draft and send. The source
link and bounded text snapshot are saved in the message. Forms, images and
embedded frames are excluded; no page is continuously shared. The same explicit
workflow is available by voice. A completed response can be opened beside chat.

The DMG includes `DemoProject`, a fictional brief and a walkthrough. It contains
no account, API key or pre-generated answer.

## Optional features

- **Voice:** Menu → Settings → Voice. Connect your own OpenAI API key; API
  usage is billed separately from ChatGPT. macOS asks for microphone permission
  when voice is first enabled. Opening setup does not activate the microphone.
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
  accounts remain independent. See [Claude setup](https://github.com/iskillcapped-gif/proto-mind/blob/v0.76.0-beta/CLAUDE_CONNECTION.md).
- **Connected tools:** add your own MCP connections in Settings → Connections.
  Enabled services can perform actions on your behalf in authorized tasks.
- **Saved attachments:** Library → Images / Files keeps copies of sent pictures,
  PDFs and project text files until you delete them. Picture previews support
  zooming. These copies are outside the private-backup scope.
- **iPhone preview:** the optional PM Remote connection starts off. PM Remote 0.2.0 supports replies to active questions in shared chats. The separate
  iOS project needs Xcode installation and private Tailscale pairing; no iPhone
  app is included in this DMG or published on the App Store. Physical-phone
  verification is still pending. See [PM Remote setup](https://github.com/iskillcapped-gif/proto-mind/blob/v0.76.0-beta/ios/README.md).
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
in place. Choose **Proto-Mind → Check for Updates…** to see the latest published
release. When a newer version is available, download the DMG, finish running
tasks and quit Proto-Mind before replacing it in Applications.

Use Settings → Data and backups to create a private backup before an update.
Recovery currently requires the same profile paths; automatic migration to a
different macOS user or Mac is not implemented. These backups exclude service
credentials, provider history, the attachment library, source attachments and files in your working
projects. Deleting the app alone does not delete your profile.

The development edition **Proto-Mind Native.app** uses its existing, separate
`ProtoMindNative` profile and repository-owned core memory. This beta does not
silently import or modify that profile. An explicit migration can be prepared
later if you want to move from the development edition.
