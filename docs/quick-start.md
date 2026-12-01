# Quick start

Install Merlin in your own host, authorize your connectors, and run a fresh
brief. Your local state stays private; shared work stays in its source system.

## How Merlin works

Merlin keeps a short, source-backed list of what deserves your attention, and
helps you act on it without losing track of what changed.

1. **Refresh.** Merlin reads your work sources. With Linear as your primary
   work system, it reads Linear first, then the sources you use from Calendar,
   Gmail, and Slack for deadlines, commitments, and changed facts. The model
   ranks at most six items, each with why it matters now, one next action, and
   source links.
2. **Brief.** The result is saved locally as your brief. **Now** is the first
   item you can act on. **Needs you** holds decisions only you can make.
   **Admin** holds pending previews and checks that Merlin is tracking; it never
   displaces real work.
3. **Quick answers.** "What's next?" answers instantly from the saved brief and
   refreshes in the background when the brief is stale. Ask for a refresh when
   you want a fresh scan before deciding.
4. **Act.** Mark items Done, Later, or Dismiss. Ask Merlin to think an item
   through, capture work into Linear, prepare an issue for agent pickup, draft
   a weekly update, or reconcile Linear and GitHub with what actually happened.
5. **Approve.** Anything that changes shared state is a preview first. You see
   the target, the before/after, and the consequence. Merlin applies only what
   you approved, reads the result back, and reports it as done only after the
   read-back matches.

Merlin remembers bounded facts and decisions on your machine. Source documents,
messages, and transcripts stay in their own systems.

## Prerequisites

- macOS or Linux. Windows is not supported yet.
- Python 3.11 or newer as `python3` on your `PATH`. The `python3` that ships
  with macOS is 3.9; install a current one with `brew install python` or from
  [python.org](https://www.python.org/downloads/).
- Claude Code or Codex with plugin support.
- Your own accounts for the sources below. Merlin bundles no credentials or
  connector clients; it uses the connectors your host already has.

Refresh needs at least one source. Tell Merlin which of Google Calendar, Gmail,
and Slack you use; until you do, all three are required. If you choose Linear as
your primary work system, Linear is also required and Merlin reads it first. It
can be your only source. Merlin doesn't read the ones you leave out or report them as failed. A
failed required source keeps your last good brief and names the gap. Google
Drive, GitHub, Zoom, and Granola are optional: they add document context,
repository evidence, and meeting reconciliation.

## Connect your sources

Connect the sources you use before your first refresh. Each person connects
their own accounts; installing Merlin never shares anyone else's access.

### Claude Code

1. Sign in with a claude.ai subscription (`/login`, then `/status` to check).
   Connectors from claude.ai do not load when Claude Code uses an API key, a
   cloud provider, or a `claude setup-token` token.
2. At [claude.ai connector settings](https://claude.ai/customize/connectors),
   add and sign in to the ones you use: Google Calendar, Gmail, Linear, and
   Google Drive. If you use Gmail or Calendar, connect them there.
3. If you use Slack, add its official plugin: `/plugin install slack@claude-plugins-official`,
   then complete Slack's sign-in. A workspace admin may need to approve it.
4. Optional sources:
   - Granola: `claude mcp add granola --transport http https://mcp.granola.ai/mcp`
   - GitHub: `claude mcp add --transport http github https://api.githubcopilot.com/mcp/ --header "Authorization: Bearer <token>"`
   - Linear without the claude.ai connector: `claude mcp add --transport http linear-server https://mcp.linear.app/mcp`
5. Run `/mcp` or `claude mcp list` and finish any sign-in marked as needing
   authentication. [Claude Code MCP docs](https://code.claude.com/docs/en/mcp)

### Codex

1. Sign in to Codex with ChatGPT. Some connectors are unavailable with
   API-key sign-in.
2. Installing Merlin declares Calendar, Gmail, Drive, Slack, Zoom, Linear, and
   GitHub apps. Connect the ones you use when Codex prompts you. If an app is not
   connected, connect it in ChatGPT's apps settings, then start a new Codex
   session. On Business and Enterprise workspaces an admin may need to enable
   the app first. [Codex plugin docs](https://learn.chatgpt.com/docs/plugins)
3. If Linear's app is unavailable, use Linear's remote server:
   `codex mcp add linear --url https://mcp.linear.app/mcp`, then
   `codex mcp login linear`.
4. Run `/mcp` or `codex mcp list` to see what is connected.

Your first refresh is also a connector check: Merlin reports exactly which
sources it read and which failed.

## Install

For Claude Code, run:

```bash
claude plugin marketplace add rowbradley/merlin
claude plugin install merlin@merlin
```

Run `/reload-plugins` or restart your Claude Code session after installation.

For Codex, run:

```bash
codex plugin marketplace add rowbradley/merlin --json
codex plugin add merlin@merlin --json
```

Start a new Codex task or session after installation. Check that Merlin's skills
and MCP tools are available before your first run.

## Run your first brief

In a fresh session, say:

```text
$merlin, refresh my brief and help me choose what to start.
```

In Claude Code, use the namespaced skill invocation `/merlin:merlin` with the
same request if your host requires it.

Merlin asks whether Linear is your primary work system. Choose Linear to use
its initiatives, projects, and issues as the work hierarchy. Choose no primary
work system to use the communication-led brief. Merlin also asks which of
Calendar, Gmail, and Slack you use; if you don't say, it uses all three. Both
preferences stay local. To change your sources later, say "Use only Calendar
and Gmail for Merlin refreshes."

Authorize the required native connectors before completing Refresh. Your first
useful result is a ranked brief with a recommended next action and any coverage
gaps. Later, a bare `$merlin` uses the cached brief for a quick answer; ask for
Refresh when you want a fresh source scan.

## Add your key documents

Say "Set up my Merlin key documents" and provide the 2–5 documents your work
depends on, such as a product spec, roadmap, team norms, or project brief.
Confirm each document's title, locator, and one-line purpose. Merlin keeps at
most 10 references and reads document bodies live when they are relevant.

Optionally add your team's issue standard. Its purpose must name it as the
issue standard for the target team. Merlin reads it with the native connector
before drafting or preparing issues. Without one, Merlin follows the bundled
[Issue standard — human brief + agent pickup](../skills/linear-agent-pickup/references/issue-standard.md).
No team standard is required. If a configured standard cannot be read, Merlin
reports the gap and stops the affected draft rather than guessing its policy.

## Prepare Linear checkout

Before using issue checkout, create a label named exactly `Checked out` in
your Linear team. Each issue also needs exactly one existing descriptive label,
such as `Bug` or `Feature`. Checkout adds `Checked out` alongside that label;
check-in removes it and preserves the descriptive label.

Merlin reads the labels back before beginning execution. An existing checkout
blocks duplicate execution until an authorized release or handoff. This is a
cooperative signal, not an exclusive lock.

## Review shared changes

Shared writes are always previewed and approved. Merlin shows the provider,
target, action, proposed before/after outcome, and practical consequence. It
refreshes the evidence before applying the approved change, then reads the
provider result back and reconciles it locally before claiming completion.
An ambiguous result stays `unknown`; Merlin does not blindly retry it.

## Keep local state private

Each person uses their own `~/.merlin/merlin.sqlite3`. It contains private local
configuration, bounded facts, decisions, approvals, and verification receipts.
It does not store source bodies, raw transcripts, or credentials. Do not share
a live state directory between people.

Set `MERLIN_STATE_DIR` to use another directory. For backups, recovery, or
moving your own state to another device, follow the
[local state guide](local-state-migration-and-recovery.md).

## Things to say

| You want to | Say |
| --- | --- |
| Start your day | "$merlin, refresh my brief and help me choose what to start." |
| A quick next step | "What's next?" |
| See everything current | "Open my Merlin brief." |
| Talk an item through | "Think this through with my Merlin context." |
| Track a request | "Capture this into Linear." |
| Hand work to an agent | "Prepare DEV-123 for agent pickup." |
| Write a status update | "Draft my weekly update." |
| Sync Linear and GitHub with reality | "Reconcile this workspace." |
| Review meetings | "Reconcile my last two meetings." |
| Clear an item | "Mark that Merlin item done." or "Later until Monday." |
| Stay current | "Check Merlin for updates." |

## Troubleshooting

- **Merlin's skills or tools don't appear.** Reload plugins or start a new
  session, then confirm `merlin@merlin` in your host's plugin list.
- **The server won't start.** Run `python3 --version` in the same shell your
  host uses. Merlin needs 3.11 or newer and says so when it starts on an older
  version.
- **Refresh failed.** Merlin names the source that failed and keeps your last
  good brief. Reconnect that connector in your host and refresh again. If you
  don't use that Calendar, Gmail, or Slack source, ask Merlin to stop using it,
  as long as another required source remains.
- **The full brief shows some records as one line.** The brief was shortened to
  fit its size limit, and it says how many records were shortened. Current
  items are listed first, by title and status, for as long as there is room.
  Ask Merlin to show more of the current queue for those, and say "Review
  Merlin's attention backlog." for older prepared records.
- **Merlin asks about Linear again.** The choice is stored per state directory.
  Check that `MERLIN_STATE_DIR` points where you expect.
