# Show a window during a GPT Live 1.2 call

Available in Proto-Mind 0.88.0 for macOS and Windows.

## Try it

1. In **Settings → Voice**, choose **GPT Live 1.2**, set up your OpenAI API key
   and leave **Audio only** off. These choices apply to the next call.
2. Open a harmless example, such as a spreadsheet with a large total.
   Start the call from the voice button. The microphone starts once authorized.
   The screen stays off.
3. Press the **eye**. Choose one window or one display. On Mac the system
   picker opens. On Windows use the list in the call. Check the local preview.
   Drag across the preview to narrow the area. Reset the selection to start over.
4. Press **Share**. Wait for **Sharing live**. Change the total and ask
   “What changed?” Use larger text or zoom in for small details.
5. Fold the call into the cube. Use the orange square on the cube or the
   call panel to **stop video**. Keep talking, or use the eye to pick a new
   source. Hanging up ends both audio and capture.

Closing the picker or folding an unconfirmed preview cancels capture.
Muting the microphone during a share keeps sending video. A new call
always starts with the screen off. Selecting a window limits exposure to
that window. Display sharing can include notifications, other apps and
the floating controls. A region follows the same relative part of the image
when its contents move. Close private material before sharing.

## Give spoken commands without hearing replies

In 0.90.4 or later, choose **Settings → Voice → GPT Live → Mute replies for the next call**.
You can also right-click the desktop character. This choice skips the opening
greeting and resets when the call ends. To change it during a call, use the
speaker beside the hang-up button, even when folded. Open the transcript to
read replies. Muting playback immediately discards queued audio. It leaves
the microphone, video, task permissions, selected voice and API billing unchanged.

## Where the picture goes

The eye is available in a connected, video-capable GPT Live call. The free
system voice and audio-only calls have no video track. PM sends only
the selected image and separate microphone audio to OpenAI. There is no
camera or system audio capture. The sharing indicator reflects outgoing
video. It cannot guarantee the model observed every detail.

[GPT Live samples incoming frames](https://developers.openai.com/api/docs/guides/voice-webrtc#share-video).
Brief actions or small text can be missed. The orange square stops new frames.
Earlier frames can remain in the conversation. OpenAI can include up to
eight sampled images in a [delegated request](https://developers.openai.com/api/docs/guides/live-delegation?site_locale=en),
even shortly after stopping. A spoken request to fix an issue can pass a
description to a PM task. The working chat does not automatically receive
images or a recording. Use **Show Me** to review and submit a clip.

## Charges

The API requires separate billing. At the [OpenAI rates](https://developers.openai.com/api/docs/pricing#live-session-duration)
checked on December 19, 2026, an active call costs **$0.05 per minute**
without video and **$0.07 per minute total** during video. For example,
a five-minute active call with two minutes of screen sharing costs $0.29
for the Live stream. Add command-model input, image and output tokens,
tool charges and any paid work the user requests.
[WebRTC initialization](https://developers.openai.com/api/docs/guides/voice-webrtc)
bills 15 seconds of voice up front and credits that amount toward the session.

If the connection is rejected, check API access, balance and command model.
On networks where WebRTC fails, choose **Audio only** and start a new call.
PM never opens a second paid session automatically.
