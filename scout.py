import json
import os
import re
import time
import requests
from google import genai
from pydantic import BaseModel, Field

# --- Configuration ---
MIN_BOUNTY_USD = 30.0
MIN_REPO_STARS = 10
MAX_EXISTING_CLAIMS = 3
SEEN_FILE = "seen_issues.json"

SEARCH_QUERIES = [
    "is:issue is:open commenter:bountyhub-bot",
    'is:issue is:open label:"💎 Bounty"',
]

MODELS = [
    "gemini-3.1-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
]

GITHUB_TOKEN = os.environ["GITHUB_TOKEN"]
DISCORD_WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]

GH_HEADERS = {
    "Authorization": f"Bearer {GITHUB_TOKEN}",
    "Accept": "application/vnd.github+json",
}

client = genai.Client(api_key=GEMINI_API_KEY)


class BountyEvaluation(BaseModel):
    viable: bool = Field(description="True only if funded, not taken, and reasonable scope.")
    is_funded: bool = Field(description="True by default unless explicitly marked 'Promised' or unescrowed.")
    is_available: bool = Field(description="False if a maintainer said it is taken, assigned, or closed to PRs.")
    summary: str = Field(description="2-sentence plain English summary of the task and why it is worth doing.")
    tech_stack: str = Field(description="Main languages or frameworks required (e.g., Python, C++, React).")


def load_seen() -> set:
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r") as f:
            return set(json.load(f))
    return set()


def save_seen(seen: set):
    with open(SEEN_FILE, "w") as f:
        json.dump(sorted(list(seen)), f, indent=2)


def extract_bounty_amount(issue: dict, comments: list) -> float:
    # 1. Check Algora / bounty labels (e.g., "$100" or "$1,000")
    for label in issue.get("labels", []):
        match = re.search(r"\$(\d+(?:,\d{3})*(?:\.\d{2})?)", label["name"])
        if match:
            return float(match.group(1).replace(",", ""))

    # 2. Check bountyhub-bot or algora bot comments
    for c in comments:
        user = c["user"]["login"].lower()
        if user in ("bountyhub-bot", "algora-pbc", "algora-bot"):
            match = re.search(r"\$(\d+(?:,\d{3})*(?:\.\d{2})?)", c["body"])
            if match:
                return float(match.group(1).replace(",", ""))
    return 0.0


def evaluate_with_gemini(issue: dict, comments: list, amount: float) -> BountyEvaluation:
    recent_comments = "\n---\n".join(
        f"{c['user']['login']}: {c['body'][:600]}" for c in comments[-8:]
    )
    prompt = f"""
    Evaluate this GitHub bounty issue for a solo robotics/CS student.
    Set is_funded=True BY DEFAULT unless the text explicitly says "Promised" or "not paid in advance".
    Set viable=False ONLY if:
    1. A maintainer explicitly says it is already assigned, spoken for, or no new PRs will be accepted.
    2. It is a massive multi-week architectural rewrite for under $100.
    3. It explicitly states the bounty is unescrowed / "Promised" only.

    Title: {issue['title']}
    Bounty: ${amount}
    Body:
    {(issue.get('body') or '')[:2000]}

    Recent Comments:
    {recent_comments}
    """

    last_error = None
    for model_name in MODELS:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config={
                    "response_mime_type": "application/json",
                    "response_schema": BountyEvaluation,
                },
            )
            return BountyEvaluation.model_validate_json(response.text)
        except Exception as e:
            last_error = e
            print(f"  -> {model_name} failed ({e}), trying next model...")
            time.sleep(2)

    raise last_error


def send_discord_alert(issue: dict, amount: float, stars: int, eval_data: BountyEvaluation):
    payload = {
        "embeds": [
            {
                "title": f"💰 ${amount:.0f} — {issue['title']}",
                "url": issue["html_url"],
                "color": 3066993,  # Green
                "description": eval_data.summary,
                "fields": [
                    {"name": "Tech Stack", "value": eval_data.tech_stack, "inline": True},
                    {"name": "Repo Stars", "value": str(stars), "inline": True},
                    {"name": "Comments", "value": str(issue["comments"]), "inline": True},
                ],
            }
        ]
    }
    requests.post(DISCORD_WEBHOOK_URL, json=payload, timeout=10).raise_for_status()


def main():
    seen = load_seen()
    search_url = "https://api.github.com/search/issues"
    issues_by_url = {}

    for query in SEARCH_QUERIES:
        res = requests.get(
            search_url,
            headers=GH_HEADERS,
            params={"q": query, "sort": "updated", "order": "desc", "per_page": 50},
            timeout=15,
        )
        res.raise_for_status()
        for item in res.json().get("items", []):
            issues_by_url[item["html_url"]] = item

    print(f"Found {len(issues_by_url)} unique issues across queries.")

    for issue_url, issue in issues_by_url.items():
        if issue_url in seen:
            continue

        # Hard filter 1: Skip already assigned issues
        if issue.get("assignee") or issue.get("assignees"):
            seen.add(issue_url)
            continue

        # Hard filter 2: Check repo stars to drop personal forks
        repo_res = requests.get(issue["repository_url"], headers=GH_HEADERS, timeout=15)
        if repo_res.status_code != 200:
            continue
        stars = repo_res.json().get("stargazers_count", 0)
        if stars < MIN_REPO_STARS:
            seen.add(issue_url)
            continue

        # Fetch comments
        comments_res = requests.get(issue["comments_url"], headers=GH_HEADERS, timeout=15)
        if comments_res.status_code != 200:
            continue
        comments = comments_res.json()

        # Hard filter 3: Minimum payout
        amount = extract_bounty_amount(issue, comments)
        if amount < MIN_BOUNTY_USD:
            seen.add(issue_url)
            continue

        # Hard filter 4: Too many people already claiming (BountyHub or Algora)
        claim_count = sum(
            1
            for c in comments
            if "@bountyhub" in c["body"].lower() or "/attempt" in c["body"].lower()
        )
        if claim_count > MAX_EXISTING_CLAIMS:
            seen.add(issue_url)
            continue

        # Soft filter: Gemini triage
        print(f"[EVALUATING] {issue_url} (${amount:.0f}, {stars} stars, {claim_count} claims)")
        try:
            evaluation = evaluate_with_gemini(issue, comments, amount)
            print(
                f"  -> viable={evaluation.viable}, funded={evaluation.is_funded}, "
                f"available={evaluation.is_available}"
            )
            if evaluation.viable and evaluation.is_funded and evaluation.is_available:
                send_discord_alert(issue, amount, stars, evaluation)
                print("  -> Sent to Discord!")
        except Exception as e:
            print(f"Error evaluating {issue_url}: {e}")
            continue

        seen.add(issue_url)

    save_seen(seen)


if __name__ == "__main__":
    main()