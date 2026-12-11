"""Build the small Enron-format test mailbox and the recorded model answers.

The people, companies and deals here are invented. Only the file format copies
the CMU Enron release (mailbox/folder/N. files with Message-ID, X-From, ...),
so the real corpus and this fixture go through the same code. Recorded answers
in llm/ stand in for Claude Haiku so tests spend nothing. One recorded answer
carries a quote that is not in its email, so the quote check has something to reject.
"""

from __future__ import annotations

import json
import random
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAILDIR = HERE / "data" / "maildir"
LLM = HERE.parent / "fixtures" / "llm"

PEOPLE = {
    "hale-j": ("Jeffrey Hale", "jeffrey.hale@enron.com"),
    "marsh-d": ("Dana Marsh", "dana.marsh@enron.com"),
    "ortiz-r": ("Ruth Ortiz", "ruth.ortiz@enron.com"),
    "brandt-p": ("Paul Brandt", "paul.brandt@enron.com"),
    "fisk-l": ("Lena Fisk", "lena.fisk@enron.com"),
}
EXTERNAL = ("Nate Cole", "nate.cole@northgatecap.com")
PDT = timezone(timedelta(hours=-7))

STORIES = [
    {
        "id": "s1", "when": "2001-03-05 09:12", "from": "hale-j", "to": ["marsh-d", "brandt-p"],
        "subject": "Condor reporting line",
        "body": "Dana Marsh will report to me on the Condor Partners LP books starting in April.\n"
                "Paul Brandt from legal will review the structure before then.\n\nJeff Hale",
        "llm": {
            "entities": [
                {"ref": "e1", "type": "Person", "name": "Dana Marsh", "quote": "Dana Marsh will report to me"},
                {"ref": "e2", "type": "Person", "name": "Jeff Hale", "quote": "Jeff Hale"},
                {"ref": "e3", "type": "Organization", "name": "Condor Partners LP", "quote": "the Condor Partners LP books"},
                {"ref": "e4", "type": "Person", "name": "Paul Brandt", "quote": "Paul Brandt from legal"},
            ],
            "relationships": [
                {"type": "REPORTS_TO", "from": "e1", "to": "e2", "detail": "",
                 "quote": "Dana Marsh will report to me on the Condor Partners LP books"},
            ],
            "flags": [{"flag": "mentions_offbook_entity", "quote": "the Condor Partners LP books"}],
        },
    },
    {
        "id": "s2", "when": "2001-06-11 14:03", "from": "marsh-d", "to": ["hale-j"],
        "subject": "Kestrel hedges",
        "body": "Jeff,\n\nI'm worried the Condor Partners LP hedges don't cover the losses on Project Kestrel.\n"
                "The way we book these doesn't look right to me.\n\nDana",
        "duplicate_in": "hale-j",
        "llm": {
            "entities": [
                {"ref": "e1", "type": "Organization", "name": "Condor Partners LP", "quote": "the Condor Partners LP hedges"},
                {"ref": "e2", "type": "Deal", "name": "Project Kestrel", "quote": "the losses on Project Kestrel"},
            ],
            "relationships": [
                {"type": "PARTY_TO", "from": "e1", "to": "e2", "detail": "",
                 "quote": "the Condor Partners LP hedges don't cover the losses on Project Kestrel"},
            ],
            "flags": [{"flag": "raises_accounting_concern", "quote": "The way we book these doesn't look right to me."}],
        },
    },
    {
        "id": "s3", "when": "2001-06-11 16:40", "from": "hale-j", "to": ["marsh-d"],
        "subject": "RE: Kestrel hedges",
        "body": "Let's not put this in email. Come by my office tomorrow and we'll take it offline.\n\n"
                "-----Original Message-----\nFrom: Marsh, Dana\nSent: Monday, June 11, 2001 2:03 PM\n"
                "To: Hale, Jeffrey\nSubject: Kestrel hedges\n\nI'm worried the Condor Partners LP hedges don't cover "
                "the losses on Project Kestrel.",
        "llm": {
            "entities": [],
            "relationships": [],
            "flags": [{"flag": "asks_to_take_offline", "quote": "Let's not put this in email."}],
        },
    },
    {
        "id": "s4", "when": "2001-08-21 11:25", "from": "hale-j", "to": [EXTERNAL], "cc": ["ortiz-r"],
        "subject": "Tuesday",
        "body": "Nate,\n\nThanks for meeting with Ruth Ortiz and me in Houston on Tuesday. Northgate Capital's terms "
                "for Project Kestrel work for us. Nate Cole and Ruth Ortiz will sort out the schedule.\n\nJeff",
        "llm": {
            "entities": [
                {"ref": "e1", "type": "Person", "name": "Ruth Ortiz", "quote": "meeting with Ruth Ortiz and me in Houston"},
                {"ref": "e2", "type": "Person", "name": "Nate Cole", "quote": "Nate Cole and Ruth Ortiz will sort out the schedule"},
                {"ref": "e3", "type": "Organization", "name": "Northgate Capital", "quote": "Northgate Capital's terms"},
                {"ref": "e4", "type": "Deal", "name": "Project Kestrel", "quote": "terms for Project Kestrel"},
                {"ref": "e5", "type": "Location", "name": "Houston", "quote": "in Houston on Tuesday"},
            ],
            "relationships": [
                {"type": "MET_WITH", "from": "e1", "to": "e2", "detail": "",
                 "quote": "Thanks for meeting with Ruth Ortiz and me in Houston"},
                {"type": "PARTY_TO", "from": "e3", "to": "e4", "detail": "",
                 "quote": "Northgate Capital's terms for Project Kestrel work for us"},
                {"type": "INVOLVED_IN", "from": "e1", "to": "e4", "detail": "",
                 "quote": "signed the Kestrel term sheet"},
            ],
            "flags": [],
        },
    },
    {
        "id": "s5", "when": "2001-09-13 07:55", "from": "ortiz-r", "to": ["hale-j"],
        "subject": "Midway",
        "body": "If we hold back the Midway capacity until Thursday, the evening price will jump and we sell into it.\n\nRuth",
        "llm": {
            "entities": [],
            "relationships": [],
            "flags": [{"flag": "mentions_market_manipulation",
                       "quote": "If we hold back the Midway capacity until Thursday, the evening price will jump"}],
        },
    },
    {
        "id": "s6", "when": "2001-11-02 18:20", "from": "hale-j", "to": ["fisk-l"],
        "subject": "Binders",
        "body": "Lena Fisk, please clean out the Condor Partners LP binders this week and shred the drafts.\n"
                "Thanks, Jeff Hale",
        "llm": {
            "entities": [
                {"ref": "e1", "type": "Person", "name": "Lena Fisk", "quote": "Lena Fisk, please clean out"},
                {"ref": "e2", "type": "Person", "name": "Jeff Hale", "quote": "Thanks, Jeff Hale"},
                {"ref": "e3", "type": "Organization", "name": "Condor Partners LP", "quote": "the Condor Partners LP binders"},
            ],
            "relationships": [
                {"type": "INSTRUCTED", "from": "e2", "to": "e1", "detail": "",
                 "quote": "please clean out the Condor Partners LP binders this week and shred the drafts"},
            ],
            "flags": [{"flag": "mentions_document_destruction", "quote": "shred the drafts"}],
        },
    },
    {
        "id": "s7", "when": "2001-11-09 10:02", "from": "marsh-d", "to": ["brandt-p"],
        "subject": "Kestrel numbers",
        "body": "Paul,\n\nI raised the Kestrel losses in June. I think the numbers are wrong and someone outside "
                "the company should look at them.\n\nDana Marsh",
        "llm": {
            "entities": [
                {"ref": "e1", "type": "Person", "name": "Dana Marsh", "quote": "Dana Marsh"},
            ],
            "relationships": [],
            "flags": [{"flag": "raises_accounting_concern", "quote": "I think the numbers are wrong"}],
        },
    },
]

ROUTINE_SUBJECTS = ["Lunch Friday", "Desk move", "Updated schedule", "Parking", "Team call", "Holiday rota",
                    "Expense report", "Coffee machine", "Training sign-up", "Printer"]
ROUTINE_BODIES = ["Works for me.", "See you then.", "Thanks, got it.", "Can we move it to 3?", "Sounds good.",
                  "I'll send the file later.", "Noted."]


def _addr(who):
    return who[1] if isinstance(who, tuple) else PEOPLE[who][1]


def _name(who):
    return who[0] if isinstance(who, tuple) else PEOPLE[who][0]


def _write(mailbox: str, folder: str, n: int, msg_id: str, when: datetime, frm, to, cc, subject, body):
    d = MAILDIR / mailbox / folder
    d.mkdir(parents=True, exist_ok=True)
    head = [
        f"Message-ID: <{msg_id}.JavaMail.evans@thyme>",
        f"Date: {when.strftime('%a, %d %b %Y %H:%M:%S -0700')} (PDT)",
        f"From: {_addr(frm)}",
        f"To: {', '.join(_addr(t) for t in to)}",
        f"Subject: {subject}",
    ]
    if cc:
        head.append(f"Cc: {', '.join(_addr(c) for c in cc)}")
    head += [
        "Mime-Version: 1.0",
        "Content-Type: text/plain; charset=us-ascii",
        "Content-Transfer-Encoding: 7bit",
        f"X-From: {_name(frm)}",
        f"X-To: {', '.join(_name(t) for t in to)}",
        f"X-cc: {', '.join(_name(c) for c in cc or [])}",
        "X-bcc: ",
        f"X-Folder: \\{mailbox}\\{folder}",
        f"X-Origin: {mailbox.title()}",
        f"X-FileName: {mailbox}.nsf",
    ]
    (d / f"{n}.").write_text("\n".join(head) + "\n\n" + body + "\n")


def main():
    if MAILDIR.exists():
        shutil.rmtree(MAILDIR)
    if LLM.exists():
        shutil.rmtree(LLM)
    LLM.mkdir(parents=True)
    counters: dict[tuple, int] = {}

    def nxt(mb, folder):
        counters[(mb, folder)] = counters.get((mb, folder), 0) + 1
        return counters[(mb, folder)]

    for s in STORIES:
        when = datetime.strptime(s["when"], "%Y-%m-%d %H:%M").replace(tzinfo=PDT)
        msg = f"9{STORIES.index(s):03d}100"
        _write(s["from"], "sent_items", nxt(s["from"], "sent_items"), msg, when, s["from"], s["to"],
               s.get("cc"), s["subject"], s["body"])
        if s.get("duplicate_in"):  # the same email as the recipient's inbox copy: new Message-ID, same content
            mb = s["duplicate_in"]
            _write(mb, "inbox", nxt(mb, "inbox"), msg + "7", when, s["from"], s["to"], s.get("cc"),
                   s["subject"], s["body"])
        doc_id = f"Email:{msg}.JavaMail.evans@thyme"
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", doc_id) + ".json"
        (LLM / safe).write_text(json.dumps(s["llm"], indent=2))

    rng = random.Random(7)
    enron = list(PEOPLE)
    n = 0
    for month in range(1, 13):
        for _ in range(6):
            a, b = rng.sample(enron, 2)
            when = datetime(2001, month, rng.randint(1, 28), rng.randint(7, 18), rng.choice([0, 15, 30, 45]),
                            tzinfo=PDT)
            n += 1
            _write(a, "sent_items", nxt(a, "sent_items"), f"5{n:05d}", when, a, [b], None,
                   rng.choice(ROUTINE_SUBJECTS), rng.choice(ROUTINE_BODIES))
        # Ruth Ortiz writes to Jeffrey Hale about once a month, then 14 times in October 2001
        k = 14 if month == 10 else 1
        for _ in range(k):
            n += 1
            when = datetime(2001, month, rng.randint(1, 28), rng.randint(7, 18), 5, tzinfo=PDT)
            _write("ortiz-r", "sent_items", nxt("ortiz-r", "sent_items"), f"5{n:05d}", when, "ortiz-r", ["hale-j"],
                   None, rng.choice(ROUTINE_SUBJECTS), rng.choice(ROUTINE_BODIES))
    print(f"wrote {len(STORIES)} story emails, {n} routine emails, {len(STORIES)} recorded answers")


if __name__ == "__main__":
    main()
