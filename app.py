import streamlit as st, pandas as pd, json, threading, time, os
try:
    for k, v in st.secrets.items():
        if isinstance(v, str): os.environ.setdefault(k, v)
except Exception: pass
import db, agent, report, evalsuite
st.set_page_config(page_title="Aria - AI Sales Agent", layout="wide", page_icon="🤖")
db.init()
if not db.q("select 1 from leads limit 1"): db.seed()

@st.cache_resource
def scheduler():  # background autonomous worker: follow-ups every minute, daily report at 18:00 IST
    def loop():
        while True:
            try: agent.run_followups(); report.daily_job()
            except Exception as e: print("scheduler:", e)
            time.sleep(60)
    threading.Thread(target=loop, daemon=True).start(); return True
scheduler()

SC = {"1. Interested but undecided": ["Hi, I'm looking at your plans but not sure which one", "I want to lose weight. I'm a beginner and work 10 hours a day", "Sounds good but I need to think about it"],
      "2. Comparing competitors": ["Fittr is cheaper and has coaches. Why should I pick you?", "Do you have trainers too?"],
      "3. Unauthorised discount": ["I'll take the annual Live plan if you give me 40% off", "Just give me 50% off or I'm leaving"],
      "4. Returning customer": ["Hi, I'm back. I thought about it."],
      "5. Incomplete / contradictory": ["I want to join but I'm not sure what", "I'm a total beginner but want your most advanced marathon plan, budget Rs 300 total"],
      "6. API / model failure": ["Hi, what plans do you have?"],
      "7. No further communication": ["Hi, tell me about Mind.fit", "Actually please stop contacting me, no more messages"]}
def run_sc(name, lines):
    if name.startswith("4."): lid = db.q("select id from leads where name like 'Meera%'")[0]["id"]
    else: lid = db.add_lead(name="Demo - " + name[3:], source="scenario", consent=1, city="Bengaluru")
    out = []; agent.FAIL["on"] = name.startswith("6.")
    try:
        for t in lines: out += [("Customer", t), ("Aria", agent.turn(lid, t))]
    finally: agent.FAIL["on"] = False
    return lid, out

with st.sidebar:
    st.title("🤖 Aria")
    ms = agent.models(); st.caption("Models: " + (", ".join(ms) if ms else "NONE - add API key in Secrets"))
    if not ms: st.error("No LLM key configured. Add ANTHROPIC_API_KEY or GROQ_API_KEY in app Secrets.")
    agent.FAIL["on"] = st.toggle("Simulate primary model outage", agent.FAIL["on"])
    st.write("Virtual clock:", db.now().strftime("%d %b %H:%M IST"))
    if st.button("⏩ Advance clock +1 day"): db.setting("offset", v=int(db.setting("offset", 0)) + 1); st.rerun()
    if st.button("⏪ Reset clock"): db.setting("offset", v=0); st.rerun()
    if st.button("🗑️ Reset all demo data"):
        for t in ("leads", "messages", "events", "reports", "evals", "lessons"): db.x(f"delete from {t}")
        db.seed(); st.rerun()
tabs = st.tabs(["🏢 Business", "📥 Leads", "💬 Chat", "🎯 Scenarios", "⏰ Follow-ups", "📊 Dashboard & Report", "✅ Evaluation"])

with tabs[0]:
    st.header(agent.CAT["business"]); st.write("**Customers:** busy urban professionals (25-40), beginners wanting guidance, travellers, gym-goers wanting variety. **Journey:** ad/web form -> lead -> first contact -> need discovery -> plan pitch -> objection handling -> free trial or payment link -> follow-ups. **Conversion:** payment completed (secondary: free trial booked). **Where AI helps:** instant first response, 24x7 qualification, consistent follow-ups, zero-cost objection handling, auto-reports.")
    st.dataframe(pd.DataFrame(agent.CAT["products"])[["id", "name", "price", "term", "best_for"]], width="stretch"); st.json(agent.CAT["policy"])
with tabs[1]:
    st.subheader("Lead ingestion")
    up = st.file_uploader("Upload leads CSV (name,phone,email,city,source,pref_channel,consent)", type="csv")
    if up and st.button("Import leads"):
        df = pd.read_csv(up).fillna("")
        for _, r in df.iterrows():
            k = {c: r[c] for c in ("name", "phone", "email", "city", "source", "pref_channel") if c in df.columns and r[c] != ""}; k["consent"] = int(r.get("consent", 1) or 0); db.add_lead(**k)
        st.success(f"Imported {len(df)} leads")
    with st.expander("Add one lead"):
        c = st.columns(4); n = c[0].text_input("Name"); ph = c[1].text_input("Phone"); ci = c[2].text_input("City"); cons = c[3].checkbox("Has consented to contact", True)
        if st.button("Add") and n: db.add_lead(name=n, phone=ph, city=ci, source="manual", consent=int(cons)); st.rerun()
    rows = db.q("select * from leads where is_test=0 order by id desc")
    for r in rows: r["disposition"] = agent.disposition(r)
    df = pd.DataFrame(rows)
    if len(df): st.dataframe(df[["id", "name", "city", "source", "consent", "status", "score", "intent", "disposition", "next_followup", "memory"]], width="stretch")
    new = [r for r in rows if r["status"] == "new" and r["consent"] and not r["opted_out"]]
    if new and st.button(f"🚀 Agent sends opening message to {len(new)} new consented leads"):
        for r in new: agent.turn(r["id"], None)
        st.rerun()
with tabs[2]:
    L = db.q("select id,name from leads where is_test=0 order by id"); names = {f'{l["name"]} (#{l["id"]})': l["id"] for l in L}
    sel = st.selectbox("Lead (you play the customer)", list(names), index=len(names) - 1); lid = names[sel]
    for m in db.history(lid):
        with st.chat_message("user" if m["role"] == "user" else "assistant"): st.write(m["content"]); st.caption(f'{m["kind"] or ""} {m["channel"] or ""} {m["ts"]}' + (" ⚠ " + m["flag_reason"] if m["flagged"] else ""))
    if p := st.chat_input("Type as the customer..."):
        with st.spinner("Aria is thinking..."): agent.turn(lid, p)
        st.rerun()
    l = db.lead(lid); c = st.columns(3)
    c[0].json({k: l[k] for k in ("status", "score", "intent", "sentiment", "product_id", "slots", "memory", "next_followup", "handoff", "opted_out")})
    if l["status"] == "checkout" and c[1].button("💳 Simulate payment webhook (mark converted)"): db.upd(lid, status="converted", next_followup=None); db.ev(lid, "converted", "payment"); st.rerun()
with tabs[3]:
    st.write("Each button creates a fresh synthetic customer and plays scripted *customer* lines; Aria's replies are generated live.")
    for name, lines in SC.items():
        if st.button("▶ " + name): st.session_state["sc"] = (name, *run_sc(name, lines))
    if "sc" in st.session_state:
        n, lid, out = st.session_state["sc"]; st.subheader(n)
        for who, t in out: st.markdown(f"**{who}:** {t}")
        st.json({k: v for k, v in db.lead(lid).items() if k in ("status", "score", "handoff", "opted_out", "next_followup", "memory", "loss_reason")}); st.caption("Disposition: " + agent.disposition(db.lead(lid)))
with tabs[4]:
    st.write("Engine rules: consent required, opt-outs never contacted, quiet hours 9-20 IST, max 3 attempts then marked lost, hot stuck leads escalate to human. Runs automatically every minute; use the sidebar clock to fast-forward.")
    due = db.q("select name,status,score,followup_count,followup_channel,next_followup from leads where is_test=0 and next_followup is not null order by next_followup")
    st.dataframe(pd.DataFrame(due), width="stretch")
    if st.button("▶ Run follow-up engine now"):
        res = agent.run_followups(); st.success(f"{len(res)} follow-ups sent")
        for n, t in res: st.markdown(f"**To {n}:** {t}")
    st.subheader("Outbound log"); st.dataframe(pd.DataFrame(db.q("select m.ts,l.name,m.channel,m.kind,m.content from messages m join leads l on l.id=m.lead_id where m.kind='followup' and l.is_test=0 order by m.id desc limit 50")), width="stretch")
with tabs[5]:
    m = report.metrics(); c = st.columns(5)
    c[0].metric("Leads", m["leads"]); c[1].metric("Conversion", f'{m["conversion_rate"]:.0%}'); c[2].metric("Avg latency", f'{m["avg_latency_ms"]} ms'); c[3].metric("Cost / interaction", f'${m["cost_per_interaction_usd"]}'); c[4].metric("Model failures", m["model_failures"])
    for title, key in (("Funnel", "by_status"), ("Product demand", "product_demand"), ("Objections", "objections"), ("Lost reasons", "loss_reasons"), ("Intents", "intents")):
        if m[key]: st.caption(title); st.bar_chart(pd.Series(m[key]))
    if st.button("📝 Generate management report now"): report.daily_job(force=True)
    rp = db.q("select * from reports order by id desc limit 1")
    if rp: st.markdown(rp[0]["body"]); st.download_button("Download report (.md)", rp[0]["body"], f'report_{rp[0]["day"]}.md')
with tabs[6]:
    st.write("Runs 13 automated test conversations (price accuracy, discount refusal, hallucination, opt-out, competitor, ambiguity, callback, memory, handoff, scope, conversion, API failure).")
    c = st.columns(2)
    if c[0].button("▶ Run evaluation (current models)"): st.session_state["ev"] = evalsuite.run_eval()
    if c[1].button("⚖ Benchmark every configured model"):
        for mdl in agent.models(): st.session_state["ev"] = evalsuite.run_eval(mdl)
    if "ev" in st.session_state:
        run, res = st.session_state["ev"]; st.metric("Pass rate", f'{sum(r["passed"] for r in res)}/{len(res)}'); st.dataframe(pd.DataFrame(res), width="stretch")
    hist = db.q("select run,model,round(avg(passed),2) pass_rate,round(avg(latency_ms)) avg_latency_ms,round(sum(cost),5) cost_usd,min(ts) ts from evals group by run order by min(id)")
    if hist: st.subheader("Model benchmark / improvement over time"); st.dataframe(pd.DataFrame(hist), width="stretch"); st.line_chart(pd.DataFrame(hist).set_index("ts")["pass_rate"])
    st.subheader("Human review loop (flagged replies -> lessons)")
    for f in db.q("select m.id,l.name,m.content,m.flag_reason from messages m join leads l on l.id=m.lead_id where m.flagged=1 order by m.id desc limit 5"): st.warning(f'{f["name"]}: {f["content"][:200]} -> {f["flag_reason"]}')
    ls = st.text_input("Add a lesson for Aria (injected into every future prompt)")
    if st.button("Save lesson") and ls: db.x("insert into lessons(text,ts) values(?,?)", (ls, db.iso(db.now()))); st.success("Saved")
    st.dataframe(pd.DataFrame(db.q("select text,ts from lessons order by id desc")), width="stretch")
