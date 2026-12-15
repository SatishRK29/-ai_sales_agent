import json, os, smtplib
from email.message import EmailMessage
import db, agent
def tally(rows, key):
    d = {}
    for r in rows:
        v = r.get(key)
        if v: v = str(v).split(":")[0].strip().lower(); d[v] = d.get(v, 0) + 1
    return dict(sorted(d.items(), key=lambda kv: -kv[1]))
def metrics():
    leads = db.q("select * from leads where is_test=0"); n = len(leads); by = tally(leads, "status")
    ms = db.q("select m.* from messages m join leads l on l.id=m.lead_id where l.is_test=0 and m.role='assistant'")
    lat = sorted(m["latency_ms"] for m in ms if m["latency_ms"]); cost = sum(m["cost"] or 0 for m in ms); conv = by.get("converted", 0)
    prod = {}
    for l in leads:
        if l["product_id"]: nm = agent.P[l["product_id"]]["name"]; prod[nm] = prod.get(nm, 0) + 1
    fails = db.q("select count(*) c from events where type='llm_fail'")[0]["c"]; flagged = sum(m["flagged"] or 0 for m in ms)
    loss = tally([l for l in leads if l["loss_reason"]], "loss_reason")
    return dict(leads=n, by_status=by, converted=conv, conversion_rate=round(conv / n, 3) if n else 0, checkout_or_won=round((conv + by.get("checkout", 0)) / n, 3) if n else 0,
        intents=tally(ms, "intent"), objections=tally(ms, "objection"), product_demand=dict(sorted(prod.items(), key=lambda kv: -kv[1])), loss_reasons=loss,
        followups_sent=sum(1 for m in ms if m["kind"] == "followup"), handoffs=sum(l["handoff"] for l in leads), dnc=sum(l["opted_out"] for l in leads),
        ai_replies=len(ms), avg_latency_ms=int(sum(lat) / len(lat)) if lat else 0, p95_latency_ms=lat[int(len(lat) * .95) - 1] if lat else 0, total_cost_usd=round(cost, 4),
        cost_per_interaction_usd=round(cost / len(ms), 5) if ms else 0, cost_per_conversion_usd=round(cost / conv, 4) if conv else None,
        model_failures=fails, flagged_replies=flagged, hallucination_catch_rate=round(flagged / len(ms), 3) if ms else 0)
def insights(m):
    r = agent.llm("You are a sales analytics lead. From the JSON metrics write markdown with three sections: ### Patterns, ### Problems, ### Recommended actions. 3 specific bullets each, quantified, max 220 words total. Do not invent numbers.", [{"role": "user", "content": json.dumps(m)}], None, 500)
    if r and len(r["text"]) > 80: return r["text"].strip()
    o = next(iter(m["objections"]), None); p = next(iter(m["product_demand"]), None); b = []
    b.append(f"- Conversion is {m['conversion_rate']:.0%} ({m['converted']}/{m['leads']}); checkout or won is {m['checkout_or_won']:.0%}.")
    if o: b.append(f"- Top objection is '{o}' ({m['objections'][o]} mentions): add a tailored rebuttal and trial offer.")
    if p: b.append(f"- Highest demand: {p}: lead with it in campaigns.")
    if m["model_failures"]: b.append(f"- {m['model_failures']} model failures: check keys, quotas and fallback model.")
    if m["flagged_replies"]: b.append(f"- {m['flagged_replies']} replies were flagged by the price guard: review in Evaluation tab and add lessons.")
    return "### Rule-based insights (LLM unavailable)\n" + "\n".join(b)
def build():
    m = metrics(); d = db.now().strftime("%d %b %Y")
    hot = db.q("select name,score,product_id,next_followup,status from leads where is_test=0 and score>=60 and status not in ('converted','lost','dnc') order by score desc limit 8")
    L = [f"# Daily Sales Management Report - {d}", "", "## Headline KPIs",
         f"- Leads: **{m['leads']}** | Converted: **{m['converted']}** ({m['conversion_rate']:.0%}) | Payment link sent/won: **{m['checkout_or_won']:.0%}**",
         f"- Follow-ups sent: {m['followups_sent']} | Human handoffs: {m['handoffs']} | Opt-outs (DNC): {m['dnc']}",
         "", "## Funnel (status counts)"] + [f"- {k}: {v}" for k, v in m["by_status"].items()]
    L += ["", "## Product demand"] + [f"- {k}: {v}" for k, v in m["product_demand"].items()]
    L += ["", "## Customer intent"] + [f"- {k}: {v}" for k, v in m["intents"].items()]
    L += ["", "## Objections"] + ([f"- {k}: {v}" for k, v in m["objections"].items()] or ["- none recorded"])
    L += ["", "## Lost sales and reasons"] + ([f"- {k}: {v}" for k, v in m["loss_reasons"].items()] or ["- none"])
    L += ["", "## Follow-up recommendations (hot open leads)"] + ([f"- {h['name']} (score {h['score']}, {h['status']}), next touch {h['next_followup'] or 'human to call'}" for h in hot] or ["- none"])
    L += ["", "## AI performance", f"- Avg latency {m['avg_latency_ms']} ms, p95 {m['p95_latency_ms']} ms | Replies {m['ai_replies']}",
          f"- Cost: ${m['total_cost_usd']} total, ${m['cost_per_interaction_usd']} per interaction, per conversion: {('$%s' % m['cost_per_conversion_usd']) if m['cost_per_conversion_usd'] else 'n/a'}",
          f"- Model failures: {m['model_failures']} | Price-guard flagged replies: {m['flagged_replies']} ({m['hallucination_catch_rate']:.1%})",
          "", "## AI analysis and recommended actions", insights(m)]
    return "\n".join(L)
def email(body):
    h, u, p, to = (os.environ.get(k) for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS", "REPORT_TO"))
    if not (h and u and p and to): return False
    try:
        e = EmailMessage(); e["Subject"] = "Daily Sales Report"; e["From"] = u; e["To"] = to; e.set_content(body)
        with smtplib.SMTP_SSL(h, 465, timeout=20) as s: s.login(u, p); s.send_message(e)
        return True
    except Exception as ex: db.ev(None, "email_fail", str(ex)[:150]); return False
def daily_job(force=False):
    d = db.now().strftime("%Y-%m-%d")
    if not force and (db.now().hour < 18 or db.q("select 1 from reports where day=?", (d,))): return None
    body = build(); db.x("insert into reports(day,body,ts) values(?,?,?)", (d, body, db.iso(db.now()))); email(body); return body
