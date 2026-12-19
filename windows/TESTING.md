# Windows build and acceptance checks

Build on x64 Windows from a source checkout. The desktop expects the shared
Python modules, the starter skill and persona files, the app icon and the
repository license. Personal profiles, exported chats and the macOS app bundle
are not build inputs.

## GPT Live 1.2 device checks for 0.87.0

1. Install the candidate on Windows x64. Confirm the installer probe loads
   the helper's H.264 and Opus codecs. Start in a disposable profile.
2. For a user-approved paid call use a synthetic local document and microphone.
   In the eye menu try a single window, region and second display. Cancel the
   preview. No sharing indicator should appear before pressing Share.
3. Change a large number in the document. Ask about it. Mute, minimize, then
   stop video from the cube. Repeat with a different window in the same call.
   Close that window, disconnect the shared display, lock or suspend the PC
   in separate trials. A fresh selection is required after each interruption.
4. Test the next call with Audio only enabled. Verify no capture control.
   Confirm a failed WebRTC request never triggers a paid retry or fallback.

The offscreen suite uses synthetic frames and the local WebRTC responder.
It cannot verify the Windows capture drivers, permission prompts or the paid service.

## Quick development checks

Use a recent x64 CPython 3.13 with pip, PowerShell and Git for Windows. Run
these commands from the repository root. All local test profiles are disposable.

```powershell
py -3.13 -m venv dist\venv-win
$py = (Resolve-Path .\dist\venv-win\Scripts\python.exe).Path
& $py -m pip install --only-binary=:all: --require-hashes -r windows\packaging\ui.txt
$env:PYTHONUTF8 = "1"
$env:QT_QPA_PLATFORM = "offscreen"
& $py -X faulthandler -B -m unittest discover -v -s windows\tests
$env:QT_QPA_PLATFORM = "windows"
$work = Join-Path $env:TEMP ("pm-build-" + [guid]::NewGuid())
& $py -X faulthandler -B -m windows --self-test "$work\screens"
Get-Content "$work\screens\check.json"
```

To explore the development UI in a new local profile use
`& $py -B -m windows --profile "$work\profile"`. The UI dependencies alone do
not supply the external provider, PDF, Office or speech runtimes. The packaged
build installs those components.

## Tasks and context on Windows

Run the Qt checks above. The optional provider loopback exercises both desktop interfaces
on the Mac development host with the installed CLI and synthetic responses. On Windows,
`packaging/verify_runtime.py` checks signed-out thread creation for chat, project,
review and full access. Check the following on an actual PC before shipping.

1. Select a disposable Git project. In project mode verify a write inside, a blocked write
   outside, a declined expansion, a single approved operation and Stop during approval.
   A missing sandbox must block project edits and review. Confirm desktop tools stay off.
2. Queue two messages, edit their order and type an unsent draft. Verify the head runs
   once after success. Restart, change account and revoke access in separate runs.
   Waiting text must stay available without silently continuing.
3. Try a separate question and a temporary model change on a multistep turn.
   Check the next turn restores the saved model. Compare a branch against its parent,
   check an interrupted turn with no retry, and confirm a manual review leaves files alone.
4. Replace a nested text file atomically with an editor and compare against a panel draft.
   Check process statistics use only the relevant Codex subtree.

## Colors and live media

Run `python -m unittest windows.tests.test_appearance` in the desktop environment.
The tests use temporary profiles and cover guest isolation, reset, all hue
positions, a real settings widget, draft continuity and transparent edges.
Use `PM_COLORS_GALLERY` to request synthetic PNG captures. For the offline
two-peer check, run `python -I -B scripts/test_live_peer.py -v`. Set
`PM_LIVE_PEER_CHECK=1` to exercise the Qt client against that local peer.
Both media checks use synthetic sound and images without an API key.

## Standalone installer

Use the standard .NET Framework x64 C# compiler and Inno Setup 6 with Russian
messages. Keep the output folder outside the source tree. Start a new output
directory for each assembly. The scripts reject unverified archives, select
only pinned wheels and check the resulting inventory. Run without Python
optimization so all acceptance assertions run.

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
& $py -B windows\packaging\assemble.py "$work\bundle"
if ($LASTEXITCODE -ne 0) { throw 'Assembly failed' }
& $py -B windows\packaging\installer.py "$work\bundle"
if ($LASTEXITCODE -ne 0) { throw 'Setup build failed' }
Get-ChildItem "$work\bundle\output"
```

The installer and `SHA256SUMS` are in `output`. The program folder contains
`Third-party notices.txt` and `notices\inventory.json`. Do not distribute the
build cache, pip reports, personal profiles or CI logs. Before a public release,
review the bundled components' distribution terms and go through the normal
release decision separately. An installer test does not publish an update.

## Automated checks

[Windows desktop workflow](ci/windows.yml) is a manual template. The validation
repository places it under `.github/workflows/windows.yml`. It has read-only
repository permissions and uses the standard Windows runner. Only opt into
`download` with `installer` when the checked setup needs to be retrieved.
There is no release, site or package-publishing step.

| Surface | What the checks exercise |
| --- | --- |
| Tasks | Two real bridge processes with offline test replies, isolation, missing service, crash recovery, delayed local writes, correction and resume guards |
| UI | English and Russian startup, model picker, cloud switch, visible update entry, voice states, independent drafts and files, tab restoration, cube and detachment |
| Hover | On the hosted runner at 125% and 150%, move the pointer over the cube and folded voice controls. Check label placement, size, focus and dismissal. Preview images contain only the test widgets. |
| Services | API and browser tool calls on loopback, simulated bot transport, private phone pairing and selected-chat access |
| Desktop input | A disposable window on a dedicated hosted desktop, focus, coordinates, Unicode, exclusive control and release |
| Media | Selected window recording, decoded frames, synthetic audio, isolated worktree changes, conflicts and review |
| Packaging | Bundled interpreters, DLL paths, signed-out Codex thread policies, signed-out Claude SDK, DOCX, XLSX, PPTX and PDF round trips |
| Installation | Installed UI, Start shortcut, single writer, blocked replacement while active, file-by-file reinstall check, preserved profile on uninstall |

Only the disposable hosted job sets `PM_TEST_CAPTURE=1` to exercise real window
input. Never enable that fixture on a machine someone is using. It targets
only a generated test window. The installer acceptance flag `--test-install`
is also restricted to a disposable GitHub-hosted Windows VM. The speech
check uses Windows synthesis and a local Vosk pack. A CI machine without an
English voice can only demonstrate silence decoding. Inspect the speech log
before reporting voice coverage.

For separate checks on a development Mac, use the repository Swift setup and
a Python environment with PySide6. Neither command uses a personal workspace.

```sh
bash windows/ci/history_mac.sh
bash windows/ci/remote_mac.sh
```

The first check passes a synthetic archive through the Swift store and back to
the Windows implementation. The second uses the actual Swift PM Remote client
code against a temporary loopback endpoint. It does not establish that an
iPhone and a user's Tailscale route are configured correctly.

## Remaining checks on a personal PC

The Windows x64 preview publishes the hosted test coverage separately from
the following manual checks. A hosted Windows Server run cannot establish
microphone quality, real account access or Windows 11 hardware compatibility.

1. Install under a standard Windows 11 account with 125% and 150% display
   scaling. Check touchpad dragging, screen edges, the system tray, restoring
   off-screen panes, sleep and resume, and two monitors with different DPI.
2. Sign in with test subscriptions. Check account changes, model and effort
   lists, quotas and sign-out. Use a deliberately small authorized prompt if
   model billing is acceptable. Confirm correct per-chat results after switching.
   After a Claude login, verify a first reply, relaunch and ask a follow-up
   in the same chat. Hide an additional ChatGPT profile, reopen its existing
   chat, verify the account in the picker and limits, then restore it.
3. On speakers and headphones, check recognition after pauses, interruption,
   an intentional “stop”, speaker echo, mute, unplugging an audio device and
   selecting a different Windows voice. Exercise GPT Live separately with a
   test API key and budget. Check that ending a call releases the microphone.
4. Test the primary Git workspace and its independent repair copy with a
   harmless bug and an unrelated local edit. Verify the diff and final files.
   Confirm consent and cancellation using a disposable application window.
5. Pair an actual phone using a private test network. Test revocation from
   the PC. Verify the optional Telegram and GitHub integrations using test
   accounts without private projects or conversations.
6. Test a real version-to-version upgrade with a prior installer and a test
   profile. The automated reinstall check uses the same version. Compare
   the public digest with the downloaded installer. This preview is unsigned.
