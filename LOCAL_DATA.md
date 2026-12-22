# Downloads and local data in Proto-Mind

On Mac, open **Settings → Data and backups**. On Windows, open
**Settings → Privacy → Data center**. The space estimate covers local PM
stores. Its categories vary by platform. macOS manages WebKit's storage
separately, so the Mac total excludes website storage.

## ChatGPT archive and shared identity on macOS

In **Settings → Memory → ChatGPT archive**, select the extracted export
directory. PM builds a local search index and keeps a separate set of
notes you choose to use. Review each note and its source. The importer
filters likely credentials, but you should still check the text yourself.

- Importing is local and does not authorize a model to see your notes.
  Enable recall for the chats and connections you trust. Preview what a
  question would bring up before sending it. A shared default can apply
  to new personal chats as well. You can exclude individual chats.
- **Shared identity** lets you set the assistant’s name, how it addresses
  you and its conversational style. If you enable handoff, recent conversation
  context can follow a change of model in an eligible chat.
- An authorized provider can receive selected notes, preferences or context
  with a request. Search results and the full archive are not automatically
  included. Turning access off affects future requests. Previously sent
  messages, provider records and replies may still contain these details.
- PM stores the index, access settings and notes in a separate per-profile
  folder under `ProtoMindPersonalMemory`. PM does not encrypt this index.
  It is outside chat history protection and PM private backups. Protect the
  Mac account and the original export. Guest windows have no archive access.
- Use the archive controls to disconnect access or remove the local index
  and its notes. Removing the index leaves the original export in place.
  Keep that export if you might want to index it again.

## Interface color

Your choice under **Settings → Appearance** stays on this device, separate
from conversations and project memory. **Reset** restores the original color.
Guest mode on Mac keeps the change only for that session.

## Automations and external agents

Schedules, their local run history and IMAP app passwords have a separate
encrypted store on this device. Mac uses AES-GCM with a dedicated Keychain key.
Windows uses per-user DPAPI. Deleting a schedule removes its stored mail
credential. Files created by a report and results you sent to chats remain
where you put them. A cloud model can receive selected source data and a short
prior result. Conversation exports contain the conversation itself, including
anything you chose to share there.

The home chat is a conversation. With controls enabled its chosen model can
request other chat results and reports. Use **…** in its header to review
control. External agents use separate local programs. Removing a connection
from PM does not sign you out of those programs or erase their files.
[Workflow and access guide](AUTOMATIONS.md)

## Screen sharing in GPT Live 1.2

Choosing a source starts a local preview. Pressing **Share** sends video
from that window, display or selected region to OpenAI during a paid call.
PM captures microphone audio separately and leaves system audio out of the stream.
Muting the microphone leaves the video on. Folding a confirmed share into
the cube leaves it on too. Press the orange square to stop capture.

PM does not automatically write a recording to disk or attach images to a chat.
Earlier frames may remain in the call context and reach the command model
shortly after capture stops. Work requests can include a description of what
was visible. Those requests and replies follow the destination chat's rules.
Read the [screen sharing guide](native/LIVE_SCREEN.md) before sharing confidential content.

## Video in a message

A video card refers to the original file on your computer. Chat history can
include its local path and a checksum. Keep the file in place if you want to
play it again. Removing a card leaves the original file intact.

When you send a message, a compatible Codex model receives sampled frames
with timestamps and the audio you enabled for each video. Check the speaker
on the card before sending. Muting the preview player changes only playback.
A long recording can use several requests. The composer shows the count.
[See how video attachments work](native/SHOW_ME.md).

## Receive a file and prepare a draft

1. Start a download in a browser, Telegram Web or WhatsApp Web tab. When the
   site offers PM a download, choose a new filename in the save dialog.
2. Open **Downloads** in the toolbar to check progress, cancel the transfer or
   show the completed file in Finder or Explorer. Only supported file types
   offer direct opening. Check the source before opening unfamiliar files.
3. Choose the receiving chat. Use the paperclip to add a supported document
   or image, paste a short text into the draft, or review a recording in
   **Show Me**. The selected model and file limits still apply. Send only
   after review. For a large text or an Office file, save it in the project.
4. **Clear list** keeps completed files and active transfers. PM keeps up to
   100 recent entries with local filenames, dates, sizes and status. The list
   omits source URLs. Private Windows tabs keep their list in memory only.

## Studio data and Mac backups

The Mac private backup includes the history protection marker. Restoring
protected history still requires the corresponding Keychain key. Keep a
separate export of any work you need outside PM.

Studio jobs, local media, results and settings stay on this device. Mac
private backups also exclude schedules and their credentials. Restoring a
private backup leaves these stores in place. Before a full reset on either
desktop, check the Studio size in the confirmation window and export any
results you need. The reset removes the Studio stores inside PM. Original
files and exports saved outside PM remain where you put them.

## Choose how much to remove

| Action | Effect |
| --- | --- |
| Hide | Removes the extra profile from the picker. You can show it again. The local sign-in and chats stay. |
| Sign out | Ends the local CLI sign-in. Chats, profile settings and old provider files can remain. |
| Remove local profile | Removes the selected ChatGPT or Claude login, its local CLI data, session records and automatic CLI backups. The main slots remain available for a new login. Other profiles stay. |
| Remove associated chats | Optional during removal. Deletes entire conversations currently assigned to this profile, including messages from other models. A chat switched to a different profile stays. |
| Clean a category | Check the preview before applying. Browser cleanup signs out of sites in PM. Clearing saved attachment copies leaves the original files. Completed task logs can be removed separately. |
| Reset Proto-Mind | Review the impact, type **RESET**, then confirm. Removes this local PM profile's sign-ins, settings, keys, memory, chats, internal copies, browser data and device pairings. PM restarts at onboarding. |

By default, conversations assigned to a removed login stay offline with their
drafts. Their full-access grants, remote sharing and queued work are cleared.
Choose a model to continue. Shared memory, saved copies, exports, separate
backups and provider records may still contain data from earlier sessions.

Finish tasks, transfers, voice calls and sign-in before maintenance. An action
that requires a restart closes the current profile. Save open forms and work
in terminals first. Before resetting, move important exports to a location
outside PM storage. Project folders and downloaded files outside PM stay.
Cloud accounts, other devices, OS backups and external services are separate.
These controls perform ordinary file removal. They cannot guarantee forensic
erasure.

## Temporary sessions

Use **Guest window** on Mac or **Settings → Privacy → Open a guest window** on
Windows. The guest starts with a separate temporary profile. End the guest
session normally to clear it. A crash or forced shutdown can leave temporary
files. The window uses your current operating system permissions. Project
edits, downloads and activity with external providers remain. Use a separate
OS user for an untrusted person.

## Optional history encryption

Protection starts off. Make a recovery plan before enabling it. During a
conversion, leave enough free space and let the app finish.

| Platform | Protected locally | Key and recovery |
| --- | --- | --- |
| macOS | Conversation bodies, drafts and automatic history snapshots use [AES-GCM](https://developer.apple.com/documentation/cryptokit/aes/gcm). The index still contains IDs, sizes and hashes. | A per-profile key lives in the original Mac's Keychain. Turning protection off retains the key for earlier protected backups. Reset removes it. |
| Windows | [SQLCipher](https://www.zetetic.net/sqlcipher/sqlcipher-api/) encrypts the workspace database including chats, drafts, preferences and retained attachment copies. | [Windows DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) protects the key for this user. Keep the original profile and key files together. |

A lost key can make protected data unreadable. Protect readable chat exports
separately. On Mac, restoring a private archive requires matching history
protection and its original key for protected archives. Existing backups
retain their original format. Memory, CLI logs, provider sessions, separate
attachment libraries, project files and website stores have their own
storage. Anyone able to use your unlocked PM session may still read the
conversation. Sending a request shares the selected context with its provider.
