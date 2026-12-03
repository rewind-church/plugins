# Connect a dedicated Outlook review mailbox

Folder-only review needs no Microsoft account. To add email intake, use a
dedicated review account and one designated reviewing computer. Ask your
Microsoft 365 administrator for its account object ID, primary SMTP address,
and a local credential helper approved for that account. The helper must emit
a short-lived **delegated** Microsoft Graph access token on stdout. It should
store and refresh credentials through your organization's approved broker.
The plugin does not provide its own Microsoft sign-in or grant permissions.

Use delegated `User.Read` and `Mail.ReadWrite`. The plugin creates reply drafts
and verifies their disposition. Send a reviewed draft in Outlook itself; the
plugin does not need `Mail.Send`, application-wide permissions, or the
Microsoft 365 connector in Claude.

1. Copy [connection.example.json](./connection.example.json), replace every
   example value, and choose a cutoff so historical messages aren't replayed.
   The [version 1 schema](./connection.v1.schema.json) describes the settings.
2. Save it as `outlook-connection.json` in the engine's **local** data folder:
   - macOS: `~/Library/Application Support/ChurchCopyReview/`
   - Windows: `%LOCALAPPDATA%\ChurchCopyReview\`
   - Linux: `${XDG_DATA_HOME:-$HOME/.local/share}/church-copy-review/`
3. Set the workspace and credential-helper paths to absolute paths. Escape
   Windows backslashes in JSON. On Windows the approved helper must be an executable `.exe` (not a batch file); on all platforms it runs without arguments. Keep both the settings file and helper private
   to the reviewing account. On macOS/Linux use mode `0600` for the settings.
   Never put tokens in this file, House Style, chat, or a shared folder.
4. Open the dedicated review folder in Cowork and say **check the Outlook
   review connection**. The engine verifies the authenticated mailbox and its
   inbox before importing anything. Start with synthetic messages and confirm
   the review copy, the reply draft in the original thread, and its Sent Items
   receipt after sending from Outlook. Only then use real submissions.

Schedule Outlook intake only after that check. In Cowork select the same
review workspace as the task's folder, enable **Require this computer**, and
name the dedicated mailbox in the instructions. The designated computer must
stay awake with Claude Desktop open. Verify a scheduled synthetic run before
using real submissions. See [Cowork scheduling](https://support.claude.com/en/articles/13854387-schedule-recurring-tasks-in-claude-cowork). Scheduled runs can save drafts; they never send. A request
to check `Submissions` only never opens Outlook, even when it is configured.
