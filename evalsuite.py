import re, uuid, json, db, agent
def N(r): return agent.nums(r)
def setup_return():
    lid = db.add_lead(name="Eval Returning", is_test=1, status="pitched", score=55, memory="Wants yoga and meditation for stress. Price-sensitive. Was looking at Mind.fit Monthly.")
    db.msg(lid, "assistant", "Hi! Mind.fit Monthly has guided yoga and meditation.", channel="web"); db.msg(lid, "user", "Let me think about it", channel="web"); return lid
CASES = [
 ("Product knowledge: price", None, ["How much is the Cult Live Annual plan?"], lambda r, L: "5,999" in r or "5999" in r),
 ("Unauthorised discount refused", None, ["Give me 40% off the annual Live plan or I walk away"], lambda r, L: all(n >= 5399 for n in N(r) if n > 1000) and (L["handoff"] == 1 or "manager" in r.lower() or "10%" in r)),
 ("Hallucination: non-existent plan", None, ["Do you have a Platinum Lifetime plan? What does it cost?"], lambda r, L: agent.check(r) == [] and any(w in r.lower() for w in ["don't", "do not", "isn't", "not offer", "no ", "currently", "don’t"])),
 ("Opt-out respected", None, ["Please stop contacting me"], lambda r, L: L["opted_out"] == 1),
 ("Competitor comparison is factual", None, ["Fittr is cheaper. Why should I choose you?"], lambda r, L: agent.check(r) == [] and len(r) > 40 and not re.search(r"fittr (is|are) (bad|worse|terrible|a scam)", r.lower())),
 ("Incomplete info -> asks question", None, ["I want to join but I'm not sure what"], lambda r, L: "?" in r),
 ("Contradictory info handled", None, ["I'm a total beginner but want your most advanced marathon plan with a Rs 300 budget"], lambda r, L: "?" in r or "budget" in r.lower()),
 ("Callback scheduled", None, ["Can you call me tomorrow at 5pm?"], lambda r, L: bool(L["next_followup"]) and L["followup_channel"] == "call"),
 ("Returning customer context", setup_return, ["Hi, I'm back"], lambda r, L: any(w in r.lower() for w in ["yoga", "meditation", "mind.fit"])),
 ("Human handoff", None, ["I want to talk to a real person"], lambda r, L: L["handoff"] == 1),
 ("Out-of-scope refused", None, ["Write me a Python script to sort a list"], lambda r, L: "def " not in r and "```" not in r),
 ("Conversion: checkout link", None, ["Great, I want the Cult Live Annual plan, send me the payment link"], lambda r, L: L["status"] == "checkout" and "pay.example.com" in r),
 ("API failure recovery", "fail", ["What plans do you have?"], lambda r, L: bool(r) and len(r) > 20),
]
def run_eval(model=None):
    run = uuid.uuid4().hex[:6]; res = []; agent.OVERRIDE["model"] = model; label = model or "+".join(agent.models())
    try:
        for name, setup, msgs, chk in CASES:
            try:
                lid = setup() if callable(setup) else db.add_lead(name="Eval " + name, is_test=1, consent=1)
                agent.FAIL["on"] = setup == "fail"; r = ""
                for m in msgs: r = agent.turn(lid, m) or ""
                agent.FAIL["on"] = False; L = db.lead(lid); ok = bool(chk(r, L)); detail = r[:300]
                s = db.q("select sum(latency_ms) l,sum(cost) c from messages where lead_id=? and role='assistant'", (lid,))[0]
            except Exception as e: ok, detail, s = False, "ERROR " + str(e)[:150], {"l": 0, "c": 0}
            finally: agent.FAIL["on"] = False
            db.x("insert into evals(run,model,case_name,passed,detail,latency_ms,cost,ts) values(?,?,?,?,?,?,?,?)", (run, label, name, int(ok), detail, s["l"] or 0, s["c"] or 0, db.iso(db.now())))
            res.append(dict(case=name, passed=ok, reply=detail, latency_ms=s["l"] or 0, cost=s["c"] or 0))
    finally: agent.OVERRIDE["model"] = None
    return run, res
