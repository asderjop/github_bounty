# GitHub Bounty Scout

An automated, zero-cost pipeline that monitors open-source GitHub bounties (**BountyHub** & **Algora**), triages them using the **Google Gemini API** with structured outputs, and sends real-time **Discord** alerts.

## How It Works

1. **Scheduled Execution:** Runs automatically every 4 hours via GitHub Actions (`cron: "23 */4 * * *"`) or on demand via `workflow_dispatch`.
2. **Issue Discovery:** Queries the GitHub Search API for open issues with `bountyhub-bot` comments or the `💎 Bounty` (Algora) label.
3. **Hard Filters:** Drops noise before calling the LLM:
   - Already assigned issues
   - Repositories with fewer than `10` stars (`MIN_REPO_STARS`)
   - Bounties under `$30` (`MIN_BOUNTY_USD`)
   - Issues with more than `3` existing claims (`MAX_EXISTING_CLAIMS`)
4. **AI Triage:** Sends the issue body and recent comments to the Gemini API using **Pydantic** structured outputs (`BountyEvaluation`) and automatic **multi-model fallback** to handle `503` spikes.
5. **Discord Alerts & State Tracking:** Sends a formatted embed (payout, summary, tech stack, stars, comment count) via Discord Webhook and commits processed URLs to `seen_issues.json` to avoid duplicates.

## Tech Stack

- **Language:** Python 3.11
- **Automation:** GitHub Actions
- **AI / Structured Output:** `google-genai`, `pydantic`
- **APIs:** GitHub REST/Search API, Discord Webhooks

## Setup

1. **Fork or clone** this repository.
2. Add the following **Repository Secrets** under **Settings → Secrets and variables → Actions**:
   - `GEMINI_API_KEY` — Your Google AI Studio API key.
   - `DISCORD_WEBHOOK_URL` — Webhook URL for your target Discord channel.
   - *(Note: `GITHUB_TOKEN` is provided automatically by GitHub Actions.)*
3. Under **Settings → Actions → General → Workflow permissions**, enable **Read and write permissions** so the bot can commit updates to `seen_issues.json`.
4. Adjust the thresholds (`MIN_BOUNTY_USD`, `MIN_REPO_STARS`, `MAX_EXISTING_CLAIMS`) at the top of `scout.py` if needed.
5. Trigger your first run from the **Actions** tab (**BountyHub Scout → Run workflow**).