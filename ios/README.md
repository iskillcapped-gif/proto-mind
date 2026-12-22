# PM Remote for iPad and iPhone

Native iOS and iPadOS 17+ companion to **Proto-Mind for macOS or Windows**.
The paired computer owns the conversations and runs the tasks.

## PM Remote 0.3.5 · Draft recovery and access labels

If PM Remote cannot read its local data, it pauses editing and sending. Unlock
the device and retry loading. A pending command is checked by ID without
resending it. Its draft stays available until delivery can be confirmed.

With desktop 0.91.6, the chat and Duck distinguish chat, project edits and
full access. Windows allows a phone to steer an active project task. A new
message from the phone in that project mode starts in chat only. A stopped or
failed Windows task now has a short status in the transcript. Check the PC for
diagnostics or an unconfirmed outcome.

## PM Remote 0.3.4 · Duck

Open **Duck** in the top bar for a full-screen local preview. Drag your finger,
tap the character, or try **One more project**. Duck starts silent. For a live
companion, use desktop 0.90.0 or later and complete the pairing steps below.

- Open **Duck options → Duck antics** to preview 15 silent gestures. The **Holiday hat**
  switch is local to the iPad or iPhone. When idle,
  Duck gets curious after two minutes, dozes after five and sleeps after ten.
  From midnight to 5 AM the idle clock runs twice as fast. Desktop 0.91.1 and
  PM Remote 0.3.4 sync all 15 gestures. Older clients ignore new scenes and
  continue receiving the original six gestures, gaze and activity.
- Scrolling an expanded reply, typing, touching Duck and using a trackpad in
  the Duck view count as local activity. A sleeping computer companion won't
  interrupt reading. Manual sleep can be ended by tapping Duck or **Wake**.
  PM Remote does not track scrolls in other apps or send them upstream.
- Enable **Duck** beside the paired device on the computer. iPad opens Duck on
  first connection by default. The menu lets you change this behavior, choose
  which side of the display the tablet is on, keep the screen awake while this
  view is open, or pick **Silent**, **Chirps** or **Voice**. Hide the controls
  with the viewfinder and tap the picture to return.
- Only one device at a time can host the live character. Backgrounding or
  closing the tablet view releases its lease. The ordinary desktop cube
  remains usable while Duck visits. A lost connection may take a few seconds
  to clear. The app retries the read-only stream with bounded backoff.
- **Duck access is separate from chat access**. It reveals relative gaze,
  activity, the number of tasks (capped at nine) and the level of live speech.
  It includes activity in unshared chats, with no titles, contents, audio,
  images, keyboard input or other personal payloads in the animation stream.
- To talk, separately share your home chat or another chat in PM. Choose
  that conversation, dictate or type, then review and send. The mic button
  requests device-only local recognition. Use the keyboard where that is
  unavailable. **Voice** reads the first 1,200 characters of the matched reply
  on this device. Expand the card to read the received reply. Stopping playback
  preserves the text. Normal refresh pauses transcript downloads for the chat
  behind Duck. Ambiguous and older replies are never automatically spoken.
  The selected provider's normal billing and this chat's desktop access still
  apply. A live GPT or system voice session on the desktop stays on the desktop.
- [Руководство по Уточке](../native/DUCK.md)

## Chat features

- Projects and explicitly shared chats, current model/account/access labels.
- Saved messages, earlier-message pages, current streamed answer and task state.
- Send a new task, update a running Codex or Claude task, or stop its exact turn during preparation or execution.
- Desktop 0.91.1 lets a direct message from a paired device use WhatsApp or
  Telegram inside the shared home chat when PM controls and full desktop access
  are already on for that chat. No phone update is required for this fix.
  Send requests must come from the user. If delivery is uncertain, check the
  conversation before starting a new send.
- In a shared chat, choose a suggested answer or type a free reply to an active
  PM workspace question. PM Remote rechecks the question before posting. Native
  0.76.0 checks its chat, request and question again while recording the answer.
  A late answer cannot start a new turn. A saved answer still needs the model
  to read it. The regular composer keeps its own draft.
- The newest messages take priority on a long page. Use Earlier messages to
  retrieve older rows. Use Read more on an oversized message to load the next
  part from the Mac. PM Remote checks that the saved text still matches.
- Create a chat using the selected chat's project/model/account. Full Mac and API
  tool permission are **not** inherited. Enable those separately on the Mac.
- Phone drafts and pending command IDs survive an app restart. Mac drafts and
  navigation are preserved. Closing the phone client does not stop accepted work.
- Russian/English follows the device language; Dynamic Type and light/dark system
  appearance are supported.

Attachments, provider/account switching, push notifications and background polling
are outside this version. Files remain on the computer. A response completing
does not establish that every task action succeeded.
The transcript is text only; long messages/live output and task-update previews
are bounded. No provider credentials or raw tool logs are transferred.

## Build and install

Open `ProtoMindRemote.xcodeproj` in full Xcode with its iOS platform installed.
Choose your **Personal Team** in Signing & Capabilities and pair your device in
Xcode Device Hub. iOS 27 and iPadOS 27 support initial Wi-Fi pairing. On earlier versions,
connect and unlock the device with a data cable for the first pairing. Enable
Developer Mode if iOS requests it, select the device, and Run. After pairing, Xcode
can install over the same Wi-Fi network. An iPhone XS Max on iOS 18 is supported
by this app, but still needs that initial cable connection.
The bundle ID is `com.virencore.ProtoMindRemote`; change it to a unique ID if your
team needs one. No paid Apple membership is needed for testing on your own device.
Free provisioning is time-limited (Apple currently specifies seven days); rerun
from Xcode to renew it. This is not an App Store/TestFlight distribution.

For a simulator build with a local ad-hoc signature (no Apple account needed):

```sh
bash scripts/build_ios.sh
```

The script requires the full Xcode/iOS SDK and never changes `xcode-select`.
Keep simulator signing enabled: Xcode injects the application identity needed
by Keychain. Disabling signing can render fixture screens but does not validate
the real connection store.
The generated project is checked in. If target/source configuration changes,
install XcodeGen with Homebrew and run `xcodegen generate --spec ios/project.yml`.
Do not commit a personal team, signing credentials or `xcuserdata`.

## Private connection, including away from home

1. Install [Tailscale](https://tailscale.com/download) on the computer and your iPad or iPhone and
   connect them to the same private tailnet. Personal use has a free plan. Do not
   enable Funnel or make a public tunnel for this listener.
2. On the computer, run `tailscale serve --bg 8765`. Follow Tailscale's HTTPS setup and
   copy the resulting `https://your-mac.your-tailnet.ts.net` address. If using the
   standalone Mac app without its CLI integration, its executable is
   `/Applications/Tailscale.app/Contents/MacOS/Tailscale`.
3. In PM: **Settings → Connections → iPhone / iPad · PM Remote**. Save that HTTPS address
   and enable **Accept commands from PM Remote**. Choose **Shared chats**.
4. Create a pairing QR code. In PM Remote, scan it (or paste the pairing link).
   Return to the computer and approve the requesting device by name. Turn on
   **Duck** for this device if you want the live animation.
5. Keep the computer awake, PM open and Tailscale connected. PM remote access starts
   **off after every PM restart**, even if Tailscale Serve is still configured.

The listener binds only to `127.0.0.1:8765`. TLS is terminated by the operator's
private Tailscale Serve endpoint. Configure tailnet ACLs for your own devices if
other people use that tailnet. Pairing also requires its one-time secret and a
separate local approval. HTTPS certificates are validated normally; redirects,
cookies, credential stores and browser-origin requests are not used.

To disable the route, stop the connection in PM and run
`tailscale serve --https=443 off` for the dedicated Serve configuration. If you
already use Serve for another service, configure a separate endpoint rather than
overwriting its existing route. This project never runs Serve/Funnel commands or
changes the user's VPN automatically.

## Authority, storage and failure behavior

Each phone generates a random 256-bit bearer token stored only in its device-bound
Keychain item. The Mac keeps its SHA-256 digest, a device name and ID. Pairing links
expire after ten minutes, use a URL fragment and are consumed before approval.
Never publish them. Removing a phone or unsharing a chat immediately revokes
future access, while already accepted tasks continue. A phone can use the existing
permissions of a shared chat, including Full Mac: share those chats intentionally.

Connection metadata/receipts live outside PM's restored data in
`<Native-profile-parent>/ProtoMindConnections/<profile-hash>/mobile/`, protected
by a persistent exclusive lock and compare-before-write. They contain no token,
prompt or draft text. Private restore generation changes invalidate all devices
and the chat allowlist. Phone drafts/pending text use protected local Application
Support storage excluded from backups; transcripts are kept in memory only.

Before a command can reach a task, the phone saves its exact ID and the Mac
durably reserves it. A repeated ID with identical input returns its receipt;
different input conflicts. Interrupted reservations become `unknown`. Commands
older than ten minutes cannot execute anew; receipts are retained for a day.
Stop and live updates bind to the displayed run ID. There is no automatic retry
of a mutation after a timeout, reconnect, reload or app restart. The client only
queries its receipt; unresolved delivery requires checking the conversation.

## Verification

The iOS test suite covers the pose schema, wake priorities, per-turn reply
matching and no retry after uncertain delivery. The UI test rotates a simulator,
pets Duck, runs the night scene and verifies the return to normal controls.
Use `bash scripts/test_native.sh --duck-only` on Mac for the real loopback
stream and a disposable profile. No microphone, real account or task is used
by these tests. The simulator-only debug flag `--duck-preview` opens Duck
directly. Device builds do not include the loopback fixture.

For an optional end-to-end check, use an already booted disposable iPad
simulator named with the prefix `PM Duck QA`. Install the Debug app on that
simulator first. From the repository root, start
`PYTHONPATH=. python3 -B scripts/duck_simulator_host.py "$UDID"`.
When the fixture is ready, run the following in a second terminal against the
same simulator. The Qt test profile uses only the offline mock provider.

```sh
xcodebuild test -project ios/ProtoMindRemote.xcodeproj -scheme ProtoMindRemote \
  -destination "id=$UDID" -derivedDataPath ios/build -parallel-testing-enabled NO \
  -only-testing:ProtoMindRemoteUITests/DuckLaunchTests/testPairedChatMessage \
  'OTHER_SWIFT_FLAGS=$(inherited) -DPM_DUCK_LOOPBACK_QA' CODE_SIGN_IDENTITY=-
```

The app consumes a one-use test fixture in its simulator container. The host
verifies a single submitted message and reply, retention of the desktop draft
and release of the display lease. No real key or live provider is needed.

`bash scripts/test_native.sh --mobile-only` exercises the real loopback HTTP
listener, pairing/approval, allowlist, two parallel fixture tasks, steering, exact
stop, history persistence, revocation, restore invalidation, HTTP framing and
client lost-reply/restart reconciliation. The exact `ios/Shared` client code is
compiled by that test on macOS. It uses disposable profiles and fake provider
transports, with no paid model calls.

This does not replace the iOS SDK build, simulator/UI check, Keychain/camera check
on a phone, or a real Tailscale link over cellular. Record those separately in the
release notes; never infer them from the portable protocol tests.

The app-hosted `ProtoMindRemoteTests` target exercises the real iOS Keychain and
draft storage with disposable keychain services and temporary folders. Run the
scheme's tests in Xcode, or use `xcodebuild test` with an installed simulator's
destination and `CODE_SIGN_IDENTITY=-`. The file-protection assertion is a
separate test explicitly skipped on the simulator; run it on the physical phone
as well. These tests never connect to a provider or the operator's Mac profile.

References: [Apple account capabilities](https://developer.apple.com/help/account/basics/about-your-developer-account),
[Apple device pairing](https://developer.apple.com/documentation/xcode/pairing-your-devices-with-your-mac),
[Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve),
[Tailscale personal plan](https://tailscale.com/pricing).
