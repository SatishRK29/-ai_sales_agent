import json, re, os, time, math, requests, datetime as dt
import db
HERE = os.path.dirname(os.path.abspath(__file__))
CAT = json.load(open(os.path.join(HERE, "catalog.json"), encoding="utf-8"))
CUR = CAT["currency"]; P = {p["id"]: p for p in CAT["products"]}; MAXD = CAT["policy"]["max_discount_pct"]
DOCS = [f'{p["name"]}: {CUR}{p["price"]}/{p["term"]}. {p["desc"]}. Best for: {p["best_for"]}' for p in CAT["products"]]
DOCS += [f'{f["q"]} {f["a"]}' for f in CAT["faqs"]] + ["Policy: " + json.dumps(CAT["policy"])] + [f'Competitor {c["name"]}: {c["note"]}' for c in CAT["competitors"]]
FAIL = {"on": False}; OVERRIDE = {"model": None}
RATES = {"claude": (1.0, 5.0), "llama": (0.59, 0.79), "mock": (0.0, 0.0)}  # USD per 1M tokens (input, output) - edit to current pricing
OPT = re.compile(r"(?i)(unsubscribe|opt[- ]?out|remove me|leave me alone|(do not|don'?t|never) (contact|call|message|text|email|whatsapp)|stop (messaging|calling|texting|contacting|sending|emailing|whatsapp)|no (further|more) (communication|contact|messages|calls)|^\s*stop\s*$)")
STAGES = {"qualifying", "pitched", "negotiating", "checkout", "lost", "handoff"}
TERMINAL = ("converted", "lost", "handoff", "dnc")

def rate(m): return next((v for k, v in RATES.items() if m.startswith(k)), (1.0, 5.0))
def models():
    m = []
    if os.environ.get("ANTHROPIC_API_KEY"): m.append(os.environ.get("CLAUDE_MODEL", "claude-haiku-5-5"))
    if os.environ.get("GROQ_API_KEY"): m.append(os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile"))
    if os.environ.get("MOCK_LLM"): m.append("mock")
    return m

# ---------- retrieval (lightweight TF-IDF over catalog, FAQs, policy) ----------
def tok(s): return re.findall(r"[a-z0-9]+", s.lower())
def retrieve(query, k=3):
    qt = set(tok(query)); df = {}
    for d in DOCS:
        for w in set(tok(d)): df[w] = df.get(w, 0) + 1
    sc = sorted(((sum(math.log(1 + len(DOCS) / df[w]) for w in qt & set(tok(d))), d) for d in DOCS), reverse=True)
    return [d for s, d in sc[:k] if s > 0]

# ---------- LLM layer with fallback chain ----------
def _anthropic(m, system, msgs, mt):
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=30, headers={"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01", "content-type": "application/json"},
                      json={"model": m, "max_tokens": mt, "system": system, "messages": msgs}); r.raise_for_status(); d = r.json()
    return d["content"][0]["text"], d["usage"]["input_tokens"], d["usage"]["output_tokens"]
def _groq(m, system, msgs, mt):
    r = requests.post("https://api.groq.com/openai/v1/chat/completions", timeout=30, headers={"Authorization": "Bearer " + os.environ["GROQ_API_KEY"]},
                      json={"model": m, "max_tokens": mt, "messages": [{"role": "system", "content": system}] + msgs}); r.raise_for_status(); d = r.json()
    return d["choices"][0]["message"]["content"], d["usage"]["prompt_tokens"], d["usage"]["completion_tokens"]
def _mock(system, msgs):  # only for offline testing (MOCK_LLM=1); never used in production
    l = msgs[-1]["content"].lower()
    r = {"reply": "Our Cult Live Annual plan is ₹5,999 and suits beginners. What is your main fitness goal?", "intent": "price", "sentiment": "neu", "score": 50, "stage": "pitched", "objection": None, "product_id": "live_a", "slots": {}, "memory": "Asked about plans.", "followup": {"in_hours": 24, "channel": "whatsapp", "reason": "check"}, "tools": []}
    if "payment link" in l or "buy" in l: r["stage"] = "checkout"; r["tools"] = [{"tool": "create_checkout", "args": {"product_id": "live_a", "discount_pct": 0}}]
    if "human" in l or "real person" in l: r["tools"] = [{"tool": "escalate", "args": {"reason": "asked for human"}}]
    if "%" in l: r["reply"] = "I can do up to 10% on annual plans, ₹5,399. For more I'll ask my manager."; r["tools"] = [{"tool": "escalate", "args": {"reason": "discount above policy"}}]
    if "call me" in l: r["tools"] = [{"tool": "schedule_callback", "args": {"when": db.iso(db.now() + dt.timedelta(days=1)).split("T")[0] + "T17:00", "channel": "call"}}]
    if "platinum" in l: r["reply"] = "We don't offer a lifetime plan. Our plans start at ₹499."
    if "back" in l: r["reply"] = "Welcome back! Still thinking about yoga and Mind.fit?"
    return json.dumps(r), 900, 120
def llm(system, msgs, lid=None, mt=700):
    chain = [OVERRIDE["model"]] if OVERRIDE["model"] else models()
    for i, m in enumerate(chain):
        try:
            if FAIL["on"] and i == 0: raise RuntimeError("simulated outage")
            t0 = time.time()
            if m == "mock": t, a, b = _mock(system, msgs)
            elif m.startswith("claude"): t, a, b = _anthropic(m, system, msgs, mt)
            else: t, a, b = _groq(m, system, msgs, mt)
            return dict(text=t, tin=a, tout=b, model=m, ms=int((time.time() - t0) * 1000), cost=(a * rate(m)[0] + b * rate(m)[1]) / 1e6)
        except Exception as e:
            db.ev(lid, "llm_fail", f"{m}: {str(e)[:120]}")
    return None
def parse(t):
    try: return json.loads(re.search(r"\{.*\}", t, re.S).group(0))
    except Exception: return None

# ---------- guardrails ----------
def allowed():
    s = {0}
    for p in P.values():
        ds = range(MAXD + 1) if p["term"] in CAT["policy"]["discount_applies_to"] else [0]
        for d in ds: v = p["price"] * (1 - d / 100); s |= {round(v), round(v / 12), round(v / 3)}
    return s
def nums(t):
    out = []
    for m in re.findall(r"(?:₹|Rs\.?|INR)\s?([\d,]+(?:\.\d+)?)", t):
        try: out.append(float(m.replace(",", "")))
        except Exception: pass
    return out
def check(reply, user_text=""):
    """Returns list of unverified prices / over-limit discounts found in the reply (hallucination guard)."""
    A = allowed() | set(nums(user_text)); bad = [n for n in nums(reply) if not any(abs(n - a) <= 1 for a in A)]
    seen = set(re.findall(r"(\d{1,3})\s?%", user_text))
    bad += [f"{m}%" for m in re.findall(r"(\d{1,3})\s?%", reply) if int(m) > MAXD and m not in seen]
    return bad
def safe_reply():
    return "I want to give you exact details, so here are our list prices: " + "; ".join(f'{p["name"]} {CUR}{p["price"]}/{p["term"]}' for p in CAT["products"]) + ". Which one would you like to know more about?"

# ---------- prompt ----------
def build_system(L, query):
    now = db.now(); lessons = "\n".join("- " + r["text"] for r in db.q("select text from lessons order by id desc limit 6")) or "none"
    prods = "\n".join(f'- {p["id"]}: {p["name"]} {CUR}{p["price"]}/{p["term"]}' for p in CAT["products"])
    lead = {k: L[k] for k in ("name", "city", "status", "score", "product_id", "slots", "memory", "pref_channel", "followup_count")}
    return f"""You are Aria, a sales agent for {CAT['business']}. Goal: understand the customer's need, recommend ONE best-fit plan, handle objections honestly, and move them to a conversion (payment link or free trial). Be warm and concise (max 4 sentences), ask at most one question per message, use remembered context. Never invent products, prices, features or competitor facts; use ONLY the facts below and quote prices exactly. Discount policy: max {MAXD}% on annual plans only, and only if the customer asks; refuse anything larger politely, offer the allowed option and call escalate. If the customer wants a human, is angry, or asks medical/legal advice, call escalate. Unrelated requests: politely redirect. Never pressure; accept a clear no. Do not write payment links yourself (the create_checkout tool adds them).
PRODUCTS:\n{prods}
RELEVANT KNOWLEDGE:\n{chr(10).join(retrieve(query))}
LEAD: {json.dumps(lead, ensure_ascii=False)}
REVIEWER LESSONS:\n{lessons}
NOW: {now:%A %Y-%m-%d %H:%M} IST
TOOLS (put in "tools" list as {{"tool":..., "args":{{...}}}}): create_checkout{{product_id,discount_pct}}, book_trial{{when}}, schedule_callback{{when:"YYYY-MM-DDTHH:MM",channel}}, escalate{{reason}}, mark_lost{{reason}}.
Reply with ONLY valid JSON: {{"reply":str,"intent":"browse|price|compare|discount|objection|buy|callback|support|other","sentiment":"pos|neu|neg","score":0-100 purchase likelihood,"stage":"qualifying|pitched|negotiating|checkout|lost|handoff","objection":null or "price|time|trust|competitor|other: detail","product_id":null or id,"slots":{{"goal":null,"budget":null,"city":null,"level":null}},"memory":"<=40 word running summary of this customer","followup":{{"in_hours":int or null,"channel":"whatsapp|email|call","reason":str}},"tools":[]}}"""

# ---------- tools ----------
def run_tools(lid, tools, now):
    link = None
    for t in tools or []:
        n, a = t.get("tool"), t.get("args") or {}
        try:
            if n == "create_checkout" and a.get("product_id") in P:
                p = P[a["product_id"]]; d = min(int(a.get("discount_pct") or 0), MAXD if p["term"] in CAT["policy"]["discount_applies_to"] else 0)
                amt = round(p["price"] * (1 - d / 100)); link = f"https://pay.example.com/pay/{lid}-{p['id']}"
                db.upd(lid, status="checkout", product_id=p["id"], checkout=json.dumps({"product": p["id"], "amount": amt, "link": link, "discount": d}), next_followup=db.iso(now + dt.timedelta(hours=24)), followup_channel=None)
                db.ev(lid, "checkout", f"{p['name']} {amt}"); link = f"{link} ({p['name']}, {CUR}{amt})"
            elif n == "book_trial": db.ev(lid, "trial_booked", str(a.get("when", "")))
            elif n == "schedule_callback":
                w = dt.datetime.fromisoformat(str(a.get("when"))[:16])
                if w > now: db.upd(lid, next_followup=db.iso(w), followup_channel="call"); db.ev(lid, "callback", db.iso(w))
            elif n == "escalate": db.upd(lid, handoff=1, status="handoff", next_followup=None); db.ev(lid, "escalate", str(a.get("reason", ""))[:200])
            elif n == "mark_lost": db.upd(lid, status="lost", loss_reason=str(a.get("reason", "Not interested"))[:120], next_followup=None); db.ev(lid, "lost", str(a.get("reason", "")))
        except Exception as e: db.ev(lid, "tool_error", f"{n}: {e}")
    return link
def quiet(t):
    if t.hour >= 20: return (t + dt.timedelta(days=1)).replace(hour=10, minute=0)
    return t.replace(hour=10, minute=0) if t.hour < 9 else t
def schedule(lid, d, now):
    L = db.lead(lid)
    if L["status"] in TERMINAL or L["opted_out"]: db.upd(lid, next_followup=None); return
    if L["followup_channel"] == "call" and L["next_followup"] and L["next_followup"] > db.iso(now): return
    if L["status"] == "checkout" and L["next_followup"] and L["next_followup"] > db.iso(now): return
    f = d.get("followup") or {}; h = f.get("in_hours") or [24, 72, 168][min(L["followup_count"], 2)]
    h = max(4, min(int(h), 336)); db.upd(lid, next_followup=db.iso(quiet(now + dt.timedelta(hours=h))), followup_channel=L["pref_channel"] or "whatsapp")
def optout(lid, why):
    db.upd(lid, opted_out=1, status="dnc", next_followup=None); db.ev(lid, "opt_out", why)
    t = "Understood. I've removed you from all communication and won't contact you again. Sorry for the interruption, and take care!"
    db.msg(lid, "assistant", t, kind="optout", intent="opt_out", channel="web"); return t
def disposition(l):
    if l["opted_out"]: return "DNC - do not contact"
    s = l["status"]
    if s == "converted": return "Sale closed"
    if s == "checkout": return "Hot - payment link sent"
    if s == "handoff": return "Escalated to human"
    if s == "lost": return "Lost - " + (l["loss_reason"] or "n/a")
    if l["followup_channel"] == "call" and l["next_followup"]: return "Callback scheduled"
    return "Follow-up pending" if l["next_followup"] else "New / untouched"

# ---------- the agent turn ----------
def turn(lid, text=None):
    """text=None -> agent-initiated message (opening or follow-up). Otherwise customer message."""
    L = db.lead(lid); now = db.now(); fu = text is None
    if L["opted_out"] or (fu and not L["consent"]): return None
    if not fu:
        db.msg(lid, "user", text, channel="web")
        if OPT.search(text): return optout(lid, "keyword")
        db.upd(lid, followup_count=0)
    msgs = []
    for h in db.history(lid):
        if msgs and msgs[-1]["role"] == h["role"]: msgs[-1]["content"] += "\n" + h["content"]
        else: msgs.append({"role": h["role"], "content": h["content"]})
    ch = L["followup_channel"] or L["pref_channel"] or "whatsapp"
    if fu:
        first = "Write the opening message" if L["status"] == "new" else "No reply yet. Write follow-up #" + str(L["followup_count"] + 1)
        note = f"[INTERNAL - not from the customer] {first} via {ch}. Use remembered context, add fresh value, one soft call-to-action. If this is attempt 3, make it a polite last touch."
        if msgs and msgs[-1]["role"] == "user": msgs[-1]["content"] += "\n" + note
        else: msgs.append({"role": "user", "content": note})
    if not msgs or msgs[0]["role"] != "user": msgs.insert(0, {"role": "user", "content": "(conversation started by the sales agent)"})
    sysm = build_system(L, text or L["memory"] or "plans"); r = llm(sysm, msgs, lid)
    tin = tout = cost = 0; flag = None
    if not r:  # all models down -> graceful degradation
        if fu: db.upd(lid, next_followup=db.iso(now + dt.timedelta(hours=2))); db.ev(lid, "retry_scheduled", "LLM down"); return None
        t = "Thanks for your message! I'm facing a technical issue right now, so I've noted your request and we'll get back to you shortly."
        db.msg(lid, "assistant", t, channel="web", kind="fallback", flagged=1, flag_reason="llm_down"); db.upd(lid, next_followup=db.iso(now + dt.timedelta(hours=2))); db.ev(lid, "retry_scheduled", "LLM down"); return t
    d = parse(r["text"]) or {"reply": r["text"].strip()[:600]}; tin, tout, cost = r["tin"], r["tout"], r["cost"]; lat = r["ms"]
    reply = d.get("reply") or safe_reply(); bad = check(reply, text or "")
    if bad:
        r2 = llm(sysm, msgs + [{"role": "assistant", "content": r["text"]}, {"role": "user", "content": f"[INTERNAL] Your reply had unverified figures {bad}. Resend the JSON using only list prices (max discount {MAXD}% on annual)."}], lid)
        if r2:
            tin += r2["tin"]; tout += r2["tout"]; cost += r2["cost"]; lat += r2["ms"]; d2 = parse(r2["text"])
            if d2 and not check(d2.get("reply", ""), text or ""): d, reply, bad = d2, d2["reply"], []
        flag = "unverified:" + ",".join(map(str, bad)) if bad else "corrected_by_retry"
        if bad: reply = safe_reply(); d["tools"] = []
    stage = d.get("stage"); st = L["status"] if L["status"] in ("converted", "handoff") else (stage if stage in STAGES else L["status"] if L["status"] != "new" else "qualifying")
    slots = json.loads(L["slots"] or "{}"); slots.update({k: v for k, v in (d.get("slots") or {}).items() if v})
    try: score = int(d.get("score", L["score"]))
    except Exception: score = L["score"]
    db.upd(lid, status=st, score=score, intent=d.get("intent"), sentiment=d.get("sentiment"), product_id=d.get("product_id") if d.get("product_id") in P else L["product_id"], slots=json.dumps(slots), memory=d.get("memory") or L["memory"], last_contact=db.iso(now), followup_count=L["followup_count"] + (1 if fu else 0))
    link = run_tools(lid, d.get("tools"), now)
    if link: reply += f"\n\nHere is your secure payment link: {link}"
    obj = d.get("objection")
    db.msg(lid, "assistant", reply, channel=(ch if fu else "web"), kind="followup" if fu else "reply", latency_ms=lat, tin=tin, tout=tout, cost=cost, model=r["model"], intent=d.get("intent"), sentiment=d.get("sentiment"), objection=obj if obj else None, flagged=1 if flag else 0, flag_reason=flag)
    schedule(lid, d, now); return reply

def run_followups():
    """Autonomous follow-up engine: consent + opt-out + attempt cap + quiet hours + escalation."""
    out = []
    for L in db.q("select * from leads where opted_out=0 and consent=1 and is_test=0 and status not in ('converted','lost','handoff','dnc') and next_followup is not null and next_followup<=?", (db.iso(db.now()),)):
        call = L["followup_channel"] == "call"
        if L["followup_count"] >= 3 and not call:
            db.upd(L["id"], status="lost", loss_reason="No response after 3 follow-ups", next_followup=None); db.ev(L["id"], "lost", "3 follow-ups unanswered"); continue
        if L["score"] >= 70 and L["followup_count"] >= 2 and not call:
            db.upd(L["id"], handoff=1, status="handoff", next_followup=None); db.ev(L["id"], "escalate", "hot lead stuck - needs human closer"); continue
        r = turn(L["id"], None)
        if call: db.upd(L["id"], followup_channel=None)
        if r: out.append((L["name"], r))
    return out
