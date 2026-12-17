# Show Me

[Руководство на русском](SHOW_ME_RU.md)

Use the video button on the floating cube or **+ → Show Me** in the composer. The source chat determines the project and the Codex account. Use Show Me for screen capture, direct HTTPS media links, a selected interval or a repair in a separate checkout.

## Video in a regular chat (0.84.0)

Drop one or more videos on a main or side chat, or use **+ → Videos…**.
Click a thumbnail to play it. The speaker on the card changes what you send.
Volume and mute inside the player affect only the preview. Remove a clip with
**×**. The numbered cards show the order used in the answer.

- Choose up to six local files, 2 GB each and two hours combined. Keep the
  originals for playback. PM stores local references and file hashes in chat
  history, and checks the files again before playback and before sending.
- Pick Codex with image input. For sound the model must also accept audio.
  Ask one question or leave the text empty to get a timestamped overview.
  Dragging a file into the composer does not send it.
- PM prepares groups of up to three minutes and shows the request count.
  A request can carry up to 48 timestamped frames across its clips and the
  selected audio. Each group uses model quota. A quick event may fall between
  frames. For close inspection choose a short interval in Show Me.
- The final response combines earlier observations and the last group.
  Only that final step can use the tools enabled for this chat. Stop cancels
  the remaining work. It cannot reclaim quota already used. PM does not
  automatically retry an interrupted selection.

**Example.** “Compare videos 1 and 2. At what time does the button disappear
in each? Quote any spoken error message and flag parts you can't confirm.”

## Try the example

[Watch the 43-second demo](https://virencore.com/#show-me) or paste the
[sample MP4 link](https://virencore.com/assets/show-me/seat-picker.mp4) into
Show Me. Select **0.8–7.2 seconds**, leave audio on if supported and choose
**Analyze clip**. No project or Mac tools are needed. A compatible Codex
account is required and sending the request counts toward its limits.

> What went wrong? Give the timestamp and expected total in two short sentences.

Check the result against the recording. Near 3.3 seconds one click changes
the seat count from 1 to 3. At $24 per seat, the expected total is $48.
Model responses and timestamps may vary. The edited demo uses a sample
checkout, synthetic voices and a real Codex answer. It previews the repair
option without starting a repair.

## Show a problem

1. Select a display and start recording on macOS 15 or later. The Mac may ask for Screen Recording permission. The recording includes the cursor, clicks and other visible windows on that display. Check for private information first. The microphone is optional. Computer audio stays off.
2. Reproduce the problem, then press Stop. Alternatively, open a local file or load a direct HTTPS media link.
3. Review the clip, adjust the start and end times and choose whether to include its sound. A file can be up to 2 GB. Select up to three minutes per request. Use a short interval for fast interactions.
4. Choose **Analyze clip** or **Fix in a copy**. Describe the desired outcome and check the displayed account, model and destination before sending.

**Analyze clip** works without a project and does not grant Mac tools to the turn. For example, ask for a transcript with timestamps, a bug report with steps to reproduce, or a list of decisions from a recorded conversation. It can use the current Codex chat or create a separate chat if needed. An ordinary unsent draft stays in place.

**Fix in a copy** requires a Git project, a commit to start from, cloud consent and explicit Full Mac access for the task. Start from the repository root. The task opens in a separate chat and checkout at the last commit. By default local edits stay in the original folder. **Choose local edits** lets you inspect and include selected, saved source files or deletions on top of that commit. Nothing is selected initially. Untracked documents, ignored files, hidden folders, binary files and some other formats are excluded from the list. Review it before including files. The list covers up to 256 eligible UTF-8 files of up to 1 MiB each and 16 MiB total. Both Git indexes remain unchanged. The patch shows only the changes on top of your selection. If you edit a selected file again, PM requires manual review.

A checkout separates the files but does **not** confine a process with Full Mac access. Use this mode only with a trusted project. Stop interrupts work without rolling it back.

> Try it with Proto-Mind's own source. Record a panel losing its position. Ask the model to reproduce the movement, fix the underlying layout, add a regression test, and build the test app inside the checkout. Keep the installed app and personal profile untouched. Specify which interaction you want to see again.

## Review what happened

When enabled, **test recording** allows the repair turn to record one window of a test build whose executable is inside the checkout. The second video is silent and capped at 30 seconds. A response, a saved turn, a passing command and a successful visual reproduction are separate outcomes. The comparison only displays a replay that actually finished recording and matches its saved digest. Some fixes cannot be replayed automatically.

Read the response, inspect the commands and compare the recordings. Expand **Review changes** to read the patch before choosing **Apply** and confirming. Application rechecks the checkout, patch and destination. Changed source files, a new base commit or an unsupported patch require manual review. The built-in path handles ordinary text changes up to 120 paths and a 512 KiB patch. It leaves the Git index and commit history alone. Build and test the resulting project before installing or publishing it.

Previous repair reviews are available from Show Me. Removing a comparison removes its local media and review record. The source file, chat and Git checkout remain available separately.

## Media, privacy and availability

- Start with a QuickTime-compatible MOV, MP4, M4A, MP3 or WAV. Codec support depends on the Mac. If native import fails for WebM, MKV, Ogg, Opus or AVI, an existing Homebrew FFmpeg can convert the private copy locally. A page URL is different from a direct media URL. Public YouTube, Vimeo and SoundCloud page imports also require a separately installed `yt-dlp` in a supported Homebrew location. Some links may be unavailable or restricted. Use material you have permission to process.
- Loading a link contacts the media host. PM does not borrow cookies from your browser. No model request is required to open or trim a clip.
- Sending uses a compatible Codex model on your account. Model availability and limits vary. Video needs image input, and sound needs audio input. You can mute a video before sending. The application checks the live catalog and does not silently switch to a paid API.
- PM sends up to 48 sampled frames with timestamps and optional mono audio from the selection, along with the normal request context. In repair mode Codex can request up to 36 extra frames within that interval. Rapid events between samples can be missed. The importer does not forward the original file or URL. Full Mac access separately permits tools to read local files.
- Clips are copied into the local profile for preview. A saved repair review keeps the **full imported file** locally, even if you send a shorter segment. The temporary transport packet is removed after the turn. PM’s private backups omit these recordings, comparisons and transport packets. Your saved conversation can still contain descriptions of the media. Treat the local profile, worktrees, conversation text and provider session data as private.
