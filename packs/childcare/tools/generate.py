"""Make the synthetic child care subsidy data for the demo pack.

Everything here is invented: names, addresses, phone numbers and deposit
accounts (labelled DEMO). The engine never imports this file. Run it again to
rebuild data/ and truth.yaml; the seed keeps the output the same.

Planted anomalies (listed in truth.yaml):
- 3 providers bill for more children per day than their licensed capacity
- 2 children billed by two providers on the same days
- 1 group of 3 providers that share a deposit account, 1 pair that share an address
- 1 provider that keeps billing after it closed
- 1 provider with one week of payments far above its usual level
"""

from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SEED = 20261211
START = date(2026, 6, 1)
DAYS = 90
N_PROVIDERS = 40
N_CHILDREN = 1500
RATE_PER_HOUR = 6.25

OVER_CAP = ["P007", "P013", "P029"]
DOUBLE_BILLED = {"C0101": "P021", "C0202": "P004"}  # child -> second provider that also bills
SHARED_ACCOUNT = ["P031", "P032", "P033"]
SHARED_ADDRESS = ["P036", "P037"]
CLOSED = {"P018": START + timedelta(days=40)}
SPIKE = {"P025": 7}  # provider -> week index with the inflated payment

WORDS_A = ["Little", "Bright", "Happy", "Sunny", "Tiny", "Rainbow", "Busy", "Golden", "Maple", "Willow"]
WORDS_B = ["Acorns", "Steps", "Sprouts", "Stars", "Hands", "Minds", "Bees", "Owls", "Trails", "Garden"]
KINDS = ["Learning Center", "Daycare", "Child Care", "Preschool", "Family Care"]
STREETS = ["Oak", "Pine", "Cedar", "Elm", "Birch", "Lake", "Hill", "River", "Park", "Mill", "Spring", "Grove"]
SUFFIX = ["Street", "Avenue", "Road", "Drive", "Lane"]
FIRST = ["Ava", "Ben", "Cleo", "Dev", "Eli", "Faye", "Gus", "Hana", "Ira", "Juno", "Kai", "Lia", "Milo", "Nia",
         "Owen", "Pia", "Quin", "Rae", "Sol", "Tess", "Uma", "Vic", "Wren", "Xan", "Yara", "Zed"]
OWNER_FIRST = ["Alex", "Blair", "Casey", "Drew", "Emery", "Finley", "Gray", "Harper", "Jordan", "Kendall",
               "Logan", "Morgan", "Noel", "Parker", "Quinn", "Reese", "Sage", "Taylor"]
OWNER_LAST = ["Abbott", "Barlow", "Corwin", "Dunmore", "Ellery", "Fenwick", "Garrow", "Hollis", "Ingram", "Jessop",
              "Kirby", "Lowell", "Marsh", "Norwood", "Oakes", "Penrose", "Quarry", "Rowan", "Stroud", "Tilden"]


def main():
    rng = random.Random(SEED)
    DATA.mkdir(exist_ok=True)
    used_addr = set()

    def address():
        while True:
            a = f"{rng.randint(10, 9899)} {rng.choice(STREETS)} {rng.choice(SUFFIX)}, Demo City"
            if a not in used_addr:
                used_addr.add(a)
                return a

    owners, providers = [], []
    for i in range(1, N_PROVIDERS + 1):
        oid = f"O{i:03d}"
        owners.append({"owner_id": oid, "name": f"{rng.choice(OWNER_FIRST)} {rng.choice(OWNER_LAST)}",
                       "address": address()})
    for i in range(1, N_PROVIDERS + 1):
        pid = f"P{i:03d}"
        providers.append({
            "provider_id": pid,
            "name": f"{rng.choice(WORDS_A)} {rng.choice(WORDS_B)} {rng.choice(KINDS)} {i:02d}",
            "owner_id": f"O{i:03d}",
            "address": address(),
            "phone": f"555-01{i:02d}",
            "capacity": 0,
            "licensed_on": (START - timedelta(days=rng.randint(200, 2000))).isoformat(),
            "closed_on": CLOSED[pid].isoformat() if pid in CLOSED else "",
            "deposit_account": f"DEMO-{rng.randint(10000000, 99999999)}",
        })
    by_id = {p["provider_id"]: p for p in providers}
    shared_acct = by_id[SHARED_ACCOUNT[0]]["deposit_account"]
    for pid in SHARED_ACCOUNT[1:]:
        by_id[pid]["deposit_account"] = shared_acct
    base_addr = by_id[SHARED_ADDRESS[0]]["address"]
    for pid in SHARED_ADDRESS[1:]:
        # same place, written a little differently
        by_id[pid]["address"] = base_addr.replace("Street", "St.").replace("Avenue", "Ave").replace("Road", "Rd")

    children = []
    for i in range(1, N_CHILDREN + 1):
        children.append({"child_id": f"C{i:04d}", "name": f"{rng.choice(FIRST)} {chr(65 + rng.randint(0, 25))}.",
                         "birth_year": rng.randint(2021, 2025)})
    enrolled: dict[str, list[str]] = {p["provider_id"]: [] for p in providers}
    pids = [p["provider_id"] for p in providers]
    for c in children:
        enrolled[rng.choice(pids)].append(c["child_id"])
    for pid in OVER_CAP:  # extra children moved in so the daily count clearly passes capacity
        for pid2 in pids:
            if pid2 in OVER_CAP or len(enrolled[pid]) >= 60:
                continue
            if len(enrolled[pid2]) > 30:
                enrolled[pid].append(enrolled[pid2].pop())
    for p in providers:
        n = len(enrolled[p["provider_id"]])
        if p["provider_id"] in OVER_CAP:
            p["capacity"] = max(12, int(n * 0.45))
        else:
            p["capacity"] = n + rng.randint(5, 15)

    claims, cid = [], 0
    for p in providers:
        pid = p["provider_id"]
        attend = 0.65 if pid not in OVER_CAP else 0.8
        closed = CLOSED.get(pid)
        for d in range(DAYS):
            day = START + timedelta(days=d)
            if day.weekday() >= 5:
                continue
            for child in enrolled[pid]:
                if rng.random() > attend:
                    continue
                hours = rng.choice([4, 6, 8, 8, 9, 10])
                cid += 1
                claims.append({"claim_id": f"CL{cid:06d}", "provider_id": pid, "child_id": child,
                               "service_date": day.isoformat(), "hours": hours,
                               "amount": f"{hours * RATE_PER_HOUR:.2f}"})
        _ = closed  # closed providers keep billing: that is the planted anomaly
    double_days = []
    for child, other in DOUBLE_BILLED.items():
        own = [c for c in claims if c["child_id"] == child]
        for c in own[::3][:8]:
            cid += 1
            claims.append({"claim_id": f"CL{cid:06d}", "provider_id": other, "child_id": child,
                           "service_date": c["service_date"], "hours": c["hours"], "amount": c["amount"]})
            double_days.append(c["service_date"])
    claims.sort(key=lambda c: (c["service_date"], c["provider_id"], c["child_id"]))

    payments, pay_id = [], 0
    weeks = (DAYS + 6) // 7
    sums: dict[tuple, float] = {}
    for c in claims:
        w = (date.fromisoformat(c["service_date"]) - START).days // 7
        sums[(c["provider_id"], w)] = sums.get((c["provider_id"], w), 0.0) + float(c["amount"])
    for p in providers:
        pid = p["provider_id"]
        for w in range(weeks):
            we = START + timedelta(days=7 * w + 6)
            total = sums.get((pid, w), 0.0)
            if total == 0:
                continue
            if SPIKE.get(pid) == w:
                total *= 5
            pay_id += 1
            payments.append({"payment_id": f"PAY{pay_id:05d}", "provider_id": pid,
                             "paid_on": (we + timedelta(days=3)).isoformat(), "amount": f"{total:.2f}",
                             "deposit_account": p["deposit_account"]})

    def write(name, rows):
        with (DATA / name).open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)

    write("owners.csv", owners)
    write("providers.csv", providers)
    write("children.csv", children)
    write("claims.csv", claims)
    write("payments.csv", payments)
    truth = {
        "note": "Planted by tools/generate.py. Everything in this pack is synthetic.",
        "over_capacity": OVER_CAP,
        "double_billed_children": sorted(DOUBLE_BILLED),
        "shared_deposit_account": SHARED_ACCOUNT,
        "shared_address": SHARED_ADDRESS,
        "billing_after_closure": sorted(CLOSED),
        "payment_spike": sorted(SPIKE),
        "counts": {"providers": len(providers), "children": len(children), "claims": len(claims),
                   "payments": len(payments)},
    }
    (ROOT / "truth.yaml").write_text(yaml.safe_dump(truth, sort_keys=False))
    print(f"wrote {len(claims)} claims, {len(payments)} payments for {len(providers)} providers")


if __name__ == "__main__":
    main()
