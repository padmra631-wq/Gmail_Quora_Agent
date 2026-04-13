# ============================================================
# gmail-agent/agent.py
# Persistent Gmail agent — searches for Quora emails daily
# and emails you a summary using the Anthropic API.
#
# SETUP:
#   1. pip install anthropic google-auth google-auth-oauthlib
#               google-api-python-client schedule python-dotenv
#   2. Copy .env.example to .env and fill in your values
#   3. Run get_token.py once to get your Gmail refresh token
#   4. python agent.py
# ============================================================

import os
import schedule
import time
import smtplib
import logging
import base64
from datetime import datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import anthropic
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)


# ── 1. Build authenticated Gmail service ─────────────────────
def get_gmail_service():
    creds = Credentials(
        token=None,
        refresh_token=os.environ["GMAIL_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["GMAIL_CLIENT_ID"],
        client_secret=os.environ["GMAIL_CLIENT_SECRET"],
        scopes=[
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/gmail.send",
        ],
    )
    # Auto-refresh the access token if expired
    if creds.expired or not creds.valid:
        creds.refresh(Request())

    return build("gmail", "v1", credentials=creds)


# ── 2. Fetch Quora emails from the last 24 hours ─────────────
def fetch_quora_emails(service):
    since = datetime.now() - timedelta(days=1)
    since_unix = int(since.timestamp())
    query = f"from:quora after:{since_unix}"

    result = service.users().messages().list(
        userId="me", q=query, maxResults=20
    ).execute()

    messages = result.get("messages", [])
    if not messages:
        return []

    emails = []
    for msg in messages:
        detail = service.users().messages().get(
            userId="me",
            id=msg["id"],
            format="metadata",
            metadataHeaders=["Subject", "From", "Date"],
        ).execute()

        headers = {h["name"]: h["value"] for h in detail["payload"]["headers"]}
        emails.append({
            "subject": headers.get("Subject", "(no subject)"),
            "from":    headers.get("From", ""),
            "date":    headers.get("Date", ""),
            "snippet": detail.get("snippet", ""),
        })

    return emails


# ── 3. Summarise with Claude ──────────────────────────────────
def summarise_with_claude(emails):
    if not emails:
        return "No Quora emails received in the last 24 hours."

    email_list = "\n\n".join(
        f"{i+1}. Subject: {e['subject']}\n"
        f"   From: {e['from']}\n"
        f"   Date: {e['date']}\n"
        f"   Preview: {e['snippet']}"
        for i, e in enumerate(emails)
    )

    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=1000,
        messages=[{
            "role": "user",
            "content": (
                "Here are today's Quora digest emails. Please write a short, "
                "friendly daily briefing (3-5 bullet points) summarising the "
                "most interesting topics covered. Skip duplicates and focus on "
                f"variety.\n\n{email_list}"
            ),
        }],
    )

    return next(
        (b.text for b in response.content if b.type == "text"),
        "Could not generate summary."
    )


# ── 4. Send summary email via Gmail SMTP + OAuth ─────────────
def send_summary_email(summary, email_count):
    user  = os.environ["GMAIL_USER"]
    today = datetime.now().strftime("%A, %B %-d")

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Quora digest — {today} ({email_count} emails)"
    msg["From"]    = user
    msg["To"]      = user

    plain = f"Your daily Quora summary\n\n{summary}\n\n---\nSent by your Gmail agent."
    msg.attach(MIMEText(plain, "plain"))

    # Encode and send via Gmail API — no SMTP needed
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    service = get_gmail_service()
    service.users().messages().send(
        userId="me",
        body={"raw": raw}
    ).execute()

# ── 5. Main agent function ────────────────────────────────────
def run_agent():
    log.info("Agent running...")
    try:
        service = get_gmail_service()

        emails = fetch_quora_emails(service)
        log.info(f"Found {len(emails)} Quora email(s)")

        summary = summarise_with_claude(emails)
        log.info("Summary generated")

        send_summary_email(summary, len(emails))
        log.info(f"Summary emailed to {os.environ['GMAIL_USER']}")

    except Exception as e:
        log.error(f"Agent error: {e}")


# ── 6. Scheduler ──────────────────────────────────────────────
if __name__ == "__main__":
    # Run every day at 08:00
    schedule.every().day.at("08:00").do(run_agent)

    log.info("Gmail agent started. Runs daily at 08:00.")
    log.info("Press Ctrl+C to stop.\n")

    # Uncomment to run immediately on startup (useful for testing):
    # run_agent()

    while True:
        schedule.run_pending()
        time.sleep(30)
