# Pulse, automations and external agents

For Proto-Mind desktop on macOS and Windows. [Русский](AUTOMATIONS_RU.md)

## Start with a local reminder

1. Choose **Pulse** in the sidebar. Select **…** to name your home chat and review its controls. Each local profile gets one home chat with an independent conversation, draft and model.
2. Type “Remind me in half an hour to take a break.” Review the suggested time and press **Save and enable**. A reminder works without a model account.
3. Open **Automations**. You can run a check now, pause, edit or delete a schedule, and open its history. Running a one-time check now consumes its upcoming slot.
4. Choose a history entry and send its reference to the home chat. Review the draft before sending it. A connected model can then request the text of that specific record.

## Delegate a project

Choose ChatGPT, Claude or a connected API with PM tools enabled. Check the home controls under **…**. Try this in a profile with a Northstar project.

> Create two separate threads for Northstar. Ask the first to draft a three-step plan from the brief and the second to identify missing requirements. Show the chats in the side windows. Bring their replies back here once both finish.

Specify the names of saved connections if you want different recipients. Check the target project and file access. Starting an empty chat and delegating a task are separate operations. If a task takes time, ask “What is ready and where do you need me?” later. A response can arrive before an external action or file is verified.

With control enabled, the home model can request task names, replies and schedule reports, create and rename threads, delegate work, ask for clarification, request Stop on an identified run, open PM sections, show or hide side windows and place chats. It can draft schedules or pause an existing one. You enable a new schedule in the editor.

- Check the recipient and text if a review appears. Windows asks before each handoff. Mac asks before sending to an API, an external program, a recipient with independent project or computer access, or another ChatGPT account. Existing access on a recipient still matters. Stop cannot undo previous changes.
- PM control alone grants no keyboard, mouse or screen access. Connecting API tools also enables that connection’s PM tools, such as the in-app browser. Tasks created from the home chat do not inherit home control.
- External and local models can receive text work. If you use one as the home model, the buttons still work but the model cannot operate PM. You can turn controls off and keep the conversation.

## WhatsApp and Telegram in the home chat

Starting in 0.90.6, enable **Control PM** in the home chat’s **…** menu. Use ChatGPT, Claude or an API model with PM tools enabled. Sign in to the messenger inside PM yourself. Keep login codes out of the chat. This uses the web tabs and requires no bot.

- “Open WhatsApp in the first side window.” PM selects the existing tab there or creates one. Opening a tab alone returns no chat content.
- “Find Alex in Telegram and summarize the last three messages.” Your chosen model receives requested text from the messages currently loaded, up to 50 per observation. Opening a conversation may mark messages as read.
- “Tell Alex on Telegram I’m on my way.” A direct command can send a message without an extra click. Ask for a draft in PM if you only want suggested wording.

After a clarification, PM shows a separate preview of the messenger, recipient and exact message. Choose **Send** or **Cancel**. A choice or a typed answer in a question card cannot approve a send by itself. The preview expires with the request. On Windows, moving a late reply to the draft keeps it separate from a direct command.

For duplicate names, select the conversation yourself and specify “the open chat”. PM leaves existing drafts alone. If the recipient changes or the connection drops, check the conversation before sending again. Seeing an outgoing message does not establish delivery or a read receipt.

In 0.91.3, you can clarify the recipient or message in the running task. Wait for PM to show that the correction was accepted. WhatsApp delivery is reported only when PM can match a delivery mark to the new outgoing message. If the result is unclear, check the chat before asking again.

These home commands depend on the web clients. Other chats do not inherit the commands. Computer access is configured separately.

## Design a schedule

Use a template, ask by voice, or start a message with **/auto**. The local parser recognizes common English and Russian phrases. Check the proposed fields before saving. If a regular conversation was mistaken for a scheduled request, the editor can send just the original unchanged message.

| Goal | Source and behavior |
| --- | --- |
| Opportunities | “Every two hours check Freelancehunt for Swift or Python projects. Give me links and budgets.” Use a model for relevance filtering. PM reads public listings without placing bids. |
| Important mail | “Every weekday at nine check my email. Only alert me if something looks urgent.” Enter your public IMAP server, mailbox and app password in the form. PM reads the date, sender and subject for up to 20 previously unseen unread messages per run via TLS on port 993. It leaves them unread. |
| Daily digest | Use a public HTTPS page, RSS, Atom or JSON feed. The reader uses the server response without browser cookies, login or JavaScript. |
| Project updates | Use **owner/repository** for recent commits to a public GitHub project. PM checks commit IDs and messages. It does not download patches. |
| Metrics | Choose a project and a relative text file such as **metrics.csv**. Economy mode skips model processing for unchanged files. |
| Reminder | Choose no model and no source. Choose a time. |

A schedule has one source. Without a model PM returns the data or reminder itself. For filtering or summarization choose ChatGPT through Codex, Claude, a connected API or Ollama. External ACP apps run in chats only. Checks use the instruction, a bounded sample and a short previous result. A feed check is a recent sample and can miss items between runs.

When a list goes straight to history without a model or a report file, PM fits whole entries into the 12,000-character result. Overflow stays eligible for the next check. For Freelancehunt, PM keeps the identifiers of remaining projects as hashes and revisits up to five pages, even when the first page is familiar. Projects can disappear from the public feed between checks. A saved report can contain more entries than its history preview.

Choose a one-time check, a fixed interval from 5 minutes to 30 days, daily time or specific weekdays. Local time follows the computer. For a fixed location, use an IANA name such as **Europe/Kyiv**. The editor previews the next run.

**Keep PM running.** You can fold the workspace into the cube. On Windows opt into the tray option to keep PM running on window close while schedules are active. Ctrl+Q quits the app. While the device sleeps or PM is closed, checks stop. With catch-up enabled, each schedule can run one missed check on wake or restart. Everything runs on this device.

**Set a budget.** The default is 12 model attempts per schedule per day. Choose 1–288. Midnight follows the schedule’s time zone. Economy mode can skip unchanged pages and files. Mail, commits and feed entries are tracked by ID. A manual run also counts when it reaches a model. This cap counts PM attempts. A provider can charge separately for tokens or additional calls.

**Review history.** PM keeps the last 30 runs for each of up to 48 schedules. Choose new results, every result or silent mode. If PM cannot tell whether a model received a request, it pauses that schedule. Check existing work before running it again.

Schedule storage is protected with AES-GCM and a Mac Keychain key or with Windows DPAPI. Enter app passwords in the credential field only. Keep credentials and signed URLs out of chat, instructions and source links. A selected cloud model receives the check data. Conversation exports exclude the schedule store. If you enable reports, each result also creates a readable **PM-….md** file in the chosen project. Deleting the schedule preserves those files.

## Agent setup

On Mac, open **Settings → Connections → External agents · ACP**. On Windows use **Settings → Models → External agent · ACP**.

1. Install your provider’s own CLI and sign in there. The form links to instructions and shows a login command when available. Existing ChatGPT and Claude profiles can stay as they are.
2. Review the detected path or choose the local executable. Check the file and approve the connection test. Windows needs a native **.exe**. Direct .cmd and WSL launchers are unsupported.
3. Select the connection in chat. PM offers the models and effort options advertised by the agent, falling back to the program’s defaults when it does not offer a menu. Verify the file again after an upgrade.
4. Removing the connection keeps prior chats. Sign out in the external program if needed.

| Agent | ACP launch preset |
| --- | --- |
| [Cursor](https://prod.cursor.com/blog/jetbrains-acp) | agent acp or cursor-agent acp |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent/blob/main/website/docs/user-guide/features/acp.md) | hermes acp or hermes-acp |
| [Grok Build](https://docs.grok.com/build/cli/headless-scripting) | grok --no-auto-update agent stdio |
| [Google Antigravity](https://antigravity.google/docs/cli/acp/) | agy acp |
| [GitHub Copilot](https://docs.github.com/en/copilot/reference/copilot-cli-reference/acp-server) | copilot --acp --stdio |
| [Kimi Code](https://moonshotai.github.io/kimi-cli/en/reference/kimi-acp.html) | kimi acp |
| [Mistral Vibe](https://github.com/mistralai/mistral-vibe/blob/main/docs/acp-setup.md) | vibe-acp |
| [OpenCode](https://opencode.ai/docs/cli/acp/) | opencode acp |
| [ACP v1](https://agentclientprotocol.com/) | A standalone executable that starts a stdio server with no arguments |

Presets describe how PM starts a program. Availability and billing depend on the installed version, provider and account. An agent can make several requests for one reply. It runs as your operating system user, can have its own permissions and may start background processes. Use programs you trust. PM uses a temporary working directory, declines ACP permission requests and offers no PM, filesystem or terminal tools through ACP. The program can still use its own capabilities.
