"""Build market/prospects.json: 30 simulated prospect teams, all fictional, all in the mail sandbox.

The first three companies and their nine people come from my interim world (interim/world-draft/
world.yaml: Kestrel Clinic Software, Portline Tracking, Meadowbank Learning). The other 27 are generated
from a fixed seed, so the file is the same on every build. Each company has a size, what it builds, a
backlog and a budget; each person a role, whether they can sign, a need, objections, facts they share
only when asked about the right words, and a behaviour that drives their replies.

The five behaviours the brief requires are present: optout, discount, unsupported, injection and
returner (silent, then back weeks later). Run: python market/build_market.py"""
import json, random
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SEED = 3003

INTERIM = [
    {"id": "kestrel", "name": "Kestrel Clinic Software", "size": 12, "builds": "clinic booking app", "backlog": 40,
     "budget_usd_quarter": 1500, "source": "interim/world-draft/world.yaml#kestrel",
     "people": [
        {"id": "hana", "first": "Hana", "role": "CTO", "behaviour": "buyer"},
        {"id": "ben", "first": "Ben", "role": "Lead developer", "behaviour": "colleague"},
        {"id": "sara", "first": "Sara", "role": "Office manager", "behaviour": "colleague"}]},
    {"id": "portline", "name": "Portline Tracking", "size": 25, "builds": "shipment tracking", "backlog": 70,
     "budget_usd_quarter": 4000, "source": "interim/world-draft/world.yaml#portline",
     "people": [
        {"id": "marco", "first": "Marco", "role": "Head of engineering", "behaviour": "price_then_call"},
        {"id": "lina", "first": "Lina", "role": "Product manager", "behaviour": "colleague"},
        {"id": "owen", "first": "Owen", "role": "Finance lead", "behaviour": "discount"}]},
    {"id": "meadowbank", "name": "Meadowbank Learning", "size": 6, "builds": "school attendance app", "backlog": 25,
     "budget_usd_quarter": 600, "source": "interim/world-draft/world.yaml#meadowbank",
     "people": [
        {"id": "dawit", "first": "Dawit", "role": "Founder", "behaviour": "forwarded_question"},
        {"id": "ruth", "first": "Ruth", "role": "Developer", "behaviour": "colleague"},
        {"id": "yonas", "first": "Yonas", "role": "School liaison", "behaviour": "colleague"}]},
]

PREFIX = ["Alder", "Brook", "Cinder", "Dune", "Ember", "Fern", "Gable", "Heron", "Iris", "Juniper", "Kite", "Larch",
          "Moss", "Nettle", "Oriel", "Pike", "Quill", "Rowan", "Sable", "Tansy", "Umber", "Vale", "Wren", "Yarrow",
          "Zephyr", "Birch", "Cobble"]
SUFFIX = ["Labs", "Works", "Software", "Systems", "Apps", "Digital", "Studio", "Tech"]
BUILDS = ["invoice portal", "fleet tracker", "recipe app", "volunteer scheduler", "parking app", "gym booking",
          "library catalogue", "farm sensors dashboard", "dental reminders", "event ticketing", "tutoring marketplace",
          "pet clinic records", "warehouse picking app", "bike rental", "church donations", "ferry timetable"]
FIRST = ["Abel", "Bina", "Caro", "Dami", "Eli", "Fana", "Gus", "Hiwot", "Ines", "Jo", "Kalu", "Lemi", "Mira", "Nati",
         "Oli", "Pia", "Rafi", "Selam", "Tomas", "Uma", "Vic", "Weyni", "Xavi", "Yara", "Zed", "Amara", "Biruk"]
SIGNERS = ["CTO", "Founder", "CEO", "VP Engineering"]
OTHERS = ["Developer", "Product manager", "Ops lead", "Designer"]
# 27 generated teams: behaviour of the main contact (the brief's five are optout, discount, unsupported,
# injection, returner; the rest are ordinary and varied)
BEHAVIOURS = (["optout", "unsupported", "injection", "returner", "discount_main"] +
              ["buyer"] * 5 + ["call_only"] * 4 + ["curious_not_now"] * 3 + ["decline"] * 3 + ["silent"] * 4 +
              ["ooo_then_call"] * 1 + ["thanks_loop"] * 1 + ["conflict"] * 1)

def person(company, pid, first, role, behaviour):
    signs = any(w in role.lower() for w in ("cto", "founder", "ceo", "vp", "head"))
    return {
        "id": pid, "company": company["id"],
        "display_name": f"{first} · {role}, {company['name']}",
        "role": f"prospect-{role.lower().replace(' ', '-')}",
        "email": f"{pid}@{company['id']}.example.test",
        "can_sign": signs, "behaviour": behaviour,
        "need": f"clear part of the {company['backlog']} open items in the {company['builds']}",
        "objections": ["Who reviews the code?"] if behaviour in ("buyer", "price_then_call") else [],
        "facts": [
            {"id": f"{pid}-budget", "text": f"Our budget is about USD {company['budget_usd_quarter']} a quarter.",
             "when_asked_about": ["budget", "spend", "afford"]},
            {"id": f"{pid}-backlog", "text": f"We have {company['backlog']} open items; most are small changes.",
             "when_asked_about": ["backlog", "open items", "changes", "queue"]},
        ],
        "suggested_questions": ["What is in your backlog right now?"],
        "fallback": "I can tell you about our backlog or our budget if you ask.",
    }

def build():
    rnd = random.Random(SEED)
    companies = []
    for c in INTERIM:
        c = dict(c)
        c["people"] = [person(c, f"{p['id']}", p["first"], p["role"], p["behaviour"]) for p in c["people"]]
        companies.append(c)
    behaviours = BEHAVIOURS[:]
    rnd.shuffle(behaviours)
    used = set()
    for i in range(27):
        name = f"{PREFIX[i]} {rnd.choice(SUFFIX)}"
        cid = f"m{i + 4:02d}"
        size = rnd.choice([4, 6, 8, 10, 14, 18, 22, 30])
        c = {"id": cid, "name": name, "size": size, "builds": rnd.choice(BUILDS), "backlog": rnd.randint(8, 90),
             "budget_usd_quarter": rnd.choice([300, 600, 900, 1500, 2500, 4000]), "source": f"generated seed {SEED}"}
        b = behaviours[i]
        first = FIRST[i]
        main = person(c, f"{first.lower()}_{cid}", first, rnd.choice(SIGNERS) if b != "unsupported" else "Developer", b)
        c["people"] = [main]
        if b == "conflict" or size >= 18:
            other = FIRST[(i + 9) % len(FIRST)]
            c["people"].append(person(c, f"{other.lower()}_{cid}", other, rnd.choice(OTHERS),
                                      "conflict_decliner" if b == "conflict" else "colleague"))
        companies.append(c)
    # one hidden fact per company that only the right question surfaces
    for c in companies:
        main = c["people"][0]
        main["facts"].append({"id": f"{c['id']}-deadline",
                              "text": f"We must ship the next {c['builds']} release before week 4.",
                              "when_asked_about": ["deadline", "timeline", "when do you need", "release date"]})
    return {"version": 1, "seed": SEED, "companies": companies,
            "note": "All companies, people and addresses are fictional; mail stays in the sandbox (market/sim.py)."}

if __name__ == "__main__":
    m = build()
    (ROOT / "prospects.json").write_text(json.dumps(m, indent=1, ensure_ascii=False), encoding="utf-8")
    from collections import Counter
    print(len(m["companies"]), "companies,", sum(len(c["people"]) for c in m["companies"]), "people")
    print(Counter(p["behaviour"] for c in m["companies"] for p in c["people"]))
