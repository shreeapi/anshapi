"""Keyword screen for banned API types. It only flags; an admin decides."""
import re

RULES = {
    "personal data lookup": r"a+dh?aa?r\b|aadhaar|\bpan[ -]?card (lookup|details)|(phone|mobile|number|vehicle|\brc\b|challan)[ -]?(number )?(owner|lookup|to[ -](name|address|info)|details)|owner[ -](details|info|name) (from|by)|truecaller|sim (owner|details)|family (details|members) lookup",
    "fraud tooling": r"\botp[ -]?(bypass|bomb|grab)|sms[ -]?bomb|call[ -]?bomb|carding|\bcvv\b|fake (payment|upi|receipt|id)|phishing|credential stuffing|account checker|captcha bypass",
    "spam": r"bulk (unsolicited|sms without)|mass (dm|mailer)|email bomb|spam(ming)? (tool|bot|api)",
    "pirated content": r"torrent|pirat|cracked|free (netflix|prime|hotstar)|(movie|ott) (download|leak)|serial key|keygen",
}


def screen(*texts: str) -> list[str]:
    blob = " ".join(t for t in texts if t).lower().replace("_", " ")
    return [name for name, pattern in RULES.items() if re.search(pattern, blob)]
