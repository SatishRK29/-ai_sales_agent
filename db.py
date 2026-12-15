import sqlite3, os, json, datetime as dt
DB = os.environ.get("DB_PATH", "sales.db")
S = """
CREATE TABLE IF NOT EXISTS leads(id INTEGER PRIMARY KEY,name TEXT,phone TEXT,email TEXT,city TEXT,source TEXT,pref_channel TEXT DEFAULT 'whatsapp',consent INT DEFAULT 1,opted_out INT DEFAULT 0,status TEXT DEFAULT 'new',score INT DEFAULT 0,intent TEXT,sentiment TEXT,product_id TEXT,slots TEXT DEFAULT '{}',memory TEXT DEFAULT '',next_followup TEXT,followup_channel TEXT,followup_count INT DEFAULT 0,handoff INT DEFAULT 0,loss_reason TEXT,checkout TEXT,created TEXT,last_contact TEXT,is_test INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,lead_id INT,role TEXT,content TEXT,ts TEXT,channel TEXT,kind TEXT,latency_ms INT,tin INT,tout INT,cost REAL,model TEXT,intent TEXT,sentiment TEXT,objection TEXT,flagged INT DEFAULT 0,flag_reason TEXT,fb INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,lead_id INT,type TEXT,detail TEXT,ts TEXT);
CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY,day TEXT,body TEXT,ts TEXT);
CREATE TABLE IF NOT EXISTS evals(id INTEGER PRIMARY KEY,run TEXT,model TEXT,case_name TEXT,passed INT,detail TEXT,latency_ms INT,cost REAL,ts TEXT);
CREATE TABLE IF NOT EXISTS lessons(id INTEGER PRIMARY KEY,text TEXT,ts TEXT);
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT);
"""
def conn():
    c = sqlite3.connect(DB, check_same_thread=False, timeout=30); c.row_factory = sqlite3.Row; return c
def init():
    c = conn(); c.executescript(S); c.commit(); c.close()
def q(sql, a=()):
    c = conn(); r = [dict(x) for x in c.execute(sql, a).fetchall()]; c.close(); return r
def x(sql, a=()):
    c = conn(); cur = c.execute(sql, a); c.commit(); i = cur.lastrowid; c.close(); return i
def setting(k, default=None, v=None):
    if v is not None: x("insert or replace into settings values(?,?)", (k, str(v))); return v
    r = q("select v from settings where k=?", (k,)); return r[0]["v"] if r else default
def now():  # IST wall clock + virtual offset used to fast-forward follow-ups in demos
    return dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30) + dt.timedelta(days=int(setting("offset", 0)))
def iso(d): return d.strftime("%Y-%m-%dT%H:%M")
def lead(i):
    r = q("select * from leads where id=?", (i,)); return r[0] if r else None
def add_lead(**k):
    k.setdefault("created", iso(now())); cols = ",".join(k); ph = ",".join("?" * len(k))
    return x(f"insert into leads({cols}) values({ph})", tuple(k.values()))
def upd(i, **k):
    if k: x("update leads set " + ",".join(f"{c}=?" for c in k) + " where id=?", (*k.values(), i))
def msg(lid, role, content, **k):
    k.update(lead_id=lid, role=role, content=content, ts=iso(now()))
    return x(f"insert into messages({','.join(k)}) values({','.join('?'*len(k))})", tuple(k.values()))
def history(lid): return q("select * from messages where lead_id=? order by id", (lid,))
def ev(lid, t, d=""): x("insert into events(lead_id,type,detail,ts) values(?,?,?,?)", (lid, t, d, iso(now())))
def seed():
    names = [("Aarav Mehta","Bengaluru","Instagram ad"),("Priya Nair","Kochi","Website form"),("Karthik Rao","Hyderabad","Referral"),("Sneha Iyer","Chennai","Instagram ad"),("Vikram Singh","Delhi","Webinar"),("Ananya Das","Kolkata","Website form"),("Rahul Verma","Pune","Referral"),("Divya Shah","Mumbai","Instagram ad")]
    for n, c, s in names: add_lead(name=n, city=c, source=s, phone="+91-9000000000", email=n.split()[0].lower() + "@example.com")
    add_lead(name="Rohan Kapoor (no consent)", city="Jaipur", source="Purchased list", consent=0)
    m = add_lead(name="Meera Pillai (returning)", city="Bengaluru", source="Website form", status="pitched", score=55, product_id="mind_m",
        memory="Wants yoga and meditation for stress and sleep. Price-sensitive. Was considering Mind.fit Monthly and said she would think it over.", slots=json.dumps({"goal": "stress relief", "level": "beginner"}))
    db_msgs = [("assistant", "Hi Meera! Looking for something to ease stress and improve sleep? Mind.fit has guided yoga and meditation."), ("user", "Yes but I'm watching my budget. Let me think."), ("assistant", "Of course! Mind.fit Monthly is ₹499 and includes a free trial session. Shall I check in later this week?")]
    for r, c in db_msgs: msg(m, r, c, channel="whatsapp", kind="reply")
