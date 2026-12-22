# Proto-Mind for Windows

**0.91.6 · Windows x64 preview** · [Первый запуск на русском](START_RU.md)

The Windows desktop runs locally on the PC. It shares the Python engine and
provider protocols with macOS. The Qt interface, floating cube, audio devices,
terminal and window controls run on Windows. No Mac or remote desktop is required.

## Changes in 0.91.6

When PM needs a detail, pick an answer in the chat or type your own. If a
clarification leads to a [WhatsApp or Telegram message](../AUTOMATIONS.md#whatsapp-and-telegram-in-the-home-chat),
check the recipient and exact text in a separate preview before sending.

Stop can cancel a request during preparation. Queued work waits for an
outstanding correction receipt. Attaching a long file keeps images that
arrived while you were reviewing the excerpt. PM Remote 0.3.5 shows project
access and reports stopped or unconfirmed tasks.

Before a full reset, check the size of your Studio library and export the
results you want to keep. The reset removes local Studio media and settings.

## Duck on the desktop

Choose **Settings → Appearance → Desktop character → Duck** and **Show Duck on desktop**.
You can also right-click the floating cube and choose **Use Duck**. Existing drag,
preview, task badges and voice controls keep working. Click the microphone for the
normal voice experience. Short reactions are silent until you choose Chirps or Voice.

In **0.90.5** right-click the cube and choose **Let Duck roam**, or press the
bird button in a voice call. A separate Duck approaches actions in an approved
window or a visible PM browser tab. She lets clicks through and the cube stays
put. Turn off **Idle strolls** for task-only motion. **Call Duck to cube**
interrupts a stroll. **End Duck’s walk** restores your previous desktop
character. These switches also appear in **Settings → Appearance**. Walking
pauses during a visit to a paired tablet.

Right-click Duck or the cube and choose **Duck antics**.
Try all 15 gestures, including the side view, tail wiggle, dance and skateboard.
**Holiday hat** switches the hat on or off. Before a manual choice, Duck wears
it from December 15 to January 7. An active task takes precedence over a performance.
After two idle minutes Duck looks around, adjusts her glasses, stretches or
catches a shrimp. At five minutes she yawns and nods off. After ten minutes
she sleeps. From midnight to 5 AM local time, those waits are halved.
Scrolling also counts, even if the pointer stays still. Choose **Sleep**
to keep her asleep while you read, or **Wake** to bring her back.

On iPad or iPhone, open [PM Remote 0.3.5](../ios/README.md). Approve pairing over your
private Tailscale Serve connection and enable Duck next to the device on the PC.
The pose-only stream shares gaze, voice level and aggregate activity, including
tasks in chats without transcript access. Close the tablet view to bring Duck back.
Share the home chat separately to use its model and existing memory for reviewed
voice messages. No new model account or subscription is required for the animation.

## Appearance

Open **Settings → Appearance → Interface color**. Pick a swatch or drag the
spectrum to recolor your windows, floating cube and Pulse avatar. **Reset**
restores the original look. The color belongs to this local profile.

A direct PM Remote message to the shared home chat can use the PM messenger
tabs when that chat already has full desktop access and PM controls enabled.
Turning off sharing or disconnecting the device revokes further messenger actions.
A Codex wait appears in the activity log and can be interrupted.

The desktop app includes [Media Studio](../native/MEDIA_STUDIO.md#english-quick-start).
Open a side window and choose **Studio**. If a tab is already open, use **Tabs and tools → Studio**.
The **+ → Media Studio** chat shortcut uses the same tab. Pick a talking avatar, video, song,
voiceover, sound effects or the local editor. Each side window keeps separate session drafts.
Files belong to the originating chat. Open **Services** to connect generators. Talking avatars
use Runway API credits. A local mix can be exported offline.
API chats support a web toggle and image attachments on compatible models.

[GPT Live 1.2 screen sharing](../native/LIVE_SCREEN.md) uses a separately billed OpenAI API key.
With **Audio only** off, click the eye during a call. Choose a window or screen,
drag in the local preview to limit the area if needed, then press **Share**.
Use the orange square on the cube to stop sharing without hanging up.

In **Settings → Voice → GPT Live → Command model**, choose GPT-6.2 Sol,
GPT-6.3 Astra, GPT-6 Luna or GPT-5.6 Luna.
The selection is stored in the local profile for the next call. Profiles
without a saved choice keep GPT-5.6 Luna. The command model uses the API. The chat
keeps its own provider and permissions.

The chat shows the active operation and keeps
[corrections](../native/TASKS.md) between the relevant public work updates.

Open **+ → Interactive demo** in any chat window.
To make your own, ask for an interactive chart in chat and click **Run** on the
answer. [Interactive answers](../README.md#interactive-answers)
run in a disposable offline preview. Closing it discards the live controls and keeps the source.

Open **Settings → Models**, choose an additional ChatGPT
profile and select **Remove from list**. This keeps the sign-in and existing
chats intact. **Restore profile** shows it again. Older duplicate names are
numbered in creation order. If this is the default account, set a different
one for new chats first.

To remove a local sign-in and its files, open **Settings → Privacy → Data center**.
[Review what happens to saved chats, keys and backups](../LOCAL_DATA.md).

Use [project learning](../native/LEARNING.md).
In Settings → Memory, choose Review first or Automatic. Use the profile switches
for capture, recall and skill matching. Search and rate entries in the current
project. The local vector table and its license travel with the Windows engine.

Open [Tasks and context](../native/TASKS.md).
Queue text in a running chat, branch from a Codex answer, change the model
for subsequent steps, check context or ask a separate question. With Codex
and a project selected, the access menu includes project edits. This mode
and Git review require the Windows sandbox to report ready. See the remaining
[device checks](TESTING.md), including physical audio.

The in-chat preview introduced in 0.79.2 shows the latest authorized screen or Chromium
observation in its originating chat. Click the image to enlarge, use the chevron
to collapse, or open the observed tab. A target ring appears when coordinates are
available. The preview does not grant screen access or save images in chat history.

[Send private feedback](https://virencore.com/feedback/). Please leave out personal information, credentials and chat transcripts.

## Install the preview

Download the [Windows x64 installer](https://github.com/iskillcapped-gif/proto-mind/releases/download/v0.91.6-beta/Proto-Mind-0.91.6-Windows-x64-Setup.exe)
and [SHA256SUMS](https://github.com/iskillcapped-gif/proto-mind/releases/download/v0.91.6-beta/SHA256SUMS).
This preview has no publisher signature. It has been tested on
a hosted Windows Server x64 desktop. A Windows 11 PC with real audio devices
is the recommended next testing environment. No ARM64 build has been tested.

1. From the folder containing both files, verify the installer in PowerShell.
   Compare against a checksum obtained through a trusted channel before running.

   ```powershell
   $setup = 'Proto-Mind-0.91.6-Windows-x64-Setup.exe'
   $rows = @(Get-Content -LiteralPath .\SHA256SUMS | Where-Object {
       $_ -match ('^[0-9a-f]{64}\s+\*?' + [regex]::Escape($setup) + '$')
   })
   if ($rows.Count -ne 1 -or (Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash -ne $rows[0].Substring(0, 64)) {
       throw 'The installer checksum did not match.'
   }
   ```

2. Run the installer as your normal Windows user. Allow about 2 GiB for the
   application in addition to the installer, profile, optional recognition
   packs and your projects. Start **Proto-Mind** from the Start menu.
   The included Python, Qt, WebEngine, Codex and Claude runtimes are private
   to this installation. Optional services such as Ollama, Git for Windows,
   GitHub CLI and Tailscale are installed separately.
3. For a first run without an account, choose **Connect AI → Account or source
   → Offline demo → Choose model for this chat → Select**. Send a sentence.
   Demo replies are generated locally from a fixture. Use **Use for new chats**
   in the picker only if you want a persistent default.
4. For real work, open **Settings → Models**. Pick a ChatGPT account, Claude
   subscription, an API connection or a locally running Ollama model. Enable
   cloud processing before signing into a cloud provider. Use the provider's
   sign-in window. The chat model selector controls the model and effort for
   each conversation. Your provider's plan, limits and charges apply.
5. Start with a small test folder. **Chat only** is the default. The shield
   enables full access for one chat after confirmation. It grants command,
   network and file access with the Windows user's rights. The choice
   persists for that chat until revoked or the model changes. Desktop control
   has separate grants. Test only with a disposable window.

## Project memory and sources

Use **Settings → Memory** to search decision history or review a suggested
replacement. **Why did PM suggest this?** below a reply opens its sources.
Choose **Open message** to return to the relevant turn. See the
[project memory guide](../native/LEARNING.md#project-memory-and-experience)
for account boundaries and examples.

## Pulse, automations and external agents

Open **Pulse** in the sidebar to name your home chat. Ask it to distribute
work, or use the buttons to create a thread and check on existing tasks.
Choose **Automations** to schedule a check. When available, **Keep PM in the
system tray** leaves PM running on window close while schedules are active.
Use **Ctrl+Q** to quit. Scheduled checks can catch up once on restart.

The model settings also offer **External agent · ACP**. Use an installed
native Windows executable with its own login. A .cmd launcher or a program
inside WSL cannot be selected directly.

[Full guide](../AUTOMATIONS.md) · [На русском](../AUTOMATIONS_RU.md)

## Work in parallel

- **Ctrl+N** opens a new chat. **Ctrl+O** chooses a folder. Empty chats
  appear in history only after a message. **Ctrl+K** searches conversations,
  **Ctrl+F** searches inside a chat and **Ctrl+J** shows tasks and replies.
- **Ctrl+2** and **Ctrl+3** toggle the two side windows. Each can hold a
  chat, project files, a browser, a PowerShell terminal or web messengers.
  Select a pane first, then choose a conversation. Detach, enlarge or restore
  panes with the header controls. Save a layout from the project context menu.
- Click the mint cube in the main chat header or press **Ctrl+Shift+Space**.
  The system tray menu also has **Switch cube mode**. Hover for a preview, click to
  keep the workspace open. Background tasks continue when the workspace is
  hidden. Closing the app is different. Check open tasks before quitting.
  Hover over the floating buttons to see what each click will do.
  When a conversation is folded, the microphone hint follows the mute state.
- **Ctrl+Shift+V** starts a conversation. The microphone in a composer does
  dictation. In **Settings → Voice** select a local voice or GPT Live.
  Local dictation uses a separately downloaded Vosk language pack, available
  for English, Russian and Ukrainian. Spoken answers require a compatible
  installed Windows voice. You can interrupt a local reply, say “stop” to end
  playback or turn interruption off. Dictation and local playback do not
  require a voice API key. The selected chat still processes the text.
  GPT Live uses a separate OpenAI API key and can incur charges.
- The play button in **Settings → Voice** previews an installed Windows voice
  or an available OpenAI recording. Other GPT Live voices show **API** and
  require confirmation before a paid sample is requested. The preview uses
  a fixed greeting, without microphone input or chat context.
- Collapse the call to replace the cube with a live orb. Restore, mute or
  hang up from the orb. Hanging up leaves accepted tasks running.
  Say “Task status” or “Stop the task” in local voice, or give a correction
  to a running Codex or Claude task that accepts steering. The active chat’s
  access and voice send policy apply. With GPT Live, ask for the task in
  your own words. Check the chat for the result.
- Drop videos on a chat or use **+ → Videos…**.
  Preview the clips, mute individual tracks and ask one question. Choose a
  Codex model with image input and, for unmuted clips, audio input. Up to six
  videos can total two hours, with a 2 GB limit per file. Check the model
  request count before sending. Each group uses quota. Only sampled frames
  and selected audio are sent as media. Keep originals to play them later.
- Use **+ → Show Me · record or trim…** with Codex to review a recording or direct HTTPS
  media file. Select a segment, inspect the preview and decide whether to
  include sound. Repair mode needs a Git repository and a separate checkout.
  Review the changes and verification results before applying them.
- Open **+ → Task history** to inspect outcomes and recorded changes.
  A completed answer by itself cannot verify that a file was written. If a
  provider connection ends unexpectedly, check its receipt before resending.

## Profile, updates and privacy

The normal profile is `%LOCALAPPDATA%\VIRENCORE\Proto-Mind`. The program files
live under `%LOCALAPPDATA%\Programs\VIRENCORE\Proto-Mind`. Reopening the same
profile activates the existing window. Keep profiles on a local user drive.

- Chat transcripts, drafts, project paths and browser data are personal files.
  PM stores the chat database in plain SQLite by default. API keys saved through the Windows
  credentials adapter use user-scoped DPAPI. Subscription CLIs manage their
  own sign-in state. Keep all profile folders out of support reports.
- Starting with **0.83.0**, open **Settings → Privacy → Data center** to review
  local storage and remove a main, extra or hidden ChatGPT profile or the local
  Claude profile. Check the chat count before confirming. Kept chats go offline
  until you select a model. Deleting chats removes their full transcripts.
  Separate memory records, private backups and exports may contain earlier data.
  For a fresh start, review the reset screen and type **RESET**.
  Save important work outside PM before resetting.
- **Encrypt chat history** uses SQLCipher for the workspace database and
  protects its key with this Windows user's DPAPI. Leave the key files in
  place. Exports, project files, memory and CLI logs have separate storage.
  PM checks the migrated database before replacing the original.
  **Open a guest window** starts a separate temporary profile with your
  Windows permissions. Downloads, file edits and provider activity survive exit.
- Open **Downloads** in a browser or messenger tab. Choose a new filename,
  then open or reveal the file, or choose the draft to receive it. Check
  the draft before sending. Clearing this list leaves the saved files in place.
- **Settings → Privacy** exports a conversation archive and imports selected
  chats from a compatible Mac or Windows export. Imported conversations get
  new IDs. Review text and drafts before moving them. Files, memory databases,
  sign-ins, full-access grants and provider session IDs are not carried over.
  This is a text transfer, not automatic sync. Project folders must be selected
  on the new computer. Retaining copies of sent attachments is opt-in.
- **Settings → Connections** contains optional GitHub, MCP, PM Remote and
  Telegram integrations. Remote control is initially off. PM Remote listens
  on loopback when enabled and requires a separately configured private HTTPS
  route and pairing. Never publish the phone endpoint or the pairing code.
  Only share specific chats. Sharing a full-access chat can authorize changes
  on the computer. The control strip stops screen access. The emergency
  shortcut **Ctrl+Alt+F10** is displayed when Windows registered it.
- The app can check GitHub at startup and every six hours. Disable this in
  **Settings → General** to use manual checks only. A newer published Windows
  x64 asset must have a recognized tag, file name and SHA-256 digest. The
  Update button downloads and checks the file. Finish work, exit PM and run
  the verified installer yourself. A digest checks file integrity. It does
  not establish publisher identity. Removing the program keeps the profile.

## Development

[Build and test](TESTING.md) gives exact commands, boundaries of the automated
tests and a hardware checklist. Entry points are [the launcher](__main__.py),
[desktop](shell.py), [task ownership](tasks.py), [private bridge processes](bridge.py),
[history](storage.py), [voice](voice.py) and [Windows packaging](packaging/assemble.py).
The macOS and PM Remote targets stay in their own directories.
