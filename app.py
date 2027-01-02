"""M.S. Logistics - Voice TCR / LR (SSG Softech Solution) - bolkar Transport LR (Bilty) bharein.
Mic -> Whisper (Hindi) -> Claude (fields) -> editable form -> SQLite -> PDF."""
import io, json, re, sqlite3, difflib, datetime as dt
import pandas as pd
import re
import streamlit as st
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas

st.set_page_config(page_title="M.S. Logistics - Voice LR", page_icon="🚂", layout="centered")
try:
    S = dict(st.secrets)
except Exception:
    S = {}
import os
SB_TABLE = re.sub(r"[^A-Za-z0-9_]", "", str(S.get("SUPABASE_TABLE", "lr_mslogistics"))) or "lr_mslogistics"   # har company ki alag table
PW_ROW = "__APP_PASSWORD__"   # Supabase mein password ka hash isi naam ki row mein (LR list mein nahi dikhti)
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lr.db")

# ---------- database ----------
def db():
    c = sqlite3.connect(DB)
    c.execute("create table if not exists parties(name text primary key)")
    c.execute("create table if not exists settings(k text primary key, v text)")
    c.execute("""create table if not exists lr(id integer primary key autoincrement,
        lr_no text, date text, consignor text, consignee text, frm text, to_ text,
        truck text, packages text, packing text, descr text, weight text, cweight text,
        ftype text, freight text, advance text, created text)""")
    have = [r[1] for r in c.execute("pragma table_info(lr)")]
    for col in ("rate", "stch", "gench", "value", "invoice", "items", "data", "updated"):
        if col not in have:
            c.execute(f"alter table lr add column {col} text")
    return c

def parties():
    with db() as c:
        return [r[0] for r in c.execute("select name from parties order by name")]

# M.S. Logistics ki details - unki TCR aur bill ki copy se. Company Details tab ya secrets.toml se badal sakte hain.
DEFAULTS = {
    "COMPANY_NAME": "M.S. LOGISTICS",
    "TAGLINE": "(Railway Clearing & Forwarding)",
    "COMPANY_ADDRESS": "Khasra No. 106/1, Rasool Pur, Sarai Khawaja, AGRA - 282001",
    "GSTIN": "09ABVFM9132D1ZU",
    "PAN": "ABVFM9132D",
    "UDYAM": "UDYAM-UP-01-0094852",
    "MOBILES": "9557803649, 9058061995, 8006017827",
    "EMAIL": "mslogisticsagra@gmail.com",
    "ROUTES": "From CHENNAI TO AGRA, KANPUR, JAIPUR, NEW DELHI, KOLKATTA, MUMBAI",
    "BANK_HOLDER": "M.S. LOGISTICS",
    "BANK_NAME": "STATE BANK OF INDIA",
    "BANK_BRANCH": "AGRA CANTT",
    "BANK_IFSC": "SBIN0016122",
    "BANK_AC": "43832660439",
    "BANK_QR": "PAY",
    "GST_RATE": "18",
    "TRAIN": "SF",
    "HSN": "9965",
    "LR_PREFIX": "",
    "LR_START": "13435",
    "BILL_PREFIX": "MSL/26-27/",
    "BILL_START": "337",
    "BILL_TERMS": "1. Please make payment within 7 Days.\n2. If any Deduction / Alteration is made in bill, Please issue a Debit/Credit Note.\n3. If there is any dispute, Jurisdiction will be Agra.",
}
# Inhe khaali karke Save karein to khaali hi rahenge (default wapas nahi aayega)
CAN_BLANK = {"TAGLINE", "MOBILES", "EMAIL", "GSTIN", "PAN", "UDYAM", "ROUTES", "TRAIN", "GST_RATE", "BANK_HOLDER", "BANK_NAME", "BANK_BRANCH", "BANK_IFSC", "BANK_AC", "LR_PREFIX", "BILL_PREFIX", "BILL_COPIES", "BILL_TERMS", "WA_TO"}
CFG_KEY = "__COMPANY__"

@st.cache_data(ttl=60, show_spinner=False)
def _cloud_cfg():
    """Online: Company Details Supabase mein, taaki app restart hone par na mitein."""
    return json.loads(_sb_get(CFG_KEY) or "{}")

def cfg(key, default=""):
    """Pehle app ki Company Details (online: Supabase, laptop: lr.db), phir secrets.toml, phir M.S. Logistics ki default details."""
    v = None
    if _sb():
        try:
            v = _cloud_cfg().get(key)
        except Exception:
            pass
    if v is None:
        with db() as c:
            r = c.execute("select v from settings where k=?", (key,)).fetchone()
        v = r[0] if r else None
    if v == "" and key in CAN_BLANK:
        return ""
    return v if v not in (None, "") else str(S.get(key, DEFAULTS.get(key, default)))

def cfg_save(vals):
    vals = {k: str(v or "").strip() for k, v in vals.items()}
    with db() as c:
        for k, v in vals.items():
            c.execute("insert or replace into settings values(?,?)", (k, v))
    if _sb():
        try:
            old = json.loads(_sb_get(CFG_KEY) or "{}")
        finally:
            _cloud_cfg.clear()
        old.update(vals); _sb_put(CFG_KEY, json.dumps(old, ensure_ascii=False)); _cloud_cfg.clear()

def app_url():
    """QR ke liye app ka online link: Company Details / Secrets mein diya hua, warna Streamlit Cloud par apne aap."""
    v = str(cfg("APP_URL")).strip().rstrip("/")
    if v:
        return v if v.startswith("http") else "https://" + v
    try:
        from urllib.parse import urlsplit
        u = urlsplit(str(st.context.url or ""))
        if (u.hostname or "").endswith(".streamlit.app"):
            return f"https://{u.hostname}"
    except Exception:
        pass
    return ""

# ---------- LR storage (laptop: SQLite file | online: Supabase, taaki restart par LR na mitein) ----------
def _sb():
    u, k = str(S.get("SUPABASE_URL", "")).strip().rstrip("/"), str(S.get("SUPABASE_KEY", "")).strip()
    if not (u and k):
        return None
    h = {"apikey": k, "Content-Type": "application/json"}
    if not k.startswith("sb_"):   # purani (JWT) keys ko Authorization bhi chahiye; naye sb_secret_/sb_publishable_ keys ko nahi
        h["Authorization"] = "Bearer " + k
    return u, h

def storage_mode():
    return "Supabase (online, surakshit)" if _sb() else "Is computer ki file (lr.db)"

def _chk(r):
    if r.status_code >= 400:
        raise RuntimeError(f"Supabase {r.status_code}: {r.text[:300]}")

def _sb_get(key):
    """Supabase ki ek khaas row (company details, photo) - LR list mein nahi dikhti."""
    import requests
    u, h = _sb()
    r = requests.get(u + f"/rest/v1/{SB_TABLE}?select=data&lr_no=eq.{key}", headers=h, timeout=20)
    _chk(r)
    rows = r.json()
    return rows[0]["data"] if rows else ""

def _sb_put(key, val):
    import requests
    u, h = _sb()
    r = requests.post(u + f"/rest/v1/{SB_TABLE}?on_conflict=lr_no", headers=dict(h, Prefer="resolution=merge-duplicates"), timeout=30,
                      json={"lr_no": key, "data": val, "updated": "2000-01-01T00:00:00Z"})
    _chk(r)

def lr_pack(d):
    o = {k: d.get(k, "") for k in KEYS + ["date", "ftype", "wunit", "consignor_gst", "consignee_gst", "runit", "gst_type"]}
    o["sign"] = bool(d.get("sign", True)); o["items"] = d.get("items") or []
    if d.get("bill"):
        o["bill"] = d["bill"]
    if d.get("billed_in"):   # ye LR kisi doosri LR ke bill mein juda hai
        o["billed_in"] = d["billed_in"]
    if d.get("no_lr"):       # bina LR ka bill (sirf invoice)
        o["no_lr"] = True
    return o

def _from_row(r):
    if r.get("data"):
        d = json.loads(r["data"])
    else:   # purane LR (jo naye format se pehle save hue)
        d = {k: r.get(k) or "" for k in KEYS + ["date", "ftype"]}
        d["frm"], d["to"] = r.get("frm") or "", r.get("to_") or ""
        d["items"] = json.loads(r["items"]) if r.get("items") else [{"packages": r.get("packages") or "", "packing": r.get("packing") or "", "descr": r.get("descr") or ""}]
        d["sign"] = True
    d.setdefault("wunit", "KG")
    for k in KEYS + ["date", "ftype"]:
        d.setdefault(k, "")
    d["packages"], d["packing"], d["descr"] = items_summary(d["items"])
    d["_updated"] = r.get("updated") or r.get("created") or ""
    return d

@st.cache_resource(show_spinner=False)
def _lr_cache():
    return {}

def _sb_rows(sb):
    """Supabase se SAARI rows. Supabase ek baar mein max 1000 row deta hai, isliye tukdon mein laate hain.
    Pehle chhota sa check (kitni row + aakhri save); kuch badla na ho to pichhli list hi use hoti hai."""
    import requests
    url = sb[0] + "/rest/v1/" + SB_TABLE
    h = dict(sb[1]); h["Prefer"] = "count=exact"
    r = requests.get(url + "?select=updated&order=updated.desc&limit=1", headers=h, timeout=20)
    _chk(r)
    total = int(r.headers["Content-Range"].split("/")[-1])
    top = r.json()
    last = str(top[0].get("updated") or "") if top else ""
    cache, key = _lr_cache(), (url, total, last)
    if cache.get("key") == key:
        return cache["rows"]
    rows, seen, off = [], set(), 0
    while True:
        r = requests.get(url + f"?select=lr_no,data,updated&order=updated.desc,lr_no.asc&limit=1000&offset={off}", headers=sb[1], timeout=30)
        _chk(r)
        part = r.json()
        for x in part:
            if x["lr_no"] not in seen:
                seen.add(x["lr_no"]); rows.append(x)
        off += len(part)
        if not part or off >= total:
            break
    try:   # abhi-abhi save hua ho to yaad mat rakho (usi second mein doosra save chhoot sakta hai)
        old = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds() > 5
    except (ValueError, TypeError):
        old = False
    if old:
        cache.update(key=key, rows=rows)
    return rows

def _lr_all_raw():
    """Saare saved LR, sabse naya pehle."""
    sb = _sb()
    if sb:
        return [_from_row({"data": x["data"], "updated": x.get("updated")}) for x in _sb_rows(sb) if not str(x.get("lr_no", "")).startswith("__")]
    with db() as c:
        c.row_factory = sqlite3.Row
        rows = [dict(x) for x in c.execute("select * from lr order by coalesce(updated, created) desc, id desc")]
    return [_from_row(x) for x in rows]

NOLR_PRE = "BINA-LR-"   # bina LR wale bill ki andar ki entry (LR list / register mein nahi dikhti)

def is_nolr(x):
    return bool((x or {}).get("no_lr")) or str((x or {}).get("lr_no", "")).startswith(NOLR_PRE)

def lr_show(no):
    """Bill / PDF par LR number; bina LR wale bill mein khaali."""
    return "" if str(no or "").startswith(NOLR_PRE) else str(no or "")

def lr_all(with_nolr=False):
    """Saare saved LR, sabse naya pehle. with_nolr=True: bina LR wale bill bhi."""
    out = _lr_all_raw()
    return out if with_nolr else [x for x in out if not is_nolr(x)]

def _norm_no(no):
    return str(no or "").strip().upper()

def lr_exists(no):
    n = _norm_no(no)
    return bool(n) and any(_norm_no(x["lr_no"]) == n for x in lr_all(True))

@st.cache_data(ttl=60, show_spinner=False)
def lr_numbers():
    """Live duplicate warning ke liye saved LR numbers (1 min cache, save par turant refresh)."""
    try:
        return {_norm_no(x["lr_no"]) for x in lr_all()}
    except Exception:
        return set()

def lr_get(no):
    """Ek saved LR (ya None)."""
    n = _norm_no(no)
    try:
        return next((x for x in lr_all(True) if _norm_no(x["lr_no"]) == n), None)
    except Exception:
        return None

def lr_save(d):
    """Naya LR jodta hai ya wahi LR number ho to usi ko update karta hai."""
    if "bill" not in d or "billed_in" not in d:   # LR edit karne par uska bill / bill ka link na mite
        old = lr_get(d.get("lr_no")) or {}
        d = dict(d)
        if "bill" not in d and old.get("bill"):
            d["bill"] = old["bill"]
        if "billed_in" not in d and old.get("billed_in"):
            d["billed_in"] = old["billed_in"]
    data = json.dumps(lr_pack(d), ensure_ascii=False)
    now = dt.datetime.now().isoformat(timespec="seconds")
    with db() as c:
        for p in (d["consignor"], d["consignee"]):
            c.execute("insert or ignore into parties values(?)", (p,))
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        r = requests.post(sb[0] + "/rest/v1/" + SB_TABLE + "?on_conflict=lr_no", headers=h, timeout=20,
                          json={"lr_no": d["lr_no"], "data": data, "updated": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"})
        _chk(r)
        lr_numbers.clear()
        party_names.clear(); place_names.clear()
        remember_gst(d)
        return
    cols = ["lr_no", "date", "consignor", "consignee", "frm", "to_", "truck", "packages", "packing", "descr",
            "weight", "cweight", "ftype", "freight", "advance", "value", "invoice"]
    vals = [wtxt(d, "weight") if c_ == "weight" else wtxt(d, "cweight") if c_ == "cweight" else d.get("to" if c_ == "to_" else c_, "") for c_ in cols]
    vals += [json.dumps(d.get("items") or [], ensure_ascii=False), data, now]
    with db() as c:
        row = c.execute("select id from lr where lr_no=?", (d["lr_no"],)).fetchone()
        if row:
            c.execute("update lr set " + ",".join(f"{x}=?" for x in cols + ["items", "data", "updated"]) + " where id=?", vals + [row[0]])
        else:
            c.execute(f"insert into lr({','.join(cols)},items,data,updated,created) values({','.join('?' * (len(cols) + 4))})", vals + [now])
    lr_numbers.clear()
    party_names.clear(); place_names.clear()
    remember_gst(d)

def next_lr_no():
    pre = cfg("LR_PREFIX")
    try:
        start = int(cfg("LR_START", "1") or 1)
    except ValueError:
        start = 1
    try:
        nums = [int(m.group(1)) for x in lr_all() if x["lr_no"].startswith(pre) and (m := re.search(r"(\d+)$", x["lr_no"]))]
    except Exception:
        nums = []
    return f"{pre}{max(nums + [start - 1]) + 1}"

def match_party(name):
    if not name:
        return name
    p = parties()
    low = {x.lower(): x for x in p}
    m = difflib.get_close_matches(name.lower(), list(low), n=1, cutoff=0.75)
    return low[m[0]] if m else name

# ---------- voice + AI ----------
# Model band ho jaaye (404) to agle model par apne aap chala jaata hai
GEM_MODELS = [m for m in [S.get("GEMINI_MODEL"), "gemini-3.5-flash-lite", "gemini-flash-latest"] if m]

@st.cache_resource
def _gem():
    # client ko cache mein sambhal ke rakhte hain, warna request ke beech band ho jaata hai
    from google import genai
    return genai.Client(api_key=S["GEMINI_API_KEY"])

def _gen(**kw):
    last = None
    for m in GEM_MODELS:
        try:
            return _gem().models.generate_content(model=m, **kw)
        except Exception as e:
            last = e
            if "404" in str(e) or "NOT_FOUND" in str(e):
                continue
            raise
    raise last

def transcribe(audio_bytes, mime="audio/wav", name="voice.wav"):
    if S.get("GEMINI_API_KEY"):
        from google.genai import types
        r = _gen(contents=[
            "Transcribe this Hindi/Hinglish cargo receipt (TCR / LR) dictation exactly. "
            "Write names in English letters, numbers as digits. Return only the text.",
            types.Part.from_bytes(data=audio_bytes, mime_type=mime)])
        return r.text.strip()
    from openai import OpenAI
    cl = OpenAI(api_key=S["OPENAI_API_KEY"])
    r = cl.audio.transcriptions.create(
        model="whisper-1", file=(name, audio_bytes), language="hi",
        prompt="Railway cargo receipt TCR: from, to, consignor, consignee, packages, bundle, "
               "weight kg, freight, pickup charges, TBB, To Pay, Paid, FOC, train number, e-way bill, GST, advance")
    return r.text

PROMPT = """Extract railway / road cargo receipt (TCR, consignment note) fields from the spoken text (Hindi/Hinglish/English).
Return ONLY a JSON object with these keys; use "" if not said, never guess:
lr_no (TCR / LR / receipt number), date (YYYY-MM-DD or ""), consignor, cnor_addr (consignor address if said), consignee, cnee_addr (consignee address if said), frm (from city), to (to city), truck (train number / train name / vehicle number),
items (LIST, one entry per different goods/item mentioned; each entry is an object with: packages (number), packing (e.g. bundle, box, bori, drum), descr (goods name); example: "2 bundle footwear aur 5 box leather" gives two entries), weight (actual weight, number exactly as said, do NOT convert), wunit (unit of actual weight: "KG", "MT" (ton/tonne/metric ton) or "Fixed"; "" if not said), cweight (charged weight with its unit, only if said separately),
rate (freight rate in rupees, number), runit (what the rate is per: "PKG" (per nag / package / bundle / box), "KG", "MT" or "FIXED"; "" if not said),
ftype (one of TBB (to be billed), To Pay, Paid, FOC, or ""), freight (freight rupees, number, WITHOUT pickup charges), pickup (pickup charges in rupees, number), advance (rupees number), value (declared value of goods as said), invoice (party's INVOICE NUMBER(S) as text; several separated by comma), challan (challan number), gpno (G.P. / gate pass number),
ewaybill (E-Way Bill number, digits only), consignor_gst and consignee_gst (15-character GSTIN of each party, if said), gstpct (GST percent, number only), notes (anything to be written in notes), po_no (purchase order number).
If a weight has no unit said, leave its unit "". Write names in English letters. Text: """

def extract(text):
    if S.get("GEMINI_API_KEY"):
        from google.genai import types
        r = _gen(contents=PROMPT + text,
            config=types.GenerateContentConfig(response_mime_type="application/json"))
        raw = r.text
    else:
        import anthropic
        cl = anthropic.Anthropic(api_key=S["ANTHROPIC_API_KEY"])
        m = cl.messages.create(model=S.get("CLAUDE_MODEL", "claude-haiku-5-5"), max_tokens=1200,
                               messages=[{"role": "user", "content": PROMPT + text}])
        raw = m.content[0].text
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    return json.loads(raw)

# ---------- Party GST (ek baar daala to yaad rehta hai) ----------
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")

def _pkey(name):
    return re.sub(r"\s+", " ", str(name or "")).strip().upper()

def gst_master():
    """{PARTY NAAM: GSTIN} - bill wali party list se."""
    try:
        return {k: v.get("gstin", "") for k, v in bill_parties().items() if v.get("gstin")}
    except Exception:
        return {}

def remember_gst(d):
    """LR save hone par Consignor/Consignee ka GSTIN + address party list mein yaad rakho (list wala bill-address wahi rehta hai)."""
    try:
        p = bill_parties(); changed = False
        for who, ak in (("consignor", "cnor_addr"), ("consignee", "cnee_addr")):
            nm, g = str(d.get(who, "") or "").strip(), str(d.get(who + "_gst", "") or "").strip().upper()
            ad = str(d.get(ak, "") or "").strip()
            if not nm or not (g or ad):
                continue
            rec = dict(p.get(_pkey(nm), {"name": nm, "addr": "", "tax": "FCM18"})); old = dict(rec)
            if g:
                rec["gstin"] = g
                code = state_of(g)[0]
                if code in GST_STATES:
                    rec["state"] = code
            if ad and not rec.get("addr"):
                rec["addr"] = ad
            if rec != old:
                p[_pkey(nm)] = rec; changed = True
        if changed:
            kv_set(PARTY_KEY, json.dumps(p, ensure_ascii=False)); party_names.clear(); place_names.clear()
    except Exception:
        pass   # GST yaad na rahe to bhi LR save ho jaana chahiye

def _party_gst_cb(who):
    """Consignor/Consignee ka naam badla to uska saved GSTIN bhar do (na mile to khaali)."""
    ss = st.session_state
    k = "f_cnor_gst" if who == "consignor" else "f_cnee_gst"
    gm = gst_master()
    g = gm.get(_pkey(ss.get("f_" + who)), "")
    ak = "f_cnor_addr" if who == "consignor" else "f_cnee_addr"   # address bhi party list se
    allp = bill_parties(); one = lambda x: re.sub(r"\s*\n\s*", ", ", str(x or "")).strip()
    ad = one(allp.get(_pkey(ss.get("f_" + who)), {}).get("addr"))
    if ad:
        ss[ak] = ad
    elif ss.get(ak) and ss[ak] in {one(v.get("addr")) for v in allp.values()}:
        ss[ak] = ""
    cur = str(ss.get(k, "")).strip().upper()
    if g:
        ss[k] = g
    elif cur and cur in set(gm.values()):   # pichhli (doosri) party ka GSTIN tha - hatao; haath se daala naya GSTIN rehne do
        ss[k] = ""

@st.cache_data(ttl=60, show_spinner=False)
def party_names():
    """Dropdown ke liye saved Consignor/Consignee naam: Parties list + purane LR + laptop ki list."""
    seen = {}
    def add(n):
        n = re.sub(r"\s+", " ", str(n or "")).strip()
        if n and _pkey(n) not in seen:
            seen[_pkey(n)] = n
    try:
        for v in bill_parties().values():
            add(v.get("name"))
    except Exception:
        pass
    try:
        for x in lr_all():
            add(x.get("consignor")); add(x.get("consignee"))
    except Exception:
        pass
    try:
        for n in parties():
            add(n)
    except Exception:
        pass
    return sorted(seen.values(), key=str.upper)

@st.cache_data(ttl=60, show_spinner=False)
def place_names():
    """From / To dropdown ke liye purane LR ki jagah ke naam."""
    seen = {}
    try:
        for x in lr_all():
            for n in (x.get("frm"), x.get("to")):
                n = re.sub(r"\s+", " ", str(n or "")).strip()
                if n and _pkey(n) not in seen:
                    seen[_pkey(n)] = n
    except Exception:
        pass
    return sorted(seen.values(), key=str.upper)

def _place_pick_cb(k):
    ss = st.session_state
    if ss.get("pick_" + k):
        ss["f_" + k] = ss["pick_" + k]

def _party_pick_cb(who):
    """Dropdown se party chuni to naam aur saved GSTIN form mein bhar do."""
    ss = st.session_state
    v = ss.get("pick_" + who)
    if v:
        ss["f_" + who] = v
        _party_gst_cb(who)

def _gst_upper_cb(k):
    st.session_state[k] = re.sub(r"\s+", "", str(st.session_state.get(k, ""))).upper()

# ---------- LR copies: 1 ya 4 (user ki choice, yaad rehti hai) ----------
def lr_all_copies():
    return [x.strip().upper() for x in str(cfg("LR_COPIES", "CONSIGNEE COPY,CONSIGNOR COPY,DRIVER COPY,TRANSPORTER COPY")).split(",") if x.strip()]

def lr_copy_mode():
    m = st.session_state.get("lr_ncopy") or cfg("LR_COPY_MODE", "all")
    return "1" if str(m) == "1" else "all"

def lr_copy_list():
    allc = lr_all_copies()
    return [""] if lr_copy_mode() == "1" or not allc else allc

def _ncopy_cb(wkey):
    v = st.session_state.get(wkey, "all")
    st.session_state["lr_ncopy"] = v
    try:
        with db() as c:
            c.execute("insert or replace into settings values('LR_COPY_MODE', ?)", (v,))
    except Exception:
        pass

def copy_choice(wkey):
    """LR PDF ki copies chunne ka option (Naya LR aur Saved LR dono jagah, ek hi choice)."""
    n = len(lr_all_copies()) or 1
    st.session_state[wkey] = lr_copy_mode()
    st.radio("LR PDF mein kitni copies?", ["1", "all"], key=wkey, horizontal=True, on_change=_ncopy_cb, args=(wkey,),
             format_func=lambda v: "1 copy" if v == "1" else f"{n} copies ({', '.join(x.title() for x in lr_all_copies())})")

# ---------- form state ----------
MAXI = 8   # ek LR mein max item lines
KEYS = ["lr_no", "consignor", "cnor_addr", "consignee", "cnee_addr", "frm", "to", "truck", "weight", "cweight", "rate", "freight", "pickup",
        "advance", "gstpct", "value", "invoice", "challan", "gpno", "ewaybill", "po_no", "notes"]
CORE_KEYS = ["consignor", "consignee", "frm", "to"]   # inke khaali hone par yaad dilao
GST_TYPES = {"AUTO": "Auto (party ke GSTIN se)", "IGST": "IGST", "CGST": "CGST + SGST"}

def split_gst(taxable, pct, igst):
    """GST ka hisaab: IGST poora, ya CGST + SGST aadha-aadha."""
    r = {"cgst": 0.0, "sgst": 0.0, "igst": 0.0, "cgst_pct": 0, "sgst_pct": 0, "igst_pct": 0}
    if not pct:
        return r
    if igst:
        r["igst"], r["igst_pct"] = round(taxable * pct / 100 + 1e-9, 2), pct
    else:
        r["cgst"] = r["sgst"] = round(taxable * pct / 200 + 1e-9, 2); r["cgst_pct"] = r["sgst_pct"] = pct / 2
    return r

def lr_totals(d):
    """TCR ka hisaab: Freight + Pickup Charges + GST = Grand Total.  Balance = Grand Total - Advance."""
    taxable, adv, pct = num(d.get("freight")) + num(d.get("pickup")), num(d.get("advance")), num(d.get("gstpct"))
    ty = d.get("gst_type")
    if ty not in ("IGST", "CGST"):   # Auto: bhaada dene wali party ka state (To Pay = consignee, warna consignor)
        payer = "consignee" if d.get("ftype") == "To Pay" else "consignor"
        code = state_of(d.get(payer + "_gst"))[0]
        ty = "CGST" if code and code == state_of(cfg("GSTIN"), "09")[0] else "IGST"
    r = split_gst(taxable, pct, ty == "IGST")
    r["gst"] = round(r["cgst"] + r["sgst"] + r["igst"], 2)
    r.update(pct=pct, adv=adv, taxable=taxable, gross=round(taxable + r["gst"], 2))
    r["topay"] = round(r["gross"] - adv, 2)
    return r

def init():
    for k in [k for k in st.session_state if str(k).startswith("f_")]:
        st.session_state[k] = st.session_state[k]   # doosre page par jaakar wapas aane par bhi form bhara rahe
    for k in KEYS:
        st.session_state.setdefault("f_" + k, "")
    st.session_state.setdefault("n_items", 1)
    for i in range(MAXI):
        for p in ("ipk", "ipack", "idesc"):
            st.session_state.setdefault(f"f_{p}_{i}", "")
    st.session_state.setdefault("f_ftype", "TBB")
    st.session_state.setdefault("f_date", dt.date.today())
    st.session_state.setdefault("f_cnor_gst", ""); st.session_state.setdefault("f_cnee_gst", "")
    st.session_state.setdefault("f_runit", "PKG"); st.session_state.setdefault("f_gst_type", "AUTO"); st.session_state.setdefault("f_sign", True)
    if not st.session_state.get("gst_set"):   # GST % pehle se bhara (Company Details mein badal sakte hain)
        st.session_state["f_gstpct"] = st.session_state["f_gstpct"] or cfg("GST_RATE"); st.session_state["gst_set"] = True
    if not st.session_state["f_lr_no"]:
        st.session_state["f_lr_no"] = next_lr_no()

LABEL = {"lr_no": "T.C.R. No.", "consignor": "Consignor", "cnor_addr": "Consignor Address", "consignee": "Consignee", "cnee_addr": "Consignee Address",
         "frm": "From", "to": "To", "truck": "Train / Vehicle", "weight": "Actual Weight", "cweight": "Charge Weight", "freight": "Freight Rs.",
         "pickup": "Pickup Charges", "advance": "Advance", "value": "Value", "invoice": "Invoice No.", "rate": "Rate", "ewaybill": "E-way Bill",
         "gstpct": "GST %", "challan": "Challan No.", "gpno": "G.P. No.", "po_no": "PO No.", "notes": "Notes"}

def apply(d):
    """Sirf wahi fields bharta hai jo bole gaye; baaki jaise hain waise rehte hain."""
    filled = []
    for k in KEYS:
        v = str(d.get(k, "") or "").strip()
        if k in ("consignor", "consignee"):
            v = match_party(v)
        if v:
            st.session_state["f_" + k] = v
            filled.append(LABEL[k])
    items = d.get("items")
    if not isinstance(items, list):
        items = []
    if not items and any(d.get(x) for x in ("packages", "packing", "descr")):
        items = [{"packages": d.get("packages", ""), "packing": d.get("packing", ""), "descr": d.get("descr", "")}]
    items = [it for it in items if isinstance(it, dict) and any(str(it.get(x, "") or "").strip() for x in ("packages", "packing", "descr"))][:MAXI]
    if items:
        st.session_state["n_items"] = len(items)
        for i in range(MAXI):
            it = items[i] if i < len(items) else {}
            st.session_state[f"f_ipk_{i}"] = str(it.get("packages", "") or "").strip()
            st.session_state[f"f_ipack_{i}"] = str(it.get("packing", "") or "").strip()
            st.session_state[f"f_idesc_{i}"] = str(it.get("descr", "") or "").strip()
        filled.append(f"Items ({len(items)})")
    w = str(d.get("weight", "") or "").strip()
    u = str(d.get("wunit", "") or "").strip()
    if w or u:
        st.session_state["f_weight"] = parse_wt(f"{w} {u}")[0]
        if "Actual Weight" not in filled:
            filled.append("Actual Weight")
    if str(d.get("cweight", "") or "").strip():
        st.session_state["f_cweight"] = parse_wt(d["cweight"])[0]
    if d.get("ftype") in ("TBB", "To Pay", "Paid", "FOC"):
        st.session_state["f_ftype"] = d["ftype"]
        filled.append("Freight type")
    try:
        if d.get("date"):
            st.session_state["f_date"] = dt.date.fromisoformat(d["date"])
    except ValueError:
        pass
    for who in ("consignor", "consignee"):
        if str(d.get(who, "") or "").strip():
            _party_gst_cb(who)
    ss = st.session_state
    for k, fk in (("consignor_gst", "f_cnor_gst"), ("consignee_gst", "f_cnee_gst")):
        g = re.sub(r"[^0-9A-Z]", "", str(d.get(k, "") or "").upper())
        if g:
            ss[fk] = g; filled.append(k.split("_")[0].capitalize() + " GSTIN")
    if str(d.get("runit", "") or "").upper() in RATE_UNITS:
        ss["f_runit"] = str(d["runit"]).upper()
    if num(d.get("rate")) and not num(d.get("freight")):   # rate bola, freight nahi: apne aap nikaalo
        _lr_rate_cb()
    return filled

def num(x):
    try:
        return float(str(x).replace(",", "") or 0)
    except ValueError:
        return 0.0

def get_items(ss):
    out = []
    for i in range(int(ss.get("n_items", 1))):
        it = {"packages": str(ss.get(f"f_ipk_{i}", "")).strip(), "packing": str(ss.get(f"f_ipack_{i}", "")).strip(),
              "descr": re.sub(r"\s*\n\s*", " ", str(ss.get(f"f_idesc_{i}", ""))).strip()}
        if any(it.values()):
            out.append(it)
    return out

def parse_wt(text):
    """Actual Wt box ka text ('2 MT', '500 kg', '2.5 ton', 'Fixed', '5 MT fixed') ->
    (chhapne wala text, unit 'KG'/'MT'/'Fixed'). Unit na likha ho to KG."""
    t = str(text or "").strip()
    if not t:
        return "", "KG"
    low = t.lower()
    m = re.search(r"\d[\d,]*(?:\.\d+)?", t)
    n = m.group(0).replace(",", "") if m else ""
    fixed = "fix" in low
    low = re.sub(r"fix(ed)?", " ", low)   # '3mtfixed' jaisa likha ho to bhi MT pakde
    # number se chipka unit bhi chalega: 3MT, 3mt, 2.5ton, 500kg
    if re.search(r"(?<![a-z])(mt|m\.\s*t\.?|tons?|tonnes?|tn)(?![a-z])|टन", low):
        base = "MT"
    elif re.search(r"(kg|kgs|kilo|किलो)", low):
        base = "KG"
    else:
        base = "KG" if n else ""
    if fixed:
        return (f"{n} {base} FIXED".replace("  ", " ") if n else "FIXED"), "Fixed"
    return (f"{n} {base}" if n else t), (base or "KG")

def wtxt(d, which="weight"):   # which: weight (actual) / cweight (charge)
    """Chhapa jaane wala weight: '2 MT', '500 KG', 'FIXED'."""
    wunit = d.get("wunit") or "KG"
    v = str(d.get(which, "") or "").strip()
    if which == "cweight":
        return parse_wt(v)[0]
    if wunit == "Fixed" and not v:
        return "FIXED"
    if v and not re.search(r"[A-Za-z\u0900-\u097F]", v):
        return f"{v} {wunit}"
    return v

def items_summary(items):
    """DB / list / WhatsApp ke liye chhota saar."""
    pk = [it["packages"] for it in items if it["packages"]]
    try:
        total = f"{sum(float(x) for x in pk):g}" if pk else ""
    except ValueError:
        total = " + ".join(pk)
    packing = ", ".join(dict.fromkeys(it["packing"] for it in items if it["packing"]))
    descr = "; ".join(it["descr"] for it in items if it["descr"])
    return total, packing, descr

# ---------- QR code ----------
def lr_qr_text(d):
    """QR mein LR ki zaroori details (scan karne par text dikhta hai)."""
    try:
        dd = dt.date.fromisoformat(d["date"]).strftime("%d-%m-%Y")
    except ValueError:
        dd = d["date"]
    goods = "; ".join(" ".join(x for x in (it["packages"], it["packing"], it["descr"]) if x) for it in (d.get("items") or []))
    rows = [("TCR No", d["lr_no"]), ("Date", dd), ("From", d["frm"]), ("To", d["to"]), ("Consignor", d["consignor"][:30]),
            ("Consignee", d["consignee"][:30]), ("Train", d["truck"][:15]), ("Goods", goods[:35]),
            ("Wt", wtxt(d)), ("Freight", (d["ftype"] + " " + d["freight"]).strip()), ("Pickup", d.get("pickup", "")),
            ("Eway", d.get("ewaybill", "")), ("Inv", d.get("invoice", "")[:20])]
    return "\n".join(f"{k}: {v}" for k, v in rows if v)

import re, base64, hmac, hashlib, zlib

_F = ["lr_no", "date", "frm", "to", "consignor", "cnor_addr", "consignee", "cnee_addr", "truck", "weight", "wunit", "cweight", "ftype", "freight",
      "pickup", "advance", "rate", "runit", "value", "invoice", "challan", "gpno", "consignor_gst", "consignee_gst", "po_no", "ewaybill",
      "gstpct", "gst_type", "notes", "sign"]

def _qr_secret():
    return str(S.get("QR_SECRET") or "mslogistics-voice-lr").encode()

def _clean(x):
    return str(x or "").replace("\x1f", " ").replace("\x1e", " ").replace("\x1d", " ")

def lr_token(d, descr_max=None):
    """LR ki saari details ek chhote, signed token mein (database ke bina link se LR wapas ban jaata hai)."""
    items = d.get("items") or []
    rows = []
    for it in items:
        ds = _clean(it["descr"])
        rows.append("\x1f".join([_clean(it["packages"]), _clean(it["packing"]), ds[:descr_max] if descr_max else ds]))
    q = dict(d); q["sign"] = "1" if d.get("sign", True) else "0"
    head = "\x1f".join(_clean(q.get(k, "")) for k in _F)
    raw = (head + "\x1d" + "\x1e".join(rows)).encode("utf-8")
    co = zlib.compressobj(9, zlib.DEFLATED, -15)
    comp = co.compress(raw) + co.flush()
    sig = hmac.new(_qr_secret(), comp, hashlib.sha256).digest()[:6]
    return base64.urlsafe_b64encode(sig + comp).decode().rstrip("=")

def lr_from_token(tok):
    b = base64.urlsafe_b64decode(tok + "=" * (-len(tok) % 4))
    sig, comp = b[:6], b[6:]
    if not hmac.compare_digest(sig, hmac.new(_qr_secret(), comp, hashlib.sha256).digest()[:6]):
        raise ValueError("signature galat")
    do = zlib.decompressobj(-15)
    raw = do.decompress(comp, 20000).decode("utf-8")
    head, _, rest = raw.partition("\x1d")
    p = head.split("\x1f")
    d = {k: p[i] if i < len(p) else "" for i, k in enumerate(_F)}
    d["sign"] = d["sign"] != "0"; d["wunit"] = d["wunit"] or "KG"
    items = []
    for r in rest.split("\x1e") if rest else []:
        q = (r.split("\x1f") + ["", "", ""])[:3]
        items.append({"packages": q[0], "packing": q[1], "descr": q[2]})
    d["items"] = items
    d["packages"], d["packing"], d["descr"] = items_summary(items)
    return d

def lr_no_sig(no):
    return hmac.new(_qr_secret() + b"/no", _norm_no(no).encode("utf-8"), hashlib.sha256).hexdigest()[:16]

def lr_qr_payload(d):
    """APP_URL ho to QR mein LR kholne ka link, warna LR ki details ka text."""
    base = app_url()
    if base:
        if _sb() and S.get("QR_SECRET"):   # online save wali LR: chhota link = chhota, aasaani se scan hone wala QR
            from urllib.parse import quote
            no = str(d.get("lr_no", "")).strip()
            return base + "/?no=" + quote(no, safe="") + "&k=" + lr_no_sig(no)
        url = base + "/?lr=" + lr_token(d)
        if len(url) > 520:
            url = base + "/?lr=" + lr_token(d, descr_max=40)
        if len(url) <= 620:
            return url      # isse lamba QR phone se scan nahi hota - tab LR ki details ka text
    return lr_qr_text(d)

def pdf_name(d):
    """PDF ki file ka naam = Consignor + LR number + date (search karna aasaan)."""
    import unicodedata
    def clean(x, n):
        t = "".join(ch if (unicodedata.category(ch)[0] in "LMN" or ch in " .-_") else " " for ch in str(x or ""))
        return re.sub(r"\s+", " ", t).strip(" .")[:n]
    try:
        ds = dt.date.fromisoformat(str(d.get("date"))).strftime("%d-%m-%Y")
    except Exception:
        ds = ""
    return " ".join(x for x in (clean(d.get("consignor"), 50), clean(d.get("lr_no"), 20), ds) if x) + ".pdf"

def fit_a4(pdf_bytes, landscape=True, margin=18):
    """Har page ko A4 par (printer ke kinare chhod kar) poora fit karo - koi column na kate."""
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            return pdf_bytes
    src = fitz.open(stream=pdf_bytes, filetype="pdf")
    out = fitz.open()
    W, H = (842, 595) if landscape else (595, 842)
    for i in range(len(src)):
        r = src[i].rect
        sc = min((W - 2 * margin) / r.width, (H - 2 * margin) / r.height)
        w, h = r.width * sc, r.height * sc
        x0, y0 = (W - w) / 2, margin if not landscape else (H - h) / 2
        pg = out.new_page(width=W, height=H)
        pg.show_pdf_page(fitz.Rect(x0, y0, x0 + w, y0 + h), src, i)
    out.set_metadata(src.metadata or {})
    return out.tobytes(garbage=3, deflate=True)

def two_up(pdf_bytes, other=None):
    """Ek A4 (landscape) par 2 page agal-bagal, beech mein kaatne ki line. Ek hi page ho to wahi 2 baar.
    other: doosri LR / bill ki PDF - ho to ek taraf pehli, ek taraf doosri."""
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz
    a = fitz.open(stream=pdf_bytes, filetype="pdf")
    pg = [(a, i) for i in range(len(a))]
    if other:
        o = fitz.open(stream=other, filetype="pdf"); po = [(o, i) for i in range(len(o))]
        n = min(len(pg), len(po))
        pg = [x for p_ in zip(pg, po) for x in p_] + pg[n:] + po[n:]
    elif len(pg) == 1:
        pg = pg * 2
    out = fitz.open()
    for k in range(0, len(pg), 2):
        sh = out.new_page(width=842, height=595)
        for j, (src, i) in enumerate(pg[k:k + 2]):
            sh.show_pdf_page(fitz.Rect(421 * j, 0, 421 * (j + 1), 595), src, i)
        sh.draw_line((421, 8), (421, 587), color=(.6, .6, .6), width=.5, dashes="[4 4] 0")
    out.set_metadata(a.metadata or {})
    return out.tobytes(garbage=3, deflate=True)

def sheet_mode(kind):   # kind: LR / BILL
    return "1" if str(st.session_state.get("sheet_" + kind) or cfg(kind + "_SHEET", "2")) == "1" else "2"

def sheet_pdf(kind, pdf_bytes, other=None):
    if sheet_mode(kind) == "1":
        return pdf_bytes
    try:
        return two_up(pdf_bytes, other)
    except Exception as e:
        st.warning(f"Ek A4 par 2 nahi bana, poore A4 par hi bana hai: {e}")
        return pdf_bytes

def _sheet_cb(kind, wkey):
    v = st.session_state.get(wkey, "2"); st.session_state["sheet_" + kind] = v
    try:
        with db() as c:
            c.execute("insert or replace into settings values(?, ?)", (kind + "_SHEET", v))
    except Exception:
        pass

def sheet_choice(kind, wkey):
    st.session_state[wkey] = sheet_mode(kind)
    nm = "TCR (LR)" if kind == "LR" else "Bill"
    st.radio(f"Ek A4 par kitne {nm}?", ["2", "1"], key=wkey, horizontal=True, on_change=_sheet_cb, args=(kind, wkey),
             format_func=lambda v: f"2 {nm} (aadhe-aadhe A4 par)" if v == "2" else f"1 {nm} (poora A4)")

def _auto_dl(data, fname, mime="application/pdf"):
    """Save ke baad PDF apne aap download (browser mein)."""
    import streamlit.components.v1 as components, time as _t
    b64 = base64.b64encode(data).decode()
    components.html(f"""<!-- {_t.time()} --><script>
(function(){{ const s = atob("{b64}"); const a = new Uint8Array(s.length); for (let i = 0; i < s.length; i++) a[i] = s.charCodeAt(i);
let W = window; try {{ if (window.parent && window.parent.document) W = window.parent; }} catch (e) {{}}
const l = W.document.createElement("a"); l.href = W.URL.createObjectURL(new W.Blob([a], {{type: "{mime}"}})); l.download = {json.dumps(fname)};
l.style.display = "none"; W.document.body.appendChild(l); l.click(); setTimeout(() => l.remove(), 2000); }})();
</script>""", height=0)

def _defer_cb(key):
    """Button ka kaam agle run mein (taaza details ke saath) - taaki aakhri bhara box bhi save/PDF mein aaye."""
    st.session_state["_defer"] = key

def _run_defer(key, cb, args=(), dl=None):
    ss = st.session_state
    if dl is not None and ss.get("_autodl") == key:
        ss.pop("_autodl", None)
        _auto_dl(dl[0], dl[1])
        st.download_button("⬇️ PDF download na hui ho to yahan dabayein", dl[0], file_name=dl[1], mime="application/pdf",
                           use_container_width=True, key="again_" + key)
    if ss.get("_defer") != key:
        return
    ss.pop("_defer", None)
    for m in ("msg2", "bmsg"):
        ss.pop(m, None)
    _before = {k: ss[k] for k in list(ss.keys()) if str(k).startswith(("msg", "bmsg"))}
    g = globals()
    _ob = g.get("open_bill_cb")
    if _ob:   # bill page kholna agle run ki shuruaat mein (menu ban chuka hai)
        g["open_bill_cb"] = lambda no, *a, **k: ss.__setitem__("_open_bill_next", no)
    try:
        r = cb(*args)
    finally:
        if _ob:
            g["open_bill_cb"] = _ob
    ok = r is True or (r is None and any(str(k).startswith(("msg", "bmsg")) and isinstance(v, (tuple, list)) and v and v[0] == "success"
                                         and _before.get(k) is not v for k, v in ss.items()))
    if dl is not None and ok:
        ss["_autodl"] = key
    st.rerun()

def print_button(pdf_bytes, label="🖨️ Print", key="p", auto=False):
    """Button dabate hi browser ka Print dialog khulta hai (PDF chhupi frame mein load hoti hai).
    Mobile par PDF naye tab mein khulti hai, wahan se Share > Print karein."""
    import streamlit.components.v1 as components
    b64 = base64.b64encode(pdf_bytes).decode()
    components.html(f"""
<style>
 body{{margin:0;font-family:"Source Sans Pro",sans-serif}}
 button{{width:100%;height:40px;border-radius:8px;border:1px solid rgba(49,51,63,.25);background:#fff;
   font-size:15px;cursor:pointer;color:#31333F}}
 button:hover{{border-color:#ff4b4b;color:#ff4b4b}}
</style>
<button id="b">{label}</button>
<script>
const b64 = "{b64}";
function blobUrl(){{
  const bin = atob(b64); const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return URL.createObjectURL(new Blob([arr], {{type: "application/pdf"}}));
}}
document.getElementById("b").onclick = function(){{
  const url = blobUrl();
  if (/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent)) {{ window.open(url, "_blank"); return; }}
  let f = document.getElementById("pf");
  if (f) f.remove();
  f = document.createElement("iframe");
  f.id = "pf"; f.style.position = "fixed"; f.style.width = "1px"; f.style.height = "1px";
  f.style.border = "0"; f.style.opacity = "0"; f.src = url;
  f.onload = function(){{
    setTimeout(function(){{
      try {{ f.contentWindow.focus(); f.contentWindow.print(); }}
      catch (e) {{ window.open(url, "_blank"); }}
    }}, 300);
  }};
  document.body.appendChild(f);
}};
if ({'true' if auto else 'false'} && !/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent)) {{ document.getElementById("b").click(); }}
</script>""", height=44)

def pdf_to_png(pdf_bytes):
    try:
        try:
            import pymupdf as fz
        except ImportError:
            import fitz as fz
        doc = fz.open(stream=pdf_bytes, filetype="pdf")
        return doc[0].get_pixmap(dpi=140).tobytes("png")
    except Exception:
        return None

def _qr(text):
    """QR banata hai reportlab ke apne encoder se (koi extra library nahi chahiye)."""
    from reportlab.graphics.barcode import qrencoder
    q = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.L)
    q.addData(text)
    q.make()
    return q

def qr_matrix(text):
    q = _qr(text)
    n = q.getModuleCount()
    return [[bool(q.isDark(r, c)) for c in range(n)] for r in range(n)]

def qr_png(text, box=12, border=4):
    from PIL import Image
    m = qr_matrix(text)
    n = len(m)
    im = Image.new("1", ((n + 2 * border) * box,) * 2, 1)
    px = im.load()
    for r, row in enumerate(m):
        for c, v in enumerate(row):
            if v:
                for y in range((r + border) * box, (r + border + 1) * box):
                    for x in range((c + border) * box, (c + border + 1) * box):
                        px[x, y] = 0
    buf = io.BytesIO()
    im.convert("L").save(buf, "PNG")
    return buf.getvalue()

# ---------- PDF (white LR, original format) ----------
# Code string mein hai taaki Streamlit ka 'magic' har draw call ka None screen par na chhape.
_PDF_SRC = r'''
from reportlab.lib.utils import simpleSplit, ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
_HERE = os.path.dirname(os.path.abspath(__file__))
_P = lambda n: os.path.join(_HERE, n)
LOGO = _P("logo.png")           # Company Details se naya logo upload karein to MSL wale ki jagah ye lagega
SIGN = _P("signature.png")
STAMP = _P("stamp.png")         # rubber stamp (upload ki ho to bill par)
IS_MSL = lambda: re.sub(r"[^A-Z]", "", cfg("COMPANY_NAME").upper()) == "MSLOGISTICS"
FTYPES = [("TBB", "TO BE BILLED"), ("To Pay", "TO-PAY"), ("Paid", "PAID"), ("FOC", "FOC")]

def _img(c, path, x, y, w, h, anchor="c"):
    if os.path.exists(path):
        c.drawImage(ImageReader(path), x, y, w, h, preserveAspectRatio=True, anchor=anchor, mask="auto")

def _qr_draw(c, text, x, ytop, size):
    """QR: x, ytop = upar-baayan kona (points)."""
    mat = qr_matrix(text); n = len(mat); q = size / n
    c.setFillColorRGB(1, 1, 1); c.rect(x - 2, ytop - size - 2, size + 4, size + 4, stroke=0, fill=1)
    c.setFillColorRGB(0, 0, 0)
    for r_, row_ in enumerate(mat):
        k = 0
        while k < n:
            if row_[k]:
                e = k
                while e < n and row_[e]:
                    e += 1
                c.rect(x + k * q, ytop - (r_ + 1) * q, (e - k) * q, q + 0.06, stroke=0, fill=1)
                k = e
            else:
                k += 1

def make_pdf(d):
    """M.S. Logistics ki T.C.R. (Air / Road / Train Cargo Receipt) - chhapi hui copy ke naap par, A4 portrait."""
    AW, AH, K = 595.0, 842.0, 0.466
    OX, OY = (AW - 1200 * K) / 2 - 36 * K, 50 - 36 * K
    NAVY, INK = (0.15, 0.15, 0.42), (0, 0, 0)
    HB, HR = "Helvetica-Bold", "Helvetica"
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(AW, AH)); c.setTitle(f"TCR {d.get('lr_no', '')}")
    X = lambda x: OX + x * K
    Y = lambda y: AH - (OY + y * K)
    def T(x, y, s, sz=10, f=HB, rgb=NAVY, al="l", maxw=None, w=None):
        """w = chhapi copy mein text ki chaudai; maxw = isse zyada na phaile."""
        s = re.sub(r"\s+", " ", str(s or "")).strip()
        if not s:
            return
        while maxw and stringWidth(s, f, sz) > maxw * K and sz > 5:
            sz -= 0.25
        tw = stringWidth(s, f, sz); hs = 100.0
        if w or (maxw and tw > maxw * K):
            hs = 100.0 * (w or maxw) * K / tw
        tw = tw * hs / 100
        c.setFillColorRGB(*rgb)
        t = c.beginText(X(x) - (tw / 2 if al == "c" else tw if al == "r" else 0), Y(y))
        t.setFont(f, sz); t.setHorizScale(hs); t.textOut(s); c.drawText(t)
    V = lambda x, y, s, sz=11, al="l", maxw=None: T(x, y, s, sz, HB, INK, al, maxw)
    def L(x1, y1, x2, y2, w=1.0, dash=None):
        c.setStrokeColorRGB(*NAVY); c.setLineWidth(w); c.setDash(*(dash or []))
        c.line(X(x1), Y(y1), X(x2), Y(y2)); c.setDash()
    def RR(x1, y1, x2, y2, r=14, w=1.3):
        c.setStrokeColorRGB(*NAVY); c.setLineWidth(w)
        c.roundRect(X(x1), Y(y2), (x2 - x1) * K, (y2 - y1) * K, r * K, stroke=1, fill=0)
    try:
        dd = dt.date.fromisoformat(str(d.get("date"))).strftime("%d/%m/%Y")
    except ValueError:
        dd = str(d.get("date") or "")
    tot = lr_totals(d)
    show = bool(num(d.get("freight")) or num(d.get("pickup")))
    money = lambda v: inr(v) if v else ""
    for COPY in lr_copy_list():
        c.setFillColorRGB(1, 1, 1); c.rect(0, 0, AW, AH, fill=1, stroke=0)
        if COPY:
            T(636, 26, COPY, 9, al="c")
        c.setStrokeColorRGB(*NAVY); c.setLineWidth(1.3); c.rect(X(36), Y(1632), 1200 * K, 1596 * K, stroke=1, fill=0)
        # ---------- header ----------
        T(57, 99, "GSTIN: " + cfg("GSTIN") if cfg("GSTIN") else "", 14, w=440 if len(cfg("GSTIN")) == 15 else None, maxw=440)
        _img(c, LOGO if os.path.exists(LOGO) else _P("msl_blue.png"), X(538), Y(152), 190 * K, 94 * K)
        mob = [m.strip() for m in cfg("MOBILES").split(",") if m.strip()][:3]
        if mob:
            _img(c, _P("phone_blue.png"), X(986), Y(130), 38 * K, 56 * K)
        for i, m in enumerate(mob):
            T(1217, 77 + i * 37, m, 13.5, al="r", maxw=185)
        if IS_MSL():
            _img(c, _P("name_red.png"), X(76), Y(262), 1130 * K, 102 * K)
        else:
            T(636, 245, cfg("COMPANY_NAME").upper(), 38, "Times-Bold", al="c", maxw=1110)
        T(1190, 287, cfg("TAGLINE"), 13, "Times-BoldItalic", al="r", maxw=640)
        _img(c, _P("train_blue.png"), X(78), Y(408), 126 * K, 130 * K)
        T(634, 322, "Add.: " + cfg("COMPANY_ADDRESS").replace("\n", ", "), 11, al="c", maxw=850)
        T(634, 355, "Email : " + cfg("EMAIL") if cfg("EMAIL") else "", 11, al="c", maxw=850)
        RR(450, 371, 888, 417, 12, 1.1); T(669, 402, "AIR / ROAD / TRAIN CARGO  RECEIPT", 10.5, al="c", w=414)
        T(977, 418, "Date", 10.5); L(1027, 420, 1210, 420, 0.9, [2.2, 1.4]); V(1118, 414, dd, 12, "c")
        # ---------- parties ----------
        for y0, lab, who, ak, ct in ((468, "CONSIGNOR'S NAME & ADDRESS", "consignor", "cnor_addr", "frm"), (604, "CONSIGNEE'S NAME & ADDRESS", "consignee", "cnee_addr", "to")):
            T(71, y0, lab, 9.5, w=316)
            L(392, y0 + 2, 1210, y0 + 2, 0.9, [2.2, 1.4]); L(69, y0 + 69, 1210, y0 + 69, 0.9, [2.2, 1.4])
            nm = str(d.get(who) or "").strip()
            V(404, y0 - 5, nm if not nm or re.match(r"(?i)m/s", nm) else "M/s " + nm, 13, maxw=800)
            ad, city, g = str(d.get(ak) or "").replace("\n", ", ").strip(), str(d.get(ct) or "").strip(), str(d.get(who + "_gst") or "").strip()
            if city and city.lower() in ad.lower():
                city = ""
            cw = min(stringWidth(city.upper(), HB, 13) / K, 380) if city else 0
            V(1204, y0 + 62, city.upper(), 13, "r", 380)
            V(76, y0 + 62, "  |  ".join(x for x in (ad, "GSTIN: " + g if g else "") if x), 11, maxw=1120 - cw - (20 if cw else 0))
        # ---------- baayein khane ----------
        RR(57, 690, 322, 963)
        T(72, 722, "T.C.R. No.", 10.5); T(308, 780, d.get("lr_no"), 19, "Courier-Bold", INK, "r", 236)
        for y_, lab, k in ((811, "Challan No.", "challan"), (874, "G.P. No.", "gpno"), (939, "Inv. No.", "invoice")):
            T(72, y_, lab, 10.5)
            lw = stringWidth(lab, HB, 10.5) / K + 10
            V(72 + lw, y_, d.get(k), 11.5, maxw=242 - lw)
        RR(57, 982, 322, 1380)
        for i, s_ in enumerate(("GOODS ARE ACCEPTED FOR", "TRANSPORTATION SUBJECT", "TO THE CONDITIONS", "PRINTED OVERLEAF")):
            T(190, 1014 + i * 22, s_, 8.6, HR, al="c", maxw=246)
        _img(c, _P("train_blue.png"), X(80), Y(1294), 220 * K, 200 * K)
        for i, s_ in enumerate(("No enquiries will be entertained", "after expiry of 7 days from the", "date of Booking")):
            T(190, 1315 + i * 22, s_, 8.4, HR, al="c", maxw=246)
        RR(57, 1400, 322, 1467)
        val = str(d.get("value") or "").strip()
        if val:
            T(190, 1422, "Value (As declared)", 8.5, al="c"); V(190, 1454, val, 11.5, "c", 250)
        else:
            T(190, 1427, "Value", 10, al="c"); T(190, 1450, "(As declared)", 10, al="c")
        # ---------- table ----------
        RR(344, 700, 1205, 1467)
        L(344, 787, 1205, 787); L(815, 700, 815, 1467); L(985, 700, 985, 1467); L(815, 743, 985, 743)
        for y_ in (1175, 1232, 1287, 1341):
            L(815, y_, 1205, y_)
        L(344, 1287, 815, 1287); L(344, 1396, 1205, 1396)
        T(582, 750, "DESCRIPTION (Said to Contain)", 12, al="c", w=388)
        T(900, 730, "Weight", 10.5, al="c"); T(858, 773, "Actual", 10, al="c"); T(940, 773, "Charge", 10, al="c")
        T(1100, 730, "Freight", 10.5, al="c"); T(1002, 773, "Rs.", 10.5)
        # items: nag baayein khane mein, saamaan daayein
        items = d.get("items") or [{"packages": d.get("packages", ""), "packing": d.get("packing", ""), "descr": d.get("descr", "")}]
        extra = "  |  ".join(x for x in (f"Train / Vehicle: {d.get('truck')}" if d.get("truck") else "", f"PO: {d.get('po_no')}" if d.get("po_no") else "", str(d.get("notes") or "").strip()) if x)
        room, sz = 290.0, 13.5
        while True:
            st_ = sz * 1.22 / K
            wr = [simpleSplit(" ".join(x for x in (it["packing"], it["descr"]) if x), HB, sz, 345 * K) or [""] for it in items]
            need = sum(len(w_) for w_ in wr) * st_ + (len(items) - 1) * 8
            if need <= room or sz <= 6:
                break
            sz -= 0.5
        if need > room:
            cap = max(1, int((room / len(items) - 8) // st_)); wr = [w_[:cap] for w_ in wr]
        y = 794 + sz / K
        for it, w_ in zip(items, wr):
            V(396, y, it["packages"], sz, "c", 92)
            for ln in w_:
                V(460, y, ln, sz, maxw=348); y += st_
            y += 8
        yb = max(941, y - 4); L(448, 787, 448, yb); L(344, yb, 448, yb)
        if extra:
            for i, ln in enumerate(simpleSplit(extra, HR, 8.5, 278 * K)[:6]):
                T(356, 1165 + i * 20, ln, 8.5, HR, INK, maxw=284)
        try:
            _qr_draw(c, lr_qr_payload(d), X(646), Y(1096), 160 * K)
            T(726, 1276, "Scan to open TCR" if app_url() else "Scan for TCR details", 6.5, al="c")
        except Exception:
            pass
        V(858, 830, wtxt(d, "weight"), 10, "c", 76); V(940, 830, wtxt(d, "cweight"), 10, "c", 80)
        # ---------- freight, pickup, GST ----------
        V(1196, 832, "FOC" if d.get("ftype") == "FOC" and not num(d.get("freight")) else money(num(d.get("freight"))), 13, "r", 200)
        if num(d.get("rate")):
            T(1196, 862, "@ " + rate_txt(d), 8, HR, INK, "r", 200)
        if tot["adv"]:
            for y_, lab, v_ in ((1128, "Advance", tot["adv"]), (1158, "Balance", tot["topay"])):
                T(994, y_, lab, 8.5); V(1196, y_, inr(v_), 10, "r", 115)
        T(826, 1210, "Pickup Charges", 10.5, maxw=152); V(1196, 1212, money(num(d.get("pickup"))), 12, "r", 200)
        for y_, lab in ((1266, "SGST"), (1320, "CGST"), (1375, "IGST")):
            p_, a_ = tot[lab.lower() + "_pct"], tot[lab.lower()]
            T(826, y_, lab, 10.5); L(890, y_, 950, y_, 0.8, [0.9, 1.6]); T(954, y_, "%", 10.5)
            if show and p_:
                V(920, y_ - 3, f"{p_:g}", 10, "c", 60); V(1196, y_ + 2, inr(a_), 12, "r", 200)
        T(832, 1440, "Grand Total", 15.5, maxw=146); V(1196, 1443, money(tot["gross"]), 20, "r", 202)   # bada aur bold
        # ---------- e-way bill ----------
        T(354, 1316, "E WAY BILL No.", 10); L(356, 1376, 803, 1376, 0.9, [2.2, 1.4])
        ew = re.sub(r"\s+", "", str(d.get("ewaybill") or ""))
        V(580, 1370, " ".join(ew[i:i + 4] for i in range(0, len(ew), 4)) if re.fullmatch(r"\d{12}", ew) else d.get("ewaybill"), 14, "c", 440)
        # ---------- TO BE BILLED / TO-PAY / PAID / FOC ----------
        sep = stringWidth("  /  ", HB, 10); wd = [stringWidth(t_, HB, 10) for _k, t_ in FTYPES]
        x_ = (X(344) + X(815)) / 2 - (sum(wd) + 3 * sep) / 2
        for i, (k_, t_) in enumerate(FTYPES):
            on = d.get("ftype") == k_
            c.setFont(HB, 10); c.setFillColorRGB(*(INK if on else NAVY)); c.drawString(x_, Y(1438), t_)
            if on:
                c.setStrokeColorRGB(*INK); c.setLineWidth(1.4); c.roundRect(x_ - 4.5, Y(1438) - 5, wd[i] + 9, 18, 8, stroke=1, fill=0)
            x_ += wd[i]
            if i < 3:
                c.setFillColorRGB(*NAVY); c.drawString(x_, Y(1438), "  /  "); x_ += sep
        # ---------- neeche ----------
        T(632, 1518, "On Arrival of The Consignment At Destination", 12, al="c", w=605)
        T(632, 1557, "The Consignee Will Be Informed to Arrange Delivery.", 12, al="c", w=697)
        T(634, 1595, cfg("ROUTES"), 12.5, al="c", maxw=1062)
        if d.get("sign", True):
            _img(c, SIGN, X(1010), Y(1572), 200 * K, 92 * K)
        c.showPage()
    c.save()
    return buf.getvalue()
'''
exec(compile(_PDF_SRC, 'pdf_code', 'exec'), globals())

def prep_png(data, ink=None, max_w=700):
    """Logo/signature ki photo ko transparent PNG banata hai (light ya kaale background se)."""
    from PIL import Image, ImageFilter, ImageDraw
    im = Image.open(io.BytesIO(data))
    im.load()
    if im.width > 1100:
        im = im.resize((1100, int(im.height * 1100 / im.width)), Image.LANCZOS)
    if im.mode in ("RGBA", "LA") and im.getchannel("A").getextrema()[0] < 250:
        out = im.convert("RGBA")
    else:
        g = im.convert("L")
        mean = g.resize((1, 1), Image.BOX).getpixel((0, 0))
        if mean > 100:      # halka background (safed/copy ka kaagaz), gehri lakeer
            import numpy as np
            a = np.asarray(im.convert("RGB")).astype(np.float32)
            gg = a.mean(axis=2)
            gi = Image.fromarray(gg.astype(np.uint8))
            bg = np.asarray(gi.filter(ImageFilter.MaxFilter(23)).filter(ImageFilter.GaussianBlur(18))).astype(np.float32)
            al = np.clip((np.clip(bg - gg, 0, 255) - 38) / 45.0, 0, 1)
            al = al ** 0.7                               # halki lakeer thodi gehri
            strong = al > 0.8
            if ink:
                col = tuple(ink)                         # signature: tay kiya hua ink rang
            else:                                        # logo: photo ka apna rang (aam taur par kaala)
                col = tuple(int(x) for x in (np.median(a[strong], axis=0) if strong.sum() > 50 else (0, 0, 0)))
            out = Image.new("RGBA", im.size, col + (0,))
            out.putalpha(Image.fromarray((al * 255).astype(np.uint8)))
        else:               # kaala background, patli outline wali lakeer
            mask = g.point(lambda v: 255 if v > 8 else 0).filter(ImageFilter.MaxFilter(3))
            fl = mask.copy()
            ImageDraw.floodfill(fl, (0, 0), 128)
            filled = fl.point(lambda v: 0 if v == 128 else 255).filter(ImageFilter.MinFilter(3))
            alpha = filled.filter(ImageFilter.GaussianBlur(1.2))
            out = Image.new("RGBA", im.size, tuple(ink or (10, 25, 140)) + (0,))
            out.putalpha(alpha)
    box = out.getchannel("A").point(lambda v: 255 if v > 20 else 0).getbbox()
    if box:
        m = 6
        out = out.crop((max(0, box[0] - m), max(0, box[1] - m), min(out.width, box[2] + m), min(out.height, box[3] + m)))
    if out.width > max_w:
        out = out.resize((max_w, int(out.height * max_w / out.width)), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()

IMGS = {"logo": LOGO, "sign": SIGN, "stamp": STAMP}

def img_save(kind, png):
    with open(IMGS[kind], "wb") as f:
        f.write(png)
    if _sb():   # online: restart ke baad bhi rahe
        _sb_put(f"__IMG_{kind.upper()}__", base64.b64encode(png).decode())

@st.cache_resource(show_spinner=False)
def _restore_imgs():
    """Online app restart hone par logo / signature / stamp Supabase se wapas laao (app start par ek baar)."""
    if _sb():
        for kind, path in IMGS.items():
            v = _sb_get(f"__IMG_{kind.upper()}__")
            if v:
                with open(path, "wb") as f:
                    f.write(base64.b64decode(v))
    return True

try:
    _restore_imgs()
except Exception:
    pass   # Supabase abhi na mile to bhi app chale; agli baar phir koshish hogi

# ---------- WhatsApp par PDF bhejna (Meta WhatsApp Cloud API) ----------
def wa_ready():
    return bool(S.get("WA_TOKEN") and S.get("WA_PHONE_ID"))

def wa_number(raw):
    n = "".join(ch for ch in str(raw or "") if ch.isdigit())
    return "91" + n if len(n) == 10 else n

def send_wa(pdf_bytes, fname, to, caption, summary):
    """PDF ko WhatsApp par bhejta hai. WA_TEMPLATE ho to approved template (kabhi bhi chalta hai),
    warna seedha document (sirf tab jab samne wale ne pichhle 24 ghante mein business number ko message kiya ho)."""
    import requests
    ver = S.get("WA_API_VERSION", "v25.0")
    base = f"https://graph.facebook.com/{ver}/{S['WA_PHONE_ID']}"
    head = {"Authorization": "Bearer " + str(S["WA_TOKEN"])}
    r = requests.post(base + "/media", headers=head, timeout=60,
                      data={"messaging_product": "whatsapp", "type": "application/pdf"},
                      files={"file": (fname, pdf_bytes, "application/pdf")})
    if r.status_code >= 300:
        raise RuntimeError("PDF upload fail: " + r.text[:300])
    media_id = r.json()["id"]
    to = wa_number(to)
    if S.get("WA_TEMPLATE"):
        msg = {"messaging_product": "whatsapp", "to": to, "type": "template",
               "template": {"name": S["WA_TEMPLATE"], "language": {"code": S.get("WA_LANG", "en")},
                            "components": [
                                {"type": "header", "parameters": [{"type": "document", "document": {"id": media_id, "filename": fname}}]},
                                {"type": "body", "parameters": [{"type": "text", "text": summary}]}]}}
    else:
        msg = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, "type": "document",
               "document": {"id": media_id, "filename": fname, "caption": caption}}
    r = requests.post(base + "/messages", headers=head, json=msg, timeout=60)
    if r.status_code >= 300:
        raise RuntimeError(r.text[:400])
    return r.json()

def wa_after_download(pdf_bytes, fname, to, caption, summary):
    try:
        send_wa(pdf_bytes, fname, to, caption, summary)
        st.session_state["msg2"] = ("success", f"PDF WhatsApp par {wa_number(to)} ko bhej diya gaya.")
    except Exception as e:
        st.session_state["msg2"] = ("error", f"WhatsApp par nahi gaya: {e}")

MIME = {"wav": "audio/wav", "mp3": "audio/mp3", "m4a": "audio/aac", "aac": "audio/aac",
        "ogg": "audio/ogg", "opus": "audio/ogg", "oga": "audio/ogg", "flac": "audio/flac"}

def do_fill():
    ss = st.session_state
    text = ss.get("spoken", "").strip()
    g = ss.get("audio_gen", 0)
    up, mic = ss.get(f"upl_{g}"), ss.get(f"mic_{g}")
    src = up or mic
    try:
        if not (S.get("GEMINI_API_KEY") or S.get("ANTHROPIC_API_KEY")):
            ss["msg"] = ("error", "API key nahi mili. .streamlit/secrets.toml mein GEMINI_API_KEY daalein, phir app dobara chalayein. Tab tak form haath se bhar sakte hain.")
            return
        if src is not None:
            data = src.getvalue()
            h = hash(data)
            if ss.get("last_audio") != h or not text:
                ext = (src.name.rsplit(".", 1)[-1].lower() if up else "wav")
                mime = MIME.get(ext, "audio/wav")
                fname = "voice." + ("ogg" if ext in ("opus", "oga") else ext)
                ss["spoken"] = text = transcribe(data, mime, fname)
                ss["last_audio"] = h
        if not text:
            ss["msg"] = ("warning", "Pehle bolein, audio file upload karein ya likhein.")
            return
        filled = apply(extract(text))
        empty = [LABEL[k] for k in CORE_KEYS if not ss["f_" + k]]
        if not get_items(ss):
            empty.insert(0, "Items")
        if filled:
            m = f"{len(filled)} field bhare: " + ", ".join(filled) + "."
            if empty:
                m += " Baaki haath se bharein: " + ", ".join(empty) + "."
            ss["msg"] = ("success", m + " Check karke theek karein.")
        else:
            ss["msg"] = ("warning", "Awaaz/text mein koi field nahi mila. Form haath se bhar sakte hain, ya dobara bolkar dekhein.")
    except Exception as e:
        ss["msg"] = ("error", f"Error: {e}")

def add_item():
    if st.session_state["n_items"] < MAXI:
        st.session_state["n_items"] += 1

def del_item():
    n = st.session_state["n_items"]
    if n > 1:
        for p in ("ipk", "ipack", "idesc"):
            st.session_state[f"f_{p}_{n - 1}"] = ""
        st.session_state["n_items"] = n - 1

def _lr_key_del(key):
    """Edit mein LR ka number badla (ya purane number mein space tha) to purani entry hatao."""
    sb = _sb()
    if sb:
        import requests
        _chk(requests.delete(sb[0] + "/rest/v1/" + SB_TABLE, headers=sb[1], params={"lr_no": "eq." + str(key)}, timeout=20))
    else:
        with db() as c:
            c.execute("delete from lr where lr_no=?", (str(key),))
    st.cache_data.clear()


def save_current(d, auto=False):
    """LR ko save/update karta hai. auto=True: PDF download par apne aap."""
    ss = st.session_state
    no = str(d.get("lr_no", "")).strip()
    d = dict(d, lr_no=no)   # LR number ke aage-peeche ka space hata do
    _old_edit = ss.get("edit_lr")
    if not no or not d["consignor"] or not d["consignee"]:
        ss["msg2"] = ("warning" if auto else "error", "LR No, Consignor aur Consignee zaroori hain" + (" - isliye LR save nahi hua." if auto else "."))
        return False
    try:
        if lr_exists(no) and _norm_no(_old_edit) != _norm_no(no):
            ss["msg2"] = ("error", f"LR {no} pehle se saved hai, naya save nahi hua. LR number badlein, ya 'Saved LR' se use edit karein.")
            return False
        was = _norm_no(_old_edit) == _norm_no(no)
        lr_save(d)
        if str(_old_edit or "").strip() and str(_old_edit) != no:   # number badla / purane mein space tha
            try:
                _lr_key_del(_old_edit)
            except Exception:
                pass
        ss["edit_lr"] = no
        ss["msg2"] = ("success", f"LR {no} " + ("update ho gaya." if was else "save ho gaya."))
        return True
    except Exception as e:
        ss["msg2"] = ("error", f"LR save nahi hua: {e}")
        return False

def lr_save_problem(d):
    """LR save kyun nahi ho sakta (khaali = sab theek). Isse PDF/Print button tabhi chalte hain jab LR save ho."""
    no = str(d.get("lr_no", "") or "").strip()
    miss = [n for n, v in (("LR No", no), ("Consignor", d.get("consignor")), ("Consignee", d.get("consignee"))) if not str(v or "").strip()]
    if miss:
        return ", ".join(miss) + " bharna zaroori hai."
    if _norm_no(no) in lr_numbers() and str(st.session_state.get("edit_lr") or "").strip() != no:
        return f"LR {no} pehle se saved hai. Naya LR number daalein, ya 'Saved LR' se use Edit karein."
    return ""

def save_print_cb(d):
    """Save + Print: pehle LR save, phir print khulega."""
    if save_current(d):
        st.session_state["do_print_lr"] = True

def dl_cb(d, *wa):
    save_current(d, auto=True)
    if wa:
        wa_after_download(*wa)

def edit_lr_cb(d):
    for _pick_clear_ in ("consignor", "consignee", "frm", "to"):
        st.session_state["pick_" + _pick_clear_] = None
    ss = st.session_state
    for k in KEYS:
        ss["f_" + k] = str(d.get(k, "") or "")
    items = d.get("items") or []
    ss["n_items"] = max(1, min(len(items), MAXI))
    for i in range(MAXI):
        it = items[i] if i < len(items) else {}
        ss[f"f_ipk_{i}"] = str(it.get("packages", "") or "")
        ss[f"f_ipack_{i}"] = str(it.get("packing", "") or "")
        ss[f"f_idesc_{i}"] = str(it.get("descr", "") or "")
    ss["f_ftype"] = d.get("ftype") if d.get("ftype") in ("TBB", "To Pay", "Paid", "FOC") else "TBB"
    ss["f_weight"] = wtxt(d, "weight")
    ss["f_sign"] = bool(d.get("sign", True))
    gm = gst_master()
    ss["f_cnor_gst"] = d.get("consignor_gst") or gm.get(_pkey(d.get("consignor")), "")
    ss["f_cnee_gst"] = d.get("consignee_gst") or gm.get(_pkey(d.get("consignee")), "")
    ss["f_gst_type"] = d.get("gst_type") if d.get("gst_type") in GST_TYPES else "AUTO"
    ss["f_runit"] = d.get("runit") if d.get("runit") in RATE_UNITS else "PKG"
    try:
        ss["f_date"] = dt.date.fromisoformat(str(d.get("date")))
    except ValueError:
        ss["f_date"] = dt.date.today()
    ss["edit_lr"] = d["lr_no"]
    ss["page"] = "Naya LR"

def _lr_rate_cb():
    """Form: Nag / weight / rate / unit badla to Freight apne aap. KG-MT mein Charge weight ho to usi par, warna Actual par."""
    ss = st.session_state
    pk = items_summary(get_items(ss))[0]
    w, wu = parse_wt(ss.get("f_cweight") or ss.get("f_weight", ""))
    a = rate_amount(pk if ss.get("f_runit") == "PKG" else (w or ""), ss.get("f_rate"), ss.get("f_runit"))
    if a is not None:
        ss["f_freight"] = f"{a:.2f}".rstrip("0").rstrip(".")

@st.fragment
def _party_block():
    """Consignor/Consignee aur From/To: dropdown chunne par sirf ye hissa dobara chalta hai - jaldi select hota hai."""
    for who, gk in (("consignor", "f_cnor_gst"), ("consignee", "f_cnee_gst")):
        _pn = party_names()
        # dropdown hamesha dikhe - list khaali ho tab bhi
        st.selectbox(f"📋 Saved {who} chunein", _pn, index=None, key="pick_" + who,
                     placeholder="Naam type karke dhoondhein, ya neeche naya naam likhein" if _pn
                                 else "Abhi khaali - LR save karte hi naam yahan aa jaayenge",
                     on_change=_party_pick_cb, args=(who,))
        n1, n2 = st.columns([2, 1])
        n1.text_input(who.capitalize(), key="f_" + who, on_change=_party_gst_cb, args=(who,))
        n2.text_input(f"{who.capitalize()} GSTIN", key=gk, on_change=_gst_upper_cb, args=(gk,),
                      placeholder="ek baar daalne par yaad rahega")
        g = str(st.session_state.get(gk, "")).strip()
        if g and not GSTIN_RE.match(g):
            n2.caption("⚠️ GSTIN sahi nahi lag raha (15 akshar, jaise 09ABVFM9132D1ZU)")
        ak = "f_cnor_addr" if who == "consignor" else "f_cnee_addr"
        st.text_input(f"{who.capitalize()} Address (na ho to khaali - shehar From / To se aata hai)", key=ak)
    c1, c2 = st.columns(2)
    _pl = place_names()
    for col_, k, lab in ((c1, "frm", "From"), (c2, "to", "To")):
        col_.selectbox(f"📋 Saved {lab} chunein", _pl, index=None, key="pick_" + k,
                       placeholder="Jagah type karke dhoondhein" if _pl else "Abhi khaali - LR save hote hi aayega",
                       on_change=_place_pick_cb, args=(k,))
        col_.text_input(lab, key="f_" + k)
    _okp = all(str(st.session_state.get("f_" + _w) or "").strip() for _w in ("consignor", "consignee"))
    if not st.session_state.get("_pb_full") and st.session_state.get("_pb_okp") != _okp:
        st.session_state["_pb_okp"] = _okp
        st.rerun()   # dono party bhar gaye/khaali hue: poora page taaza (Save button chalu/band)
    st.session_state["_pb_okp"] = _okp

def reset_form():
    for _pick_clear_ in ("consignor", "consignee", "frm", "to"):
        st.session_state["pick_" + _pick_clear_] = None
    st.session_state["edit_lr"] = None
    st.session_state["n_items"] = 1
    for i in range(MAXI):
        for p in ("ipk", "ipack", "idesc"):
            st.session_state[f"f_{p}_{i}"] = ""
    for k in KEYS:
        st.session_state["f_" + k] = ""
    st.session_state["f_ftype"] = "TBB"
    st.session_state["f_cnor_gst"] = ""; st.session_state["f_cnee_gst"] = ""
    st.session_state["f_runit"] = "PKG"; st.session_state["f_gst_type"] = "AUTO"; st.session_state["f_gstpct"] = cfg("GST_RATE")
    st.session_state["spoken"] = ""
    st.session_state["last_audio"] = None
    # mic recording aur upload ki hui file bhi hatao: naya key = naya khaali widget
    _g = st.session_state.get("audio_gen", 0)
    for _k in (f"mic_{_g}", f"upl_{_g}"):
        st.session_state.pop(_k, None)
    st.session_state["audio_gen"] = _g + 1

# ---------- BILL / INVOICE (har LR ka ek bill, GST invoice format) ----------
GST_STATES = {"01": "Jammu & Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand",
    "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura", "17": "Meghalaya",
    "18": "Assam", "19": "West Bengal", "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh",
    "24": "Gujarat", "26": "Dadra & Nagar Haveli and Daman & Diu", "27": "Maharashtra", "29": "Karnataka", "30": "Goa",
    "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry", "35": "Andaman & Nicobar Islands",
    "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh", "97": "Other Territory"}
TAX_OPTS = {   # FCM: GST bill mein judega | RCM: party khud bharegi (total mein nahi) | NONE: GST nahi
    "FCM18": "GST 18%", "FCM5": "GST 5%", "RCM5": "RCM 5% (party bharegi)", "NONE": "Non GST"}

def tax_mode(v):
    v = str(v or "")
    return v if v in TAX_OPTS else "FCM18"

def state_of(gstin, fallback=""):
    """GSTIN ke pehle 2 ank se state code. Na ho to fallback code."""
    g = str(gstin or "").strip()
    code = g[:2] if len(g) >= 2 and g[:2].isdigit() else str(fallback or "")
    return code, GST_STATES.get(code, "")

def inr(x):
    """Indian style: 1,23,456.00"""
    v = round(float(x or 0) + 1e-9, 2)
    neg = v < 0; v = abs(v)
    whole, dec = f"{v:.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        whole = head + "," + tail
    return ("-" if neg else "") + whole + "." + dec

_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
         "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]
def _w99(n):
    return _ONES[n] if n < 20 else (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else ""))
def _w999(n):
    h, r = divmod(n, 100)
    return ((_ONES[h] + " Hundred" + (" " if r else "")) if h else "") + (_w99(r) if r else "")
def words_in(n):
    n = int(n)
    if n == 0:
        return "Zero"
    out = []
    for div, name in ((10 ** 7, "Crore"), (10 ** 5, "Lakh"), (1000, "Thousand")):
        q, n = divmod(n, div)
        if q:
            out.append((words_in(q) if q > 99 else _w99(q)) + " " + name)
    if n:
        out.append(_w999(n))
    return " ".join(out)
def amount_words(x):
    v = round(float(x or 0) + 1e-9, 2)
    r, p = int(v), int(round((v - int(v)) * 100))
    return "INR " + words_in(r) + (f" and {words_in(p)} paise" if p else "") + " Only"

def tax_calc(b):
    """Bill ka hisaab. State alag = IGST, UP ka party = CGST + SGST. Grand total poore rupaye mein (Round Off alag line)."""
    mode = tax_mode(b.get("tax")); rate = 0 if mode == "NONE" else int(mode[3:])
    taxable = round(num(b.get("amount")), 2)
    igst = (b.get("buyer_state") or "") != (state_of(cfg("GSTIN"), "09")[0] or "09")
    r = split_gst(taxable, rate if mode.startswith("FCM") else 0, igst)
    r["tax"] = round(r["cgst"] + r["sgst"] + r["igst"], 2)
    raw = round(taxable + r["tax"], 2)
    r.update(taxable=taxable, rate=rate, is_igst=igst, rcm=rate if mode.startswith("RCM") else 0, grand=float(int(raw + 0.5)))
    r["round"] = round(r["grand"] - raw, 2)
    return r

def bill_words(x):
    return re.sub(r"^INR ", "", amount_words(x)).upper()

def bill_date(x):
    try:
        return dt.date.fromisoformat(str(x)).strftime("%d/%m/%Y")
    except ValueError:
        return str(x or "")

def fmt_d(x):
    try:
        return dt.date.fromisoformat(str(x)).strftime("%d-%b-%y")
    except ValueError:
        return str(x or "")

# ---- chhoti key-value jagah (online: Supabase special row, laptop: settings) ----
def kv_get(key):
    sb = _sb()
    if sb:
        import requests
        r = requests.get(sb[0] + f"/rest/v1/{SB_TABLE}?select=data&lr_no=eq.{key}", headers=sb[1], timeout=20)
        _chk(r)
        rows = r.json()
        return rows[0]["data"] if rows else ""
    with db() as c:
        r = c.execute("select v from settings where k=?", (key,)).fetchone()
    return r[0] if r and r[0] else ""

def kv_set(key, val):
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        r = requests.post(sb[0] + "/rest/v1/" + SB_TABLE + "?on_conflict=lr_no", headers=h, timeout=20,
                          json={"lr_no": key, "data": val, "updated": "2000-01-01T00:00:00Z"})
        _chk(r)
        return
    with db() as c:
        c.execute("insert or replace into settings values(?,?)", (key, val))

PARTY_KEY = "__BILL_PARTIES__"
def bill_parties():
    try:
        return json.loads(kv_get(PARTY_KEY) or "{}")
    except Exception:
        return {}

def bill_party_save(name, addr, gstin, state, tax):
    if not str(name).strip():
        return
    p = bill_parties()
    rec = dict(p.get(_pkey(name), {}))
    rec.update({"name": str(name).strip(), "addr": addr, "gstin": str(gstin or "").strip().upper(), "state": state, "tax": tax})
    p[_pkey(name)] = rec
    kv_set(PARTY_KEY, json.dumps(p, ensure_ascii=False)); party_names.clear(); place_names.clear()

def bill_party_delete(name):
    p = bill_parties()
    if p.pop(_pkey(name), None) is not None:
        kv_set(PARTY_KEY, json.dumps(p, ensure_ascii=False)); party_names.clear(); place_names.clear()

def bill_numbers(skip_lr=None, rows=None):
    out = {}
    try:
        for x in (rows if rows is not None else lr_all(True)):
            b = x.get("bill") or {}
            if b.get("inv_no") and _norm_no(x["lr_no"]) != _norm_no(skip_lr):
                out[_norm_no(b["inv_no"])] = x["lr_no"]
    except Exception:
        pass
    return out

def next_bill_no():
    pre = cfg("BILL_PREFIX")
    try:
        start = int(cfg("BILL_START", "1") or 1)
    except ValueError:
        start = 1
    best = None   # sabse bada (aakhri) bill number - prefix chahe jo ho
    for k in bill_numbers():
        m = re.search(r"(\d+)$", k)
        if m and (best is None or int(m.group(1)) > best[0]):
            best = (int(m.group(1)), k[:m.start()], len(m.group(1)))
    if best is None or best[0] < start:
        return f"{pre}{start}"
    n, p, w = best   # jaise aakhri 234 tha to 235 (aage ke 0 bhi wahi rahenge: 009 -> 010)
    return f"{p}{str(n + 1).zfill(w)}"

def _plain(x):
    return f"{x:.2f}".rstrip("0").rstrip(".") if x else ""

def lr_line(d, buyer=None):
    """Ek TCR se bill ki line. Description = doosri party ka naam (jiske naam bill hai uske alawa)."""
    cn, ce = str(d.get("consignor", "") or ""), str(d.get("consignee", "") or "")
    pk = items_summary(d.get("items") or [])[0]
    u = d.get("runit") if d.get("runit") in RATE_UNITS else "PKG"
    return {"lr_no": str(d.get("lr_no", "")), "date": str(d.get("date", "")), "descr": (ce if buyer and _pkey(buyer) == _pkey(cn) else cn).upper(),
            "train": str(d.get("truck", "") or "") or cfg("TRAIN"), "pkgs": pk, "weight": wtxt(d, "cweight") or wtxt(d, "weight"),
            "rate": str(d.get("rate", "") or ""), "runit": u, "amount": _plain(num(d.get("freight"))), "pickup": _plain(num(d.get("pickup")))}

RATE_UNITS = {"PKG": "Per Nag (Pkg)", "KG": "Per KG", "MT": "Per MT", "FIXED": "Fixed"}

def rate_txt(x):
    """Bill par rate: jaise '850.00/MT' ya '2.50/KG'; rate na ho to khaali."""
    r = num(x.get("rate"))
    if not r:
        return ""
    u = str(x.get("runit") or "").upper()
    return inr(r) + (f"/{u}" if u in ("MT", "KG", "PKG") else "")

def rate_amount(qty, rate, unit):
    """Quantity x Rate (MT/KG badal kar). Fixed ho to rate hi amount. Na bane to None."""
    r = num(rate)
    if not r:
        return None
    unit = str(unit or "").upper()
    if unit == "FIXED":
        return round(r, 2)
    if unit == "PKG":
        return round(num(qty) * r, 2) if num(qty) else None
    m = re.match(r"\s*([\d,]*\.?\d+)\s*([A-Za-z]*)", str(qty or ""))
    if not m:
        return None
    q = float(m.group(1).replace(",", "")); qu = m.group(2).upper()
    if qu == "MT" and unit == "KG":
        q *= 1000
    elif qu == "KG" and unit == "MT":
        q /= 1000
    return round(q * r, 2)

def bill_lines(d, b):
    return [x for x in (b.get("lines") or []) if isinstance(x, dict)] or [lr_line(d, b.get("buyer"))]

def wt_kgs(text):
    """Weight ko KGS mein: '2 MT' -> 2000, '500 KG' -> 500, Fixed/khaali -> 0."""
    t, u = parse_wt(text)
    m = re.search(r"\d+(?:\.\d+)?", t)
    return float(m.group(0)) * (1000 if " MT" in t.upper() else 1) if m else 0.0

def bill_rows(d, b):
    """Bill par chhapne wali lines: har TCR ka bhaada, aur Pickup Charges ho to uski alag line."""
    out = []
    for x in bill_lines(d, b):
        kg = wt_kgs(x.get("weight")); r = num(x.get("rate"))
        amt = num(x.get("amount"))
        if amt or not num(x.get("pickup")):
            out.append({"date": x.get("date", ""), "lr_no": x.get("lr_no", ""), "descr": x.get("descr", ""), "train": x.get("train", ""), "pkgs": x.get("pkgs", ""),
                        "kgs": kg, "weight": f"{kg:.2f} KGS", "rate": inr(r) if r else "", "amount": amt})
        if num(x.get("pickup")):
            out.append({"date": x.get("date", ""), "lr_no": x.get("lr_no", ""), "descr": "PICKUP CHARGES", "train": x.get("train", ""), "pkgs": "1",
                        "kgs": 0.0, "weight": "0.00 KGS", "rate": inr(num(x["pickup"])), "amount": num(x["pickup"])})
    return out

def bill_period(dates):
    """TCR ki dates se bill ka From - To: pehli TCR ke mahine ki 1 tareekh se aakhri TCR tak."""
    ds = []
    for x in dates:
        try:
            ds.append(dt.date.fromisoformat(str(x)))
        except ValueError:
            pass
    ds = ds or [dt.date.today()]
    return min(ds).replace(day=1), max(ds)

def _bill_defaults_lr(d):
    """TCR se bill ke shuru ke details."""
    a, z = bill_period([d.get("date")])
    to = "Consignee" if d.get("ftype") == "To Pay" else "Consignor"
    buyer = d.get(to.lower(), "")
    return {"lines": [lr_line(d, buyer)], "lrs": [str(d.get("lr_no", ""))], "inv_no": next_bill_no(), "inv_date": str(dt.date.today()), "bill_to": to,
            "buyer": buyer, "per_from": str(a), "per_to": str(z), "hsn": cfg("HSN"), "remarks": "", "sign": True}

def bill_defaults(d, *a, **k):
    """LR se bill ke shuru ke details (bina LR ho to sab khaali)."""
    b = _bill_defaults_lr(d, *a, **k)
    if is_nolr(d):
        if str(b.get("inv_no", "")).startswith(NOLR_PRE):   # bill no. LR no. se banta tha - bina LR mein naya number
            try:
                _u = {str((x.get("bill") or {}).get("inv_no", "")).strip().upper() for x in lr_all(True)}
            except Exception:
                _u = set()
            _n = 1
            while f"B-{_n}" in _u:
                _n += 1
            b["inv_no"] = f"B-{_n}"
        for k_ in ("buyer", "shipto", "dn", "disp_doc", "through", "dest", "vehicle", "descr", "qty", "amount", "rate", "lading"):
            if k_ in b:
                b[k_] = ""
        if "bill_to" in b:
            b["bill_to"] = "Doosri party"
        b["lines"] = [{"lr_no": d["lr_no"], "descr": "", "qty": "", "rate": "", "runit": "FIXED", "amount": ""}]
        b["lrs"] = [d["lr_no"]]
    return b

BANK_FIELDS = [("BANK_HOLDER", "A/c Holder (QR mein yahi naam jaata hai)", ""),
               ("BANK_NAME", "Bank ka naam", ""),
               ("BANK_BRANCH", "Branch", ""),
               ("BANK_AC", "Bank A/c No.", ""),
               ("BANK_IFSC", "IFSC Code", ""),
               ("UPI_ID", "UPI ID (ho to QR isi par payment lega; khaali = A/c No. + IFSC par)", "")]
QR_MODES = {"PAY": "Payment QR (bill ka amount bhara hua)", "PAY0": "Payment QR (amount party khud bhare)",
            "TEXT": "Sirf bank details ka text (camera se scan)", "OFF": "QR na chhape"}

def bank_qr_payload(b, grand):
    """Bank details ka QR. PAY: UPI link (UPI ID, warna A/c No. + IFSC wala UPI address). TEXT: bank details ka text."""
    from urllib.parse import quote
    mode = cfg("BANK_QR", "PAY")
    ac, ifsc, holder = re.sub(r"\D", "", cfg("BANK_AC")), re.sub(r"\s", "", cfg("BANK_IFSC")).upper(), cfg("BANK_HOLDER") or cfg("COMPANY_NAME")
    upi = re.sub(r"\s", "", cfg("UPI_ID"))
    if mode == "OFF":
        return "", ""
    if mode != "TEXT":
        pa = upi or (f"{ac}@{ifsc}.ifsc.npci" if ac and ifsc else "")
        if not pa:
            return "", ""
        s = f"upi://pay?pa={pa}&pn={quote(holder)}&cu=INR&tn={quote('Bill ' + str(b.get('inv_no') or ''), safe='')}"
        if mode == "PAY" and grand > 0:
            s += f"&am={grand:.2f}"
        return s, "SCAN & PAY"
    rows = [("A/c Name", holder), ("Bank", cfg("BANK_NAME")), ("Branch", cfg("BANK_BRANCH")), ("A/c No", cfg("BANK_AC")), ("IFSC", ifsc), ("UPI", upi)]
    return ("\n".join(f"{k}: {v}" for k, v in rows if v), "BANK DETAILS") if ac or upi else ("", "")

ROWS_PER_PAGE = 19

def make_bill_pdf(d, b):
    """M.S. Logistics ka TAX INVOICE - unke bill ke naap par, A4. Lines zyada hon to agla page."""
    AW, AH, K = 595.0, 842.0, 0.64
    OX, OY = (AW - 875 * K) / 2 - 70 * K, 28 - 35 * K
    BL, TB, TR, HB = (0, 0, 0), "Times-Bold", "Times-Roman", "Helvetica-Bold"
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(AW, AH)); c.setTitle(f"Invoice {b.get('inv_no', '')}")
    X = lambda x: OX + x * K
    Y = lambda y: AH - (OY + y * K)
    def T(x, y, s, sz=9.5, f=TB, al="l", maxw=None, w=None):
        s = re.sub(r"\s+", " ", str(s or "")).strip()
        if not s:
            return
        while maxw and stringWidth(s, f, sz) > maxw * K and sz > 5.5:
            sz -= 0.25
        tw = stringWidth(s, f, sz); hs = 100.0
        if w or (maxw and tw > maxw * K):
            hs = 100.0 * (w or maxw) * K / tw
        tw = tw * hs / 100
        c.setFillColorRGB(*BL)
        t = c.beginText(X(x) - (tw / 2 if al == "c" else tw if al == "r" else 0), Y(y))
        t.setFont(f, sz); t.setHorizScale(hs); t.textOut(s); c.drawText(t)
    def L(x1, y1, x2, y2, w=0.9):
        c.setStrokeColorRGB(*BL); c.setLineWidth(w); c.line(X(x1), Y(y1), X(x2), Y(y2))
    tc = tax_calc(b); rows = bill_rows(d, b)
    pages = [rows[i:i + ROWS_PER_PAGE] for i in range(0, len(rows), ROWS_PER_PAGE)] or [[]]
    CX = [70, 112, 189, 256, 502, 607, 663, 707, 796, 871, 944]
    mid = lambda i: (CX[i] + CX[i + 1]) / 2
    copies = [x.strip().upper() for x in cfg("BILL_COPIES").split(",") if x.strip()] or [""]
    for COPY in copies:
        for pn, part in enumerate(pages, 1):
            last = pn == len(pages)
            c.setStrokeColorRGB(*BL); c.setLineWidth(1.3); c.rect(X(70), Y(1262), 874 * K, 1227 * K, stroke=1, fill=0)
            if COPY:
                T(944, 29, COPY, 7.5, al="r")
            # ---------- header ----------
            T(508, 50, "TAX INVOICE", 10.5, al="c"); c.setLineWidth(0.7); w_ = stringWidth("TAX INVOICE", TB, 10.5) / 2; c.line(X(508) - w_, Y(52.5), X(508) + w_, Y(52.5))
            T(101, 60, "PAN No: " + cfg("PAN") if cfg("PAN") else "", 13, HB, maxw=300)
            T(100, 83, "GSTIN: " + cfg("GSTIN") if cfg("GSTIN") else "", 12.5, HB, maxw=300)
            _img(c, LOGO if os.path.exists(LOGO) else _P("msl_black.png"), X(453), Y(120), 133 * K, 54 * K)
            mob = [m.strip() for m in cfg("MOBILES").split(",") if m.strip()][:3]
            if mob:
                _img(c, _P("phone_black.png"), X(783), Y(111), 24 * K, 32 * K)
            for i, m in enumerate(mob):
                T(932, 82 + i * 20.5, m, 11.5, HB, "r", 118)
            _img(c, _P("train_black.png"), X(104), Y(216), 132 * K, 120 * K)
            if IS_MSL():
                _img(c, _P("name_red.png"), X(256), Y(194), 636 * K, 62 * K)
            else:
                T(570, 185, cfg("COMPANY_NAME").upper(), 34, TB, "c", 630)
            T(516, 236, "Add.: " + cfg("COMPANY_ADDRESS").replace("\n", ", "), 12, HB, "c", 640)
            T(516, 259, "Email : " + cfg("EMAIL") if cfg("EMAIL") else "", 11.5, HB, "c", 640)
            L(70, 270, 944, 270); L(70, 306, 944, 306); L(696, 306, 696, 416)
            T(82, 294, f"Bill No.  {b.get('inv_no', '')}", 10.5, maxw=560)
            T(680, 294, "Date", 10.5); T(722, 294, bill_date(b.get("inv_date")), 10.5, TR)
            T(927, 290, f"Page {pn} of {len(pages)}", 9.5, TR, "r")
            # ---------- party ----------
            nm = str(b.get("buyer") or "").strip()
            T(82, 328, nm if not nm or re.match(r"(?i)m/s", nm) else "M/s " + nm, 11.5, maxw=600)
            ad = simpleSplit(re.sub(r"\s*\n\s*", "\n", str(b.get("buyer_addr") or "").strip()), TR, 10, 605 * K)
            if len(ad) > 2:
                ad = simpleSplit(re.sub(r"\s*\n\s*", ", ", str(b.get("buyer_addr") or "").strip()), TR, 9, 605 * K)
                ad = ad[:1] + ([" ".join(ad[1:])] if len(ad) > 1 else [])
            for i, ln in enumerate(ad[:2]):
                T(79, 350 + i * 19.5, ln, 10, TR, maxw=608)
            g = str(b.get("buyer_gstin") or "").strip().upper(); code = b.get("buyer_state") or ""
            T(79, 389, f"State : {GST_STATES[code].upper()}  State Code {code}" if code in GST_STATES else "", 10, TR, maxw=605)
            T(79, 409, "GSTIN No : " + (g or "Unregistered"), 10, TR)
            T(398, 409, "PAN No : " + g[2:12] if len(g) == 15 else "", 10, TR)
            T(700, 332, "From :", 10); T(748, 332, bill_date(b.get("per_from")), 9, TR)
            T(941, 332, bill_date(b.get("per_to")), 9, TR, "r"); T(941 - stringWidth(bill_date(b.get("per_to")), TR, 9) / K - 6, 332, "To :", 10, al="r")
            T(820, 409, cfg("UDYAM"), 10, TR, "c", 240)
            # ---------- table ----------
            L(70, 416, 944, 416); L(70, 456, 944, 456)
            for x_ in CX[1:-1]:
                if x_ != 502:
                    L(x_, 416, x_, 930)
            L(502, 416, 502, 930)
            for i, h in enumerate((("S.", "No."), ("Date",), ("TCR", "No."), None, ("Train",), ("HSN", "Code"), ("Pkgs",), ("Weight",), ("Rate/Kgs.",))):
                for j, s_ in enumerate(h or ()):
                    T(mid(i), 433 + j * 19, s_, 10, al="c", maxw=CX[i + 1] - CX[i] - 4)
            T(261, 434, "Description", 10); T(940, 433, "Total", 10, al="r")
            for i, r in enumerate(part):
                y = 456 + i * 22.6; yt = y + 15.5
                L(70, y + 22.6, 944, y + 22.6, 0.7)
                for ci, v in ((0, str((pn - 1) * ROWS_PER_PAGE + i + 1)), (1, bill_date(r["date"])), (2, r["lr_no"]), (4, r["train"]), (5, b.get("hsn")), (6, r["pkgs"])):
                    T(mid(ci), yt, v, 9.5, TR, "c", CX[ci + 1] - CX[ci] - 5)
                T(261, yt, r["descr"], 9.5, TR, maxw=238)
                T(791, yt, r["weight"], 9.5, TR, "r", 82); T(866, yt, r["rate"], 9.5, TR, "r", 68); T(940, yt, f"{r['amount']:.2f}", 9.5, TR, "r", 66)
            if b.get("remarks") and last:
                T(261, 922, "Remarks: " + b["remarks"], 9, TR, maxw=236)
            L(70, 930, 944, 930); L(70, 1116, 944, 1116)
            if not last:
                T(507, 1030, "Continued on next page ...", 12, TB, "c")
            else:
                # ---------- total ----------
                T(75, 952, "Rupees in Words  " + bill_words(tc["grand"]), 9.5, maxw=590)
                T(685, 952, f"{sum(num(r['pkgs']) for r in rows):g}", 9.5, al="c"); T(762, 952, f"{sum(r['kgs'] for r in rows):.2f}", 9.5, al="r", maxw=55)
                L(766, 930, 766, 1116); L(871, 930, 871, 1116); L(70, 966, 766, 966)
                pick = sum(num(x.get("pickup")) for x in bill_lines(d, b))
                for n_, (lab, pc, v) in enumerate((("Freight", None, tc["taxable"] - pick), ("Pickup Charges", None, pick), ("Gross Total", None, tc["taxable"]),
                                                   ("CGST%", tc["cgst_pct"], tc["cgst"]), ("SGST%", tc["sgst_pct"], tc["sgst"]), ("IGST%", tc["igst_pct"], tc["igst"]), ("Round Off", None, tc["round"]))):
                    y1 = 930 + (n_ + 1) * 22
                    T(769, y1 - 6, lab, 9.5, maxw=100)
                    if pc:
                        T(866, y1 - 6, f"{pc:.2f}", 9.5, TR, "r")
                    if v:
                        T(940, y1 - 6, f"{v:.2f}", 9.5, TR, "r", 66)
                    L(766, y1, 944, y1, 0.7)
                T(769, 1107, "Grand Total", 12); T(940, 1107, f"{tc['grand']:.2f}", 12.5, al="r", maxw=64)   # bada aur bold
                # ---------- bank + QR ----------
                if tc["rcm"]:
                    T(75, 1110, f"GST payable by recipient under Reverse Charge (RCM) @ {tc['rcm']:g}%", 8.5, maxw=520)
                T(79, 988, "Bank Details:", 10.5); w_ = stringWidth("Bank Details:", TB, 10.5); c.setLineWidth(0.7); c.line(X(79), Y(991), X(79) + w_, Y(991))
                for i, (lab, k) in enumerate((("Bank Name : ", "BANK_NAME"), ("Branch:  ", "BANK_BRANCH"), ("A/c No.: ", "BANK_AC"), ("IFSC Code : ", "BANK_IFSC"))):
                    T(83, 1011 + i * 22, lab + cfg(k) if cfg(k) else "", 10.5, maxw=530)
                try:
                    pay, cap = bank_qr_payload(b, tc["grand"])
                    if pay:
                        _qr_draw(c, pay, X(628), Y(972), 124 * K); T(690, 1111, cap, 7.5, HB, "c")
                except Exception:
                    pass
            # ---------- shartein + sign ----------
            L(540, 1116, 540, 1262)
            T(74, 1133, "Terms & Condition :", 10)
            y = 1152
            for t_ in [x for x in cfg("BILL_TERMS").split("\n") if x.strip()][:5]:
                for ln in simpleSplit(t_.strip(), TR, 9.5, 455 * K):
                    if y < 1258:
                        T(74, y, ln, 9.5, TR); y += 19
            T(941, 1133, "Certified that the particulars given above are true and correct", 9.5, TR, "r", 396)
            T(938, 1158, "For " + ("M.S.Logistics" if IS_MSL() else cfg("COMPANY_NAME")), 11.5, al="r", maxw=280)
            T(938, 1250, "Authorised Signatory", 11.5, al="r")
            if os.path.exists(STAMP):
                _img(c, STAMP, X(655), Y(1240), 120 * K, 74 * K)
            if b.get("sign", True):
                _img(c, SIGN, X(785), Y(1234), 140 * K, 68 * K)
            try:
                _qr_draw(c, bill_qr_payload(d, b), X(548), Y(1144), 100 * K); T(598, 1256, "Scan to open bill" if app_url() else "Scan for bill details", 6, "Helvetica", "c")
            except Exception:
                pass
            c.showPage()
    c.save()
    return buf.getvalue()

# ---- Bill ka QR: scan karne par yahi bill khulta hai ----
_BF = ["inv_no", "inv_date", "buyer", "buyer_addr", "buyer_gstin", "buyer_state", "per_from", "per_to", "hsn", "tax", "sign", "remarks"]
_BL = ("lr_no", "date", "descr", "train", "pkgs", "weight", "rate", "runit", "amount", "pickup")

def bill_token(d, b, addr_max=None):
    vals = [_clean(d.get("lr_no", ""))]
    for k in _BF:
        v = ("1" if b.get("sign", True) else "0") if k == "sign" else _clean(b.get(k, ""))
        vals.append(v[:addr_max] if addr_max and k == "buyer_addr" else v)
    vals.append("\x1e".join("\x1d".join(_clean(x.get(k, "")) for k in _BL) for x in bill_lines(d, b)))
    co = zlib.compressobj(9, zlib.DEFLATED, -15)
    comp = co.compress("\x1f".join(vals).encode("utf-8")) + co.flush()
    sig = hmac.new(_qr_secret() + b"/bill", comp, hashlib.sha256).digest()[:6]
    return base64.urlsafe_b64encode(sig + comp).decode().rstrip("=")

def bill_from_token(tok):
    raw = base64.urlsafe_b64decode(tok + "=" * (-len(tok) % 4))
    sig, comp = raw[:6], raw[6:]
    if not hmac.compare_digest(sig, hmac.new(_qr_secret() + b"/bill", comp, hashlib.sha256).digest()[:6]):
        raise ValueError("signature galat")
    p = zlib.decompressobj(-15).decompress(comp, 40000).decode("utf-8").split("\x1f")
    b = dict(zip(_BF, p[1:])); b["sign"] = b.get("sign") != "0"
    b["lines"] = [dict(zip(_BL, x.split("\x1d"))) for x in p[len(_BF) + 1].split("\x1e")]
    b["lrs"] = [x["lr_no"] for x in b["lines"]]
    return {"lr_no": p[0]}, b

def bill_no_sig(no):
    return hmac.new(_qr_secret() + b"/billno", _norm_no(no).encode("utf-8"), hashlib.sha256).hexdigest()[:16]

def bill_qr_payload(d, b):
    """App ka link ho to bill kholne ka link, warna bill ki details ka text."""
    base = app_url()
    if base:
        from urllib.parse import quote
        if _sb() and S.get("QR_SECRET"):   # online: chhota link = aasaani se scan
            no = str(d.get("lr_no", "")).strip()
            return base + "/?bno=" + quote(no, safe="") + "&k=" + bill_no_sig(no)
        for am in (None, 40):
            url = base + "/?bill=" + bill_token(d, b, am)
            if len(url) <= 420:
                return url
    lrs = b.get("lrs") or [d.get("lr_no", "")]
    rows = [("Invoice", b.get("inv_no")), ("Date", bill_date(b.get("inv_date"))), ("Party", b.get("buyer")), ("GSTIN", b.get("buyer_gstin")),
            ("TCR", ", ".join(lrs) if len(lrs) <= 5 else f"{lrs[0]} ... {lrs[-1]} ({len(lrs)})"),
            ("Amount", "Rs " + inr(tax_calc(b)["grand"])), ("From", cfg("COMPANY_NAME"))]
    return "\n".join(f"{k}: {v}" for k, v in rows if v)

def bill_pdf_name(d, b):
    s = re.sub(r"[^A-Za-z0-9 ._-]+", " ", f"Bill {b.get('inv_no', '')} {b.get('buyer', '')} TCR {d.get('lr_no', '')}")
    return re.sub(r"\s+", "_", s.strip())[:120] + ".pdf"

def bill_save_problem(d, b):
    """Bill save kyun nahi ho sakta (khaali = sab theek)."""
    if not str(b.get("inv_no", "")).strip():
        return "Invoice No zaroori hai."
    if not str(b.get("buyer", "")).strip():
        return "Party (Bill to) ka naam zaroori hai."
    if b.get("buyer_state") not in GST_STATES and tax_mode(b.get("tax")).startswith("FCM"):
        return "Party ka State chunein (IGST ya CGST+SGST isi se tay hota hai)."
    used = bill_numbers(skip_lr=d["lr_no"])
    if _norm_no(b["inv_no"]) in used:
        return f"Invoice No {b['inv_no']} pehle se LR {used[_norm_no(b['inv_no'])]} ke bill mein hai. Naya number daalein."
    return ""

def save_bill_print_cb(d, b):
    if save_bill(d, b):
        st.session_state["do_print_bill"] = True

def save_bill(d, b, auto=False):
    """Bill ko usi LR ke saath save karta hai, aur party ke details yaad rakhta hai."""
    ss = st.session_state
    prob = bill_save_problem(d, b)
    if prob:
        ss["bmsg"] = ("error", prob + " Bill save nahi hua."); return False
    try:
        lrs = [x for x in (b.get("lrs") or [d["lr_no"]]) if x]
        prev = ((lr_get(d["lr_no"]) or {}).get("bill") or {}).get("lrs") or []
        for o in lrs[1:]:   # pakka karo ki ye LR kisi aur bill mein na ho
            od = lr_get(o) or {}
            bi = od.get("billed_in") or {}
            if od.get("bill") or (bi and _norm_no(bi.get("lr")) != _norm_no(d["lr_no"])):
                ss["bmsg"] = ("error", f"LR {o} pehle se doosre bill ({(od.get('bill') or bi).get('inv_no')}) mein hai. Bill save nahi hua.")
                return False
        nd = dict(d); nd["bill"] = b; nd["billed_in"] = None
        lr_save(nd)
        for o in lrs[1:]:
            od = lr_get(o)
            if od:
                od = dict(od); od["billed_in"] = {"inv_no": b["inv_no"], "lr": d["lr_no"]}; lr_save(od)
        for o in prev:   # bill se hatai gayi LR ka link hatao
            if o not in lrs and _norm_no(o) != _norm_no(d["lr_no"]):
                od = lr_get(o)
                if od and od.get("billed_in"):
                    od = dict(od); od["billed_in"] = None; lr_save(od)
        bill_party_save(b["buyer"], b.get("buyer_addr", ""), b.get("buyer_gstin", ""), b.get("buyer_state", ""), b.get("tax", "FCM18"))
        ss["bmsg"] = ("success", f"Bill {b['inv_no']} " + ("(bina LR)" if is_nolr(d) else f"(LR {', '.join(lrs)})") + " save ho gaya.")
        if is_nolr(d):
            ss["_nolr_next"] = d["lr_no"]; ss.pop("b_nolr_new", None)   # agli baar yahi bill chuna rahe
        return True
    except Exception as e:
        ss["bmsg"] = ("error", f"Bill save nahi hua: {e}")
        return False

def open_bill_cb(lr_no):
    bi = (lr_get(lr_no) or {}).get("billed_in") or {}
    if bi.get("lr"):
        lr_no = bi["lr"]   # ye LR kisi aur LR ke bill mein hai - wahi bill kholo
    st.session_state["bill_lr"] = lr_no
    st.session_state["b_for"] = None
    st.session_state["page"] = "🧾 Bill"

def bill_from_form_cb(d):
    """Naya LR page se: LR save karke uska bill kholo."""
    ss = st.session_state
    if not (_norm_no(d.get("lr_no")) in lr_numbers() and _norm_no(ss.get("edit_lr")) == _norm_no(d.get("lr_no"))):
        if not save_current(d):
            return
    open_bill_cb(d["lr_no"])

_LK = {"d": "descr", "t": "train", "k": "pkgs", "w": "weight", "r": "rate", "u": "runit", "a": "amount", "p": "pickup", "o": "date"}

def _fill_party(prefix="buyer"):
    """Party ka naam badla to uske yaad rakhe hue address/GSTIN/GST bhar do."""
    ss = st.session_state
    p = bill_parties().get(_pkey(ss.get("b_buyer", "")))
    if p:
        ss["b_buyer"] = p.get("name") or ss["b_buyer"]
        ss["b_buyer_addr"] = p.get("addr", ""); ss["b_buyer_gstin"] = p.get("gstin", "")
        ss["b_buyer_state"] = p.get("state") if p.get("state") in GST_STATES else ""
        ss["b_tax"] = tax_mode(p.get("tax"))

def _buyer_pick_cb():
    ss = st.session_state
    if ss.get("b_buyer_pick"):
        ss["b_buyer"] = ss["b_buyer_pick"]; ss["b_bill_to"] = "Doosri party"
        _fill_party()
    ss["b_buyer_pick"] = None

def _lr_gst_into(d, who):
    """TCR mein bhara GSTIN / address bill mein lagao (state bhi usi se)."""
    ss = st.session_state
    g = str(d.get(who + "_gst") or "").strip().upper()
    if g:
        ss["b_buyer_gstin"] = g
        if state_of(g)[0] in GST_STATES:
            ss["b_buyer_state"] = state_of(g)[0]
    if not ss.get("b_buyer_addr"):
        ss["b_buyer_addr"] = str(d.get("cnor_addr" if who == "consignor" else "cnee_addr") or d.get("frm" if who == "consignor" else "to") or "")

def _bill_to_cb(d):
    ss = st.session_state
    ch = ss.get("b_bill_to")
    ss["b_buyer"] = d.get(ch.lower(), "") if ch in ("Consignor", "Consignee") else ""
    ss["b_buyer_addr"] = ss["b_buyer_gstin"] = ss["b_buyer_state"] = ""
    _fill_party()
    if ch in ("Consignor", "Consignee"):
        _lr_gst_into(d, ch.lower())
    for k in [d["lr_no"]] + list(ss.get("b_more", [])):   # Description apne aap wala ho to doosri party ka naam
        r = lr_get(k) or {}
        if str(ss.get(f"bl_d_{k}", "")).strip().upper() in (str(r.get("consignor", "")).upper(), str(r.get("consignee", "")).upper()):
            ss[f"bl_d_{k}"] = lr_line(r, ss["b_buyer"])["descr"]

def _set_line_state(x):
    ss = st.session_state; k = str(x.get("lr_no", ""))
    for a, f in _LK.items():
        ss[f"bl_{a}_{k}"] = str(x.get(f, "") or "")
    if ss[f"bl_u_{k}"] not in RATE_UNITS:
        ss[f"bl_u_{k}"] = "PKG"

def _rate_cb(k):
    """Nag / weight / rate badla to Freight apne aap."""
    ss = st.session_state; u = ss.get(f"bl_u_{k}")
    a = rate_amount(ss.get(f"bl_k_{k}") if u == "PKG" else parse_wt(ss.get(f"bl_w_{k}"))[0], ss.get(f"bl_r_{k}"), u)
    if a is not None:
        ss[f"bl_a_{k}"] = _plain(a)

def _pickup_cb(vals):
    for k, v in vals.items():
        st.session_state[f"bl_p_{k}"] = v

def _more_cb(d, byno):
    """Bill mein TCR jodi/hatayi: nayi TCR ki line bharo, From-To dates dobara."""
    ss = st.session_state
    lrs = [d["lr_no"]] + [x for x in ss.get("b_more", []) if x in byno]
    for k in lrs:
        if f"bl_d_{k}" not in ss:
            _set_line_state(lr_line(byno[k], ss.get("b_buyer")))
    ss["b_per_from"], ss["b_per_to"] = bill_period([byno[k]["date"] for k in lrs])

def _load_bill_state(d):
    ss = st.session_state
    for k_ in [k_ for k_ in list(ss.keys()) if re.match(r"bl_[a-z]+_", str(k_))]:
        del ss[k_]   # pichhle bill ki lines saaf
    b = dict(bill_defaults(d)); b.update(d.get("bill") or {})
    for k in ("inv_no", "bill_to", "buyer", "buyer_addr", "buyer_gstin", "hsn", "remarks"):
        ss["b_" + k] = str(b.get(k, "") or "")
    for k in ("inv_date", "per_from", "per_to"):
        try:
            ss["b_" + k] = dt.date.fromisoformat(str(b.get(k)))
        except ValueError:
            ss["b_" + k] = dt.date.today()
    ss["b_sign"] = bool(b.get("sign", True)); ss["b_tax"] = tax_mode(b.get("tax"))
    ss["b_buyer_state"] = b.get("buyer_state") if b.get("buyer_state") in GST_STATES else ""
    if ss["b_bill_to"] not in ("Consignor", "Consignee", "Doosri party"):
        ss["b_bill_to"] = "Consignor"
    ls = bill_lines(d, b)
    ss["b_more"] = [str(x.get("lr_no")) for x in ls[1:] if x.get("lr_no")]
    for x in ls:
        _set_line_state(x)
    if not d.get("bill"):   # naya bill: party list se details, GSTIN TCR se
        _fill_party()
        _lr_gst_into(d, ss["b_bill_to"].lower())
    ss["b_for"] = d["lr_no"]

def _gst_state_cb():
    ss = st.session_state
    g = re.sub(r"\s+", "", str(ss.get("b_buyer_gstin", ""))).upper()
    ss["b_buyer_gstin"] = g
    if state_of(g)[0] in GST_STATES:
        ss["b_buyer_state"] = state_of(g)[0]

def _tp_pick_cb():
    """Teesri party: saved party chuni to naam/address/GSTIN bhar do."""
    ss = st.session_state
    if ss.get("b_tp_pick"):
        ss["b_buyer"] = ss["b_tp_pick"]; _fill_party("buyer")

def _pn_list():
    try:
        return sorted({(p.get("name") or "").strip() for p in bill_parties().values() if (p.get("name") or "").strip()}, key=str.upper)
    except Exception:
        return []

B_MODE_LR, B_MODE_NOLR = "🚚 LR se bill", "📝 Bina LR ka bill (sirf Invoice)"

def _nolr_new_cb():
    st.session_state["b_nolr_new"] = NOLR_PRE + dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
    st.session_state["b_nolr_pick"] = "__new__"; st.session_state["b_for"] = None

def bill_page():
    ss = st.session_state
    try:
        rows_all = lr_all(True)
    except Exception as e:
        st.error(f"Saved LR nahi mil paye: {e}"); return
    nl = {r["lr_no"]: r for r in rows_all if is_nolr(r)}
    if ss.get("bill_lr") in nl:   # Saved Bills se bina LR wala bill khola
        ss["b_mode"] = B_MODE_NOLR; ss["b_nolr_pick"] = ss["bill_lr"]; ss["bill_lr"] = None; ss["b_for"] = None
    st.radio("Bill kaise banayein?", [B_MODE_LR, B_MODE_NOLR], key="b_mode", horizontal=True,
             help="Kuch party ko LR nahi chahiye, sirf invoice - unke liye 'Bina LR ka bill' chunein.")
    if ss.get("b_mode") == B_MODE_NOLR:
        return _nolr_bill_page(nl)
    rows = [r for r in rows_all if not is_nolr(r)]
    if not rows:
        st.info("Pehle LR (TCR) save karein, phir uska bill yahan banega. Bina LR ka bill banana ho to upar '📝 Bina LR ka bill' chunein."); return
    nos = [r["lr_no"] for r in rows]
    want = ss.get("bill_lr")
    if want in nos:
        ss["b_pick"] = want; ss["bill_lr"] = None
    if ss.get("b_pick") not in nos:
        ss["b_pick"] = nos[0]
    byno = {r["lr_no"]: r for r in rows}
    st.selectbox("Kis TCR ka bill?", nos, key="b_pick",
                 format_func=lambda n: f"{n} | {byno[n]['consignor']} → {byno[n]['consignee']} | Rs {byno[n]['freight']}"
                                       + ("  ✅ Bill: " + str(byno[n]['bill'].get('inv_no')) if byno[n].get('bill') else "")
                                       + ("  🔗 Bill: " + str(byno[n]['billed_in'].get('inv_no')) if byno[n].get('billed_in') else ""))
    d = byno[ss["b_pick"]]
    bi = d.get("billed_in") or {}
    if bi.get("lr") in byno:
        st.info(f"TCR {d['lr_no']} pehle se bill {bi.get('inv_no')} mein hai (TCR {bi['lr']} ke saath).")
        st.button(f"🧾 Bill {bi.get('inv_no')} kholein", type="primary", on_click=open_bill_cb, args=(bi["lr"],))
        return
    _bill_body(d, rows, byno)

def _nolr_bill_page(nl):
    """Bina LR ka bill: party aur lines khud bharein."""
    ss = st.session_state
    opts = ["__new__"] + sorted(nl, key=lambda k: str((nl[k].get("bill") or {}).get("inv_date", "")), reverse=True)
    if ss.get("_nolr_next") in opts:   # abhi save hua bill hi chuna rahe
        ss["b_nolr_pick"] = ss.pop("_nolr_next")
    if ss.get("b_nolr_pick") not in opts:
        ss["b_nolr_pick"] = "__new__"
    if ss["b_nolr_pick"] == "__new__" and not ss.get("b_nolr_new"):
        ss["b_nolr_new"] = NOLR_PRE + dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
    def _lab(k):
        if k == "__new__":
            return "➕ Naya bill (bina LR)"
        b_ = nl[k].get("bill") or {}
        return f"{b_.get('inv_no', '')} | {b_.get('buyer', '')} | {b_.get('inv_date', '')}"
    c1, c2 = st.columns([3, 1])
    c1.selectbox("Kaunsa bill?", opts, key="b_nolr_pick", format_func=_lab)
    c2.button("➕ Naya", use_container_width=True, on_click=_nolr_new_cb, key="b_nolr_newbtn")
    k = ss["b_nolr_pick"]
    if k == "__new__":
        d = {kk: "" for kk in KEYS}
        d.update({"lr_no": ss["b_nolr_new"], "no_lr": True, "items": [], "date": str(dt.date.today()), "sign": True})
    else:
        d = nl[k]
    _bill_body(d, [], {d["lr_no"]: d})

def _bill_body(d, rows, byno):
    ss = st.session_state
    nolr = is_nolr(d)
    if ss.get("b_for") != d["lr_no"] or "b_inv_no" not in ss:
        _load_bill_state(d)
    if d.get("bill"):
        st.caption(f"Is TCR ka bill {d['bill'].get('inv_no')} pehle se bana hai - badlaav karke dobara save/download kar sakte hain.")
    def _free(r):   # wahi TCR jinka apna bill nahi hai aur jo kisi aur bill mein nahi judi
        if r["lr_no"] == d["lr_no"] or r.get("bill"):
            return False
        bi_ = r.get("billed_in") or {}
        return not bi_ or _norm_no(bi_.get("lr")) == _norm_no(d["lr_no"])
    free = [] if nolr else [r["lr_no"] for r in rows if _free(r)]
    ss["b_more"] = [x for x in ss.get("b_more", []) if x in free]
    st.multiselect("➕ Is bill mein aur TCR jodein (ek se zyada TCR ka ek bill)", free, key="b_more", on_change=_more_cb, args=(d, byno),
                   format_func=lambda n: f"{n} | {fmt_d(byno[n]['date'])} | {byno[n]['consignor']} → {byno[n]['consignee']} | Rs {byno[n]['freight']}")
    lrs = [d["lr_no"]] + list(ss.get("b_more", []))
    for k in lrs:
        if f"bl_d_{k}" not in ss:
            _set_line_state(lr_line(byno[k], ss.get("b_buyer")))

    c1, c2 = st.columns(2)
    c1.text_input("Bill No.", key="b_inv_no")
    c2.date_input("Bill Date", key="b_inv_date", format="DD-MM-YYYY")
    c1.date_input("From (kis tareekh se)", key="b_per_from", format="DD-MM-YYYY")
    c2.date_input("To (kis tareekh tak)", key="b_per_to", format="DD-MM-YYYY")

    st.markdown("**Party (Bill to)**")
    if nolr:
        ss["b_bill_to"] = 'Doosri party'
    else:
        st.radio("Bill kiske naam?", ["Consignor", "Consignee", "Doosri party"], key="b_bill_to", format_func=lambda o: "Teesri party (naam likhein)" if o in ("Doosri party", "Third Party") else o, horizontal=True, on_change=_bill_to_cb, args=(d,))
    st.selectbox("📋 Saved party chunein", party_names(), index=None, key="b_buyer_pick", on_change=_buyer_pick_cb, placeholder="Naam type karke dhoondhein, ya neeche naya likhein")
    st.text_input("Party ka naam", key="b_buyer", on_change=_fill_party)
    st.text_area("Address (bill par 2 line)", key="b_buyer_addr", height=80)
    g1, g2 = st.columns(2)
    g1.text_input("GSTIN", key="b_buyer_gstin", on_change=_gst_state_cb)
    g2.selectbox("State", [""] + list(GST_STATES), key="b_buyer_state", format_func=lambda k: f"{GST_STATES[k]} ({k})" if k else "— State chunein —")

    st.markdown(f"**Bill ki lines** ({len(lrs)} TCR)")
    late = [k for k in lrs if num(byno[k].get("pickup")) and not num(ss.get(f"bl_p_{k}"))]
    if late:   # bill banne ke baad TCR mein Pickup daala gaya
        st.warning("TCR " + ", ".join(late) + " mein Pickup Charges hai, par is bill mein nahi.")
        st.button("🛻 Pickup Charges bill mein jodein", on_click=_pickup_cb, args=({k: _plain(num(byno[k]["pickup"])) for k in late},))
    for k in lrs:
        ss.setdefault(f"bl_u_{k}", "PKG")
        with st.container(border=True):
            st.markdown(f"**TCR {k}** · {fmt_d(ss.get(f'bl_o_{k}'))}")
            a, b_ = st.columns([3, 1])
            a.text_input("Description", key=f"bl_d_{k}"); b_.text_input("Train", key=f"bl_t_{k}")
            m = st.columns(3)
            m[0].text_input("Pkgs", key=f"bl_k_{k}", on_change=_rate_cb, args=(k,))
            m[1].text_input("Weight", key=f"bl_w_{k}", on_change=_rate_cb, args=(k,), placeholder="500 KG")
            m[2].text_input("Rate Rs.", key=f"bl_r_{k}", on_change=_rate_cb, args=(k,))
            m[0].selectbox("Rate kis par", list(RATE_UNITS), key=f"bl_u_{k}", format_func=RATE_UNITS.get, on_change=_rate_cb, args=(k,))
            m[1].text_input("Freight Rs.", key=f"bl_a_{k}")
            m[2].text_input("🛻 Pickup Charges Rs.", key=f"bl_p_{k}")
    c1, c2 = st.columns([1, 3])
    c1.text_input("HSN Code", key="b_hsn"); c2.text_input("Remarks (na ho to khaali)", key="b_remarks")
    st.radio("GST", list(TAX_OPTS), key="b_tax", format_func=TAX_OPTS.get, horizontal=True,
             help="UP ki party = CGST + SGST, doosre state ki party = IGST (State se apne aap). RCM ka GST total mein nahi judta.")
    st.checkbox("✍️ Digital signature lagayein", key="b_sign")

    b = {k: ss["b_" + k] for k in ("bill_to", "buyer", "buyer_addr", "buyer_gstin", "buyer_state", "hsn", "tax", "sign", "remarks")}
    b["inv_no"] = str(ss["b_inv_no"]).strip(); b["lrs"] = lrs
    for k in ("inv_date", "per_from", "per_to"):
        b[k] = str(ss["b_" + k])
    b["lines"] = [dict({f: str(ss.get(f"bl_{a}_{k}", "") or "").strip() for a, f in _LK.items()}, lr_no=k) for k in lrs]
    b["amount"] = _plain(sum(num(x["amount"]) + num(x["pickup"]) for x in b["lines"]))
    t = tax_calc(b)
    st.write(f"Freight + Pickup: **Rs {inr(t['taxable'])}**" + (f"  |  {'IGST' if t['is_igst'] else 'CGST + SGST'} {t['rate']}%: Rs {inr(t['tax'])}" if t["tax"] else "")
             + (f"  |  RCM {t['rcm']}% (party bharegi)" if t["rcm"] else "") + f"  |  **Bill Total: Rs {inr(t['grand'])}**")

    sheet_choice("BILL", "sheet_bill")
    pdf = sheet_pdf("BILL", make_bill_pdf(d, b))
    bprob = bill_save_problem(d, b)
    if bprob:
        st.warning("⚠️ " + bprob + "  (Save hone ke baad hi PDF / Print milega.)")
    k1, k2 = st.columns(2)
    k1.button("💾 Save + 🧾 Bill PDF", use_container_width=True, type="primary", disabled=bool(bprob), key='dfr2109', on_click=_defer_cb, args=('dfr2109',))
    _run_defer('dfr2109', save_bill, (d, b, True), dl=(pdf, bill_pdf_name(d, b)))
    k2.button("💾 Save + 🖨️ Print", use_container_width=True, disabled=bool(bprob), key='dfr2111', on_click=_defer_cb, args=('dfr2111',))
    _run_defer('dfr2111', save_bill_print_cb, (d, b))
    if ss.pop("do_print_bill", False):
        st.caption("Bill save ho gaya. Print window na khule (mobile par) to ye button dabayein:")
        print_button(pdf, "🖨️ Bill Print karein", "pbill", auto=True)
    if "bmsg" in ss:
        kind, txt = ss.pop("bmsg")
        getattr(st, kind)(txt)
    with st.expander("👁️ Bill ka preview"):
        try:
            st.image(pdf_to_png(pdf), use_container_width=True)
        except Exception as e:
            st.caption(f"Preview nahi bana: {e}")


# ---------- PARTIES: naam, GSTIN, address ek baar - LR aur Bill dono mein apne aap ----------
def _pt_load_cb():
    ss = st.session_state
    k = ss.get("pt_pick")
    p = bill_parties().get(k) if k and k != "__new__" else None
    ss["pt_name"] = (p or {}).get("name", ""); ss["pt_gstin"] = (p or {}).get("gstin", "")
    ss["pt_addr"] = (p or {}).get("addr", ""); ss["pt_tax"] = tax_mode((p or {}).get("tax"))

def _pt_save_cb():
    ss = st.session_state
    nm = str(ss.get("pt_name", "")).strip()
    g = re.sub(r"\s+", "", str(ss.get("pt_gstin", ""))).upper()
    if not nm:
        ss["ptmsg"] = ("error", "Party ka naam zaroori hai."); return
    if g and not GSTIN_RE.match(g):
        ss["ptmsg"] = ("error", f"GSTIN {g} sahi nahi lag raha (15 akshar, jaise 09ABVFM9132D1ZU)."); return
    old = ss.get("pt_pick")
    try:
        if old and old not in ("__new__", _pkey(nm)):   # naam badla
            bill_party_delete(old)
        code = state_of(g)[0]
        prev = bill_parties().get(_pkey(nm), {})
        bill_party_save(nm, str(ss.get("pt_addr", "")).strip(), g, code if code in GST_STATES else prev.get("state", ""), ss.get("pt_tax", "FCM18"))
        ss["ptmsg"] = ("success", f"Party '{nm}' save ho gayi. Ab LR aur Bill mein iska GSTIN/address apne aap aayega.")
        ss["pt_pick"] = _pkey(nm)
    except Exception as e:
        ss["ptmsg"] = ("error", f"Save nahi hua: {e}")


def parties_page():
    import pandas as pd
    ss = st.session_state
    st.subheader("🏢 Parties (Consignor / Consignee / Bill wali party)")
    st.caption("Party ka naam, GSTIN aur address yahan ek baar daalein. LR form mein naam likhte hi GSTIN, aur Bill mein address + GSTIN apne aap aa jaayega. "
               "LR ya Bill save karne par bhi party yahan apne aap jud jaati hai.")
    try:
        parties = bill_parties()
    except Exception as e:
        st.error(f"Parties nahi mil payi: {e}"); return
    keys = sorted(parties, key=lambda k: parties[k].get("name", k))
    q = st.text_input("🔍 Party dhoondhein", key="pt_q").strip().lower()
    shown = [k for k in keys if not q or q in (parties[k].get("name", "") + " " + parties[k].get("gstin", "")).lower()]
    if shown:
        pick_table(pd.DataFrame([{"Party": parties[k].get("name", k), "GSTIN": parties[k].get("gstin", ""),
                                    "State": GST_STATES.get(parties[k].get("state", ""), ""),
                                    "Address": str(parties[k].get("addr", "")).replace("\n", ", "),
                                    "Bill GST": TAX_OPTS.get(tax_mode(parties[k].get("tax")), "")} for k in shown]), [A_party(k) for k in shown], "tb1")
        st.caption(CLICK)
    st.write(f"**{len(keys)} party**")
    opts = ["__new__"] + keys
    if ss.get("pt_pick") not in opts:
        ss["pt_pick"] = "__new__"; _pt_load_cb()
    for k_ in ("pt_name", "pt_gstin", "pt_addr"):
        ss.setdefault(k_, "")
    ss.setdefault("pt_tax", "FCM18")
    st.selectbox("Nayi party jodein ya purani badlein", opts, key="pt_pick", on_change=_pt_load_cb,
                 format_func=lambda k: "➕ Nayi party" if k == "__new__" else f"✏️ {parties[k].get('name', k)}")
    with st.form("pt_form"):
        a, b = st.columns(2)
        a.text_input("Party ka naam", key="pt_name")
        b.text_input("GSTIN", key="pt_gstin", placeholder="na ho to khaali")
        st.text_area("Address (bill par chhapega)", key="pt_addr", height=80)
        st.radio("Bill mein GST", list(TAX_OPTS), key="pt_tax", format_func=lambda k: TAX_OPTS[k], horizontal=True)
        st.form_submit_button("💾 Party save karein", type="primary", use_container_width=True, on_click=_pt_save_cb)
    if ss.get("pt_pick") not in (None, "__new__"):
        delete_ui("party", ss["pt_pick"], f"Party {parties[ss['pt_pick']].get('name', '')}")
    if "ptmsg" in ss:
        kind, txt = ss.pop("ptmsg"); getattr(st, kind)(txt)

# ---------- LR REGISTER (form se entry + software ki LR -> professional Excel) ----------
REG_KEY = "__LR_REGISTER__"

def reg_manual():
    try:
        return json.loads(kv_get(REG_KEY) or "[]")
    except Exception:
        return []

def reg_manual_save(rows):
    kv_set(REG_KEY, json.dumps(rows, ensure_ascii=False))

def reg_rows(include_saved=True):
    """Register ki saari lines: haath se jodi hui + software mein bani LR (ek LR do baar nahi)."""
    out, seen = [], set()
    if include_saved:
        try:
            for x in lr_all():
                out.append({"date": str(x.get("date", "")), "lr_no": x["lr_no"], "consignor": x.get("consignor", ""),
                            "consignee": x.get("consignee", ""), "frm": x.get("frm", ""), "to": x.get("to", ""),
                            "truck": x.get("truck", ""), "src": "Software"})
                seen.add(_norm_no(x["lr_no"]))
        except Exception:
            pass
    for i, m in enumerate(reg_manual()):
        if _norm_no(m.get("lr_no")) in seen:
            continue
        out.append(dict(m, src="Form", idx=i)); seen.add(_norm_no(m.get("lr_no")))
    def k(r):
        try:
            return (dt.date.fromisoformat(r["date"]), r["lr_no"])
        except ValueError:
            return (dt.date.max, r["lr_no"])
    return sorted(out, key=k)

def _xl_wrap_row(ws, r, cols_widths, base=18):
    """Lambe naam (jaise ek se zyada Consignor) agli line mein aa jaayein: wrap + row ki oonchai badhao."""
    import textwrap
    from openpyxl.styles import Alignment
    lines = 1
    for col, w in cols_widths:
        c = ws.cell(r, col)
        txt = str(c.value or "")
        if not txt:
            continue
        c.alignment = Alignment(horizontal=c.alignment.horizontal, vertical="center", wrap_text=True, indent=c.alignment.indent)
        cpl = max(4, int(w * 1.05) - 2)   # Arial 10 mein lagbhag itne akshar ek line mein
        n = sum(max(1, len(textwrap.wrap(part, cpl))) for part in txt.split("\n"))
        lines = max(lines, n)
    ws.row_dimensions[r].height = max(base, 13.5 * lines + 4)

def reg_xlsx(rows, period=""):
    """LR Register ki professional Excel (company naam, address, GSTIN ke saath)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.worksheet.datavalidation import DataValidation
    ORANGE, BLUE, BAND = "E65100", "0D47A1", "F7F9FC"
    thin = Side(style="thin", color="9E9E9E"); box = Border(left=thin, right=thin, top=thin, bottom=thin)
    F = lambda **k: Font(name="Arial", **k)
    wb = Workbook(); ws = wb.active; ws.title = "LR Register"
    HEADS = ["SN", "Date", "TCR Number", "Name of Consignor", "Name of Consignee", "From", "To", "Train / Vehicle"]
    KEYS_ = [None, "date", "lr_no", "consignor", "consignee", "frm", "to", "truck"]
    COLS = "ABCDEFGH"; LC = COLS[len(HEADS) - 1]; CENTER = (1, 2, 3, 8)
    for col, w in zip(COLS, (6, 12, 12, 32, 32, 16, 16, 15)):
        ws.column_dimensions[col].width = w
    def band(row, text, size, color, bold=True, fill=None, h=None):
        ws.merge_cells(f"A{row}:{LC}{row}"); c = ws[f"A{row}"]; c.value = text
        c.font = F(size=size, bold=bold, color=color); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        if fill:
            for col in COLS:
                ws[f"{col}{row}"].fill = PatternFill("solid", fgColor=fill)
        if h:
            ws.row_dimensions[row].height = h
    band(1, cfg("COMPANY_NAME", "Transport Company").upper(), 18, ORANGE, h=30)
    band(2, cfg("COMPANY_ADDRESS").replace("\n", ", "), 10, "333333", bold=False, h=16)
    info = [x for x in (f"GSTIN: {cfg('GSTIN')}" if cfg("GSTIN") else "", f"Mob: {cfg('MOBILES')}" if cfg("MOBILES") else "", cfg("EMAIL")) if x]
    band(3, "     |     ".join(info), 9.5, "333333", bold=False, h=16)
    band(4, "LR REGISTER" + (f"   ({period})" if period else ""), 13, "FFFFFF", fill=BLUE, h=24)
    ws.row_dimensions[5].height = 6
    HDR, FIRST = 6, 7
    for i, h in enumerate(HEADS):
        c = ws.cell(HDR, i + 1, h)
        c.font = F(size=10.5, bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor=ORANGE)
        c.alignment = Alignment(horizontal="center", vertical="center"); c.border = box
    ws.row_dimensions[HDR].height = 22
    extra = 50   # aage haath se likhne ke liye khaali lines
    LAST = FIRST + len(rows) + extra - 1
    for n in range(len(rows) + extra):
        r = FIRST + n
        if n < len(rows):
            x = rows[n]
            ws.cell(r, 1, n + 1)
            try:
                ws.cell(r, 2, dt.date.fromisoformat(str(x.get("date"))))
            except ValueError:
                ws.cell(r, 2, str(x.get("date") or ""))
            for col in range(3, len(HEADS) + 1):
                ws.cell(r, col, str(x.get(KEYS_[col - 1]) or ""))
        else:
            ws.cell(r, 1, f'=IF(C{r}="","",MAX($A${FIRST}:A{r - 1})+1)')
        for col in range(1, len(HEADS) + 1):
            c = ws.cell(r, col); c.border = box; c.font = F(size=10)
            c.alignment = Alignment(horizontal="center" if col in CENTER else "left", vertical="center", indent=0 if col in CENTER else 1)
            if n % 2:
                c.fill = PatternFill("solid", fgColor=BAND)
            if col >= 3:
                c.number_format = "@"
        ws.cell(r, 2).number_format = "dd-mm-yyyy"
        ws.row_dimensions[r].height = 18
        if n < len(rows):
            _xl_wrap_row(ws, r, [(4, 32), (5, 32), (6, 16), (7, 16), (8, 15)])
    dv = DataValidation(type="date", operator="greaterThan", formula1="DATE(2000,1,1)", allow_blank=True, showErrorMessage=True,
                        errorTitle="Date galat hai", error="Date dd-mm-yyyy mein likhein, jaise 10-12-2026")
    ws.add_data_validation(dv); dv.add(f"B{FIRST}:B{LAST}")
    ws.freeze_panes = f"A{FIRST}"; ws.auto_filter.ref = f"A{HDR}:{LC}{LAST}"
    ws.print_title_rows = f"{HDR}:{HDR}"; ws.print_area = f"A1:{LC}{LAST}"
    ws.page_setup.orientation = "landscape"; ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0; ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True
    ws.page_margins.left = ws.page_margins.right = 0.4; ws.page_margins.top = 0.5; ws.page_margins.bottom = 0.6
    ws.oddFooter.center.text = "Page &P of &N"; ws.oddFooter.right.text = cfg("COMPANY_NAME"); ws.oddFooter.right.size = 8
    ws.sheet_view.showGridLines = False
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()

def _reg_add_cb():
    ss = st.session_state
    no = str(ss.get("rg_lr", "")).strip()
    if not no:
        ss["rgmsg"] = ("error", "LR Number zaroori hai."); return
    if not (str(ss.get("rg_cnor", "")).strip() or str(ss.get("rg_cnee", "")).strip()):
        ss["rgmsg"] = ("error", "Consignor ya Consignee ka naam daalein."); return
    if any(_norm_no(r["lr_no"]) == _norm_no(no) and (ss.get("rg_edit") is None or r.get("idx") != ss["rg_edit"]) for r in reg_rows(True)):
        ss["rgmsg"] = ("error", f"LR {no} pehle se register mein hai. Dobara nahi joda."); return
    rows = reg_manual()
    _reg_put(rows, {"date": str(ss["rg_date"]), "lr_no": no, "consignor": str(ss.get("rg_cnor", "")).strip(),
                 "consignee": str(ss.get("rg_cnee", "")).strip(), "frm": str(ss.get("rg_frm", "")).strip(),
                 "to": str(ss.get("rg_place_to", "")).strip(), "truck": str(ss.get("rg_truck", "")).strip().upper()})
    try:
        reg_manual_save(rows)
        ss["rgmsg"] = ("success", f"LR {no} " + ("badal di gayi." if ss.get("rg_edit") is not None else "register mein jud gayi."))
        ss["rg_edit"] = None
        for k in ("rg_lr", "rg_cnor", "rg_cnee", "rg_frm", "rg_place_to", "rg_truck"):
            ss[k] = ""
    except Exception as e:
        ss["rgmsg"] = ("error", f"Save nahi hua: {e}")


def register_page():
    ss = st.session_state
    st.subheader("📒 LR Register")
    st.caption("Software mein bani LR apne aap register mein aati hain. Bahar (haath se) bani LR neeche form se jodein.")
    ss.setdefault("rg_date", dt.date.today())
    with st.form("rg_form"):
        a, b = st.columns(2)
        a.date_input("Date", key="rg_date", format="DD-MM-YYYY")
        b.text_input("LR Number", key="rg_lr")
        a.text_input("Name of Consignor", key="rg_cnor")
        b.text_input("Name of Consignee", key="rg_cnee")
        a.text_input("From", key="rg_frm")
        b.text_input("To", key="rg_place_to")
        a.text_input("Train / Vehicle", key="rg_truck")
        st.form_submit_button("💾 Badlav save karein" if ss.get("rg_edit") is not None else "➕ Register mein jodein", type="primary", use_container_width=True, on_click=_reg_add_cb)
    if "rgmsg" in ss:
        kind, txt = ss.pop("rgmsg"); getattr(st, kind)(txt)

    rows_all = reg_rows(st.checkbox("Software mein bani LR bhi register mein dikhayein", value=True, key="rg_inc"))
    dates = []
    for r in rows_all:
        try:
            dates.append(dt.date.fromisoformat(r["date"]))
        except ValueError:
            pass
    f1, f2 = st.columns(2)
    d_from = f1.date_input("Kab se", value=min(dates) if dates else dt.date.today(), format="DD-MM-YYYY", key="rg_from")
    d_to = f2.date_input("Kab tak", value=max(dates + [dt.date.today()]), format="DD-MM-YYYY", key="rg_to")
    def inrange(r):
        try:
            return d_from <= dt.date.fromisoformat(r["date"]) <= d_to
        except ValueError:
            return True
    rows = [r for r in rows_all if inrange(r)]
    st.write(f"**{len(rows)} LR**  ({d_from.strftime('%d-%m-%Y')} se {d_to.strftime('%d-%m-%Y')})")
    if rows:
        import pandas as pd
        pick_table(pd.DataFrame([{"SN": i + 1, "Date": fmt_d(r["date"]), "LR Number": r["lr_no"], "Name of Consignor": r["consignor"],
                                    "Name of Consignee": r["consignee"], "From": r.get("frm", ""), "To": r.get("to", ""),
                                    "Train / Vehicle": r["truck"], "Kahan se": r["src"]}
                                   for i, r in enumerate(rows)]), A_regs(rows), "tb2")
        st.caption(CLICK)
    period = f"{d_from.strftime('%d-%m-%Y')} to {d_to.strftime('%d-%m-%Y')}" if rows else ""
    st.download_button("📥 Excel Register download karein", reg_xlsx(rows, period),
                       file_name=f"LR_Register_{d_from.strftime('%d-%m-%Y')}_to_{d_to.strftime('%d-%m-%Y')}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       type="primary", use_container_width=True)
    rk_reg_pdf(rows, period)

def _bill_table(df, acts):
    """List: line par click karke bill chunein; aakhri mein Edit / Delete."""
    st.caption("👇 List mein kisi bhi bill ki line par click karein, neeche uske Edit / PDF / Print button aa jayenge.")
    return sel_table(df, acts, "sb_table")


def _bill_pick_ui(shown, sel):
    """List click ya Bill number se ek bill chunein; kuch na chuna ho to None."""
    _click_wins(sel, "sb_jump", "_sb_last")
    j1, _j2 = st.columns([3, 1])
    jn = j1.text_input("Ya Bill number likhein", key="sb_jump", placeholder="Bill number").strip().upper()
    if jn:
        hit = [i for i, r in enumerate(shown) if str((r.get("bill") or {}).get("inv_no", "")).strip().upper() == jn]
        if not hit:
            j1.caption("Ye Bill number list mein nahi mila.")
            return None
        pick = hit[0]
    elif sel and sel[0] < len(shown):
        pick = sel[0]
    else:
        st.info("Upar list mein bill par click karein (ya Bill number likhein).")
        return None
    r_ = shown[pick]; b_ = r_.get("bill") or {}
    st.markdown(f"**Chuna gaya Bill: {b_.get('inv_no', '')}** | {b_.get('buyer', '')} | LR {r_.get('lr_no', '')}")
    return pick


def saved_bills_page():
    ss = st.session_state
    st.subheader("🗂️ Saved Bills")
    try:
        rows = [r for r in lr_all(True) if (r.get("bill") or {}).get("inv_no")]
    except Exception as e:
        st.error(f"Bills nahi mil paye: {e}"); return
    if not rows:
        st.info("Abhi koi bill save nahi hua. LR ka bill '🧾 Bill' section se banayein."); return
    def bdate(r):
        try:
            return dt.date.fromisoformat(str(r["bill"].get("inv_date")))
        except ValueError:
            return None
    q = st.text_input("🔍 Dhoondhein (Invoice No / Party / GSTIN / LR No / Truck)", key="sb_q").strip().lower()
    ds = [x for x in (bdate(r) for r in rows) if x]
    f1, f2 = st.columns(2)
    d_from = f1.date_input("Kab se", value=min(ds) if ds else dt.date.today(), format="DD-MM-YYYY", key="sb_from")
    d_to = f2.date_input("Kab tak", value=max(ds + [dt.date.today()]), format="DD-MM-YYYY", key="sb_to")
    def keep(r):
        b = r["bill"]; dd = bdate(r)
        if dd and not (d_from <= dd <= d_to):
            return False
        hay = " ".join(str(x) for x in (b.get("inv_no"), b.get("buyer"), b.get("buyer_gstin"), r["lr_no"], " ".join(b.get("lrs") or []), b.get("vehicle"), r.get("truck"))).lower()
        return q in hay if q else True
    shown = sorted([r for r in rows if keep(r)], key=lambda r: (bdate(r) or dt.date.min, str(r["bill"].get("inv_no"))), reverse=True)
    tot_t = tot_g = 0.0
    table = []
    for r in shown:
        b = r["bill"]; tc = tax_calc(b); taxable, grand = tc["taxable"], tc["grand"]
        tot_t += taxable; tot_g += grand
        table.append({"Invoice No": b.get("inv_no"), "Date": fmt_d(b.get("inv_date")), "LR No": "Bina LR" if is_nolr(r) else ", ".join(b.get("lrs") or [r["lr_no"]]),
                      "Party (Bill to)": b.get("buyer"), "GSTIN": b.get("buyer_gstin", ""),
                      "GST type": TAX_OPTS[tax_mode(b.get("tax"))], "Freight": inr(taxable - sum(num(x.get("pickup")) for x in bill_lines(r, b))),
                      "Pickup": inr(sum(num(x.get("pickup")) for x in bill_lines(r, b))), "GST": inr(tc["tax"]), "Bill Total": inr(grand)})
    st.write(f"**{len(shown)} bill**  |  Freight + Pickup: Rs {inr(tot_t)}  |  Bill Total: Rs {inr(tot_g)}")
    if not shown:
        st.info("In filters mein koi bill nahi mila."); return
    import pandas as pd
    _sel = _bill_table(pd.DataFrame(table), [A_bill(r) for r in shown])
    idx = _bill_pick_ui(shown, _sel)
    if idx is None:
        return
    r = shown[idx]; b = r["bill"]
    try:
        sheet_choice("BILL", "sheet_sb"); oth = None
        if sheet_mode("BILL") == "2":
            oi = st.selectbox("A4 ke doosre aadhe hisse mein", [i for i in range(len(shown)) if i != idx], index=None, key="sb_second",
                              placeholder="Isi bill ki doosri copy (ya doosra bill chunein)",
                              format_func=lambda i: f"{shown[i]['bill'].get('inv_no')} | {shown[i]['bill'].get('buyer')} | Rs {table[i]['Bill Total']}")
            oth = make_bill_pdf(shown[oi], shown[oi]["bill"]) if oi is not None else None
        pdf = sheet_pdf("BILL", make_bill_pdf(r, b), oth)
    except Exception as e:
        st.error(f"Bill PDF nahi bani: {e}"); return
    c1, c2 = st.columns(2)
    c1.button("✏️ Bill kholein / badlein", type="primary", use_container_width=True, on_click=open_bill_cb, args=(r["lr_no"],))
    c2.download_button("📄 Bill PDF download", pdf, file_name=bill_pdf_name(r, b), mime="application/pdf", use_container_width=True)
    delete_ui("bill", r["lr_no"], f"Bill {b.get('inv_no', '')}", "Sirf bill hatega, LR saved rahenge.")
    p1, p2 = st.columns(2)
    with p1:
        print_button(pdf, f"🖨️ Bill {b.get('inv_no', '')} Print", "sbp")
    with p2:
        try:
            print_button(sheet_pdf("LR", make_pdf(r)), f"🖨️ LR {r['lr_no']} Print", "sbl")
        except Exception:
            pass
    with st.expander("👁️ Bill ka preview"):
        try:
            st.image(pdf_to_png(pdf), use_container_width=True)
        except Exception as e:
            st.caption(f"Preview nahi bana: {e}")

# ---------- REPORTS: din-wise / mahine-wise LR report (screen + Excel) ----------
def _lr_date(r):
    try:
        return dt.date.fromisoformat(str(r.get("date")))
    except ValueError:
        return None

def report_data(d_from, d_to):
    rows = []
    for r in lr_all():
        dd = _lr_date(r)
        if dd and d_from <= dd <= d_to:
            t = lr_totals(r)   # report ka Total = Freight + Pickup + GST (LR ka Grand Total)
            rows.append(dict(r, only_freight=num(r.get("freight")), freight=t["gross"], advance=t["adv"]))
    return sorted(rows, key=lambda r: (_lr_date(r), str(r["lr_no"])))

def _months(d_from, d_to):
    out, y, m = [], d_from.year, d_from.month
    while (y, m) <= (d_to.year, d_to.month):
        out.append(dt.date(y, m, 1)); m += 1
        if m == 13:
            y, m = y + 1, 1
    return out

def report_xlsx(rows, d_from, d_to):
    """3 sheet: Day-wise, Month-wise (dono formulas se LR Details par), aur LR Details."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    ORANGE, BLUE, BAND, TOT = "E65100", "0D47A1", "F7F9FC", "FFF3E0"
    thin = Side(style="thin", color="9E9E9E"); box = Border(left=thin, right=thin, top=thin, bottom=thin)
    F = lambda **k: Font(name="Arial", **k)
    MONEY = '#,##0.00;-#,##0.00;"-"'; CNT = '0;-0;"-"'
    period = f"{d_from.strftime('%d-%m-%Y')} to {d_to.strftime('%d-%m-%Y')}"
    wb = Workbook()

    def header(ws, title, ncol, widths):
        cols = [chr(65 + i) for i in range(ncol)]; lc = cols[-1]
        for col, w in zip(cols, widths):
            ws.column_dimensions[col].width = w
        def band(row, text, size, color, bold=True, fill=None, h=None):
            ws.merge_cells(f"A{row}:{lc}{row}"); c = ws[f"A{row}"]; c.value = text
            c.font = F(size=size, bold=bold, color=color); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            if fill:
                for col in cols:
                    ws[f"{col}{row}"].fill = PatternFill("solid", fgColor=fill)
            if h:
                ws.row_dimensions[row].height = h
        band(1, cfg("COMPANY_NAME", "Transport Company").upper(), 16, ORANGE, h=26)
        band(2, cfg("COMPANY_ADDRESS").replace("\n", ", "), 9.5, "333333", bold=False, h=15)
        info = [x for x in (f"GSTIN: {cfg('GSTIN')}" if cfg("GSTIN") else "", f"Mob: {cfg('MOBILES')}" if cfg("MOBILES") else "") if x]
        band(3, "     |     ".join(info), 9, "333333", bold=False, h=15)
        band(4, f"{title}   ({period})", 12.5, "FFFFFF", fill=BLUE, h=22)
        ws.row_dimensions[5].height = 6
        ws.sheet_view.showGridLines = False
        ws.page_setup.paperSize = ws.PAPERSIZE_A4; ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True; ws.print_options.horizontalCentered = True
        ws.page_margins.left = ws.page_margins.right = 0.4
        ws.oddFooter.center.text = "Page &P of &N"; ws.oddFooter.right.text = cfg("COMPANY_NAME"); ws.oddFooter.right.size = 8
        return cols

    def head_row(ws, heads, r=6):
        for i, h in enumerate(heads):
            c = ws.cell(r, i + 1, h); c.font = F(size=10, bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor=ORANGE); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True); c.border = box
        ws.row_dimensions[r].height = 30

    def style_row(ws, r, n, ncol, center=(), fmt=None, total=False):
        for col in range(1, ncol + 1):
            c = ws.cell(r, col); c.border = box; c.font = F(size=10, bold=total)
            c.alignment = Alignment(horizontal="center" if col in center else ("right" if fmt and col in fmt else "left"), vertical="center", indent=0 if (col in center or (fmt and col in fmt)) else 1)
            if total:
                c.fill = PatternFill("solid", fgColor=TOT)
            elif n % 2:
                c.fill = PatternFill("solid", fgColor=BAND)
            if fmt and col in fmt:
                c.number_format = fmt[col]

    # ---- LR Details (pehle bana lete hain, baaki sheet isse formulas lete hain) ----
    det = wb.active; det.title = "LR Details"
    wd = header(det, "LR DETAILS", 13, (6, 11, 11, 26, 26, 13, 13, 13, 11, 10, 13, 13, 13))
    head_row(det, ["SN", "Date", "LR Number", "Consignor", "Consignee", "From", "To", "Train / Vehicle", "Weight", "Freight Type",
                   "Total (Freight+Pickup+GST)", "Advance (Rs)", "Balance (Rs)"])
    FIRST = 7
    for n, r in enumerate(rows):
        i = FIRST + n
        vals = [n + 1, _lr_date(r), str(r["lr_no"]), r.get("consignor", ""), r.get("consignee", ""), r.get("frm", ""), r.get("to", ""),
                r.get("truck", ""), wtxt(r), r.get("ftype", ""), num(r.get("freight")), num(r.get("advance"))]
        for col, v in enumerate(vals, 1):
            det.cell(i, col, v)
        det.cell(i, 13, f"=K{i}-L{i}")
        style_row(det, i, n, 13, center=(1, 2, 3, 8, 10), fmt={11: MONEY, 12: MONEY, 13: MONEY})
        det.cell(i, 2).number_format = "dd-mm-yyyy"
        _xl_wrap_row(det, i, [(4, 26), (5, 26), (6, 13), (7, 13), (8, 13), (9, 11)])
    last = FIRST + max(len(rows), 1) - 1
    tr = last + 1
    det.cell(tr, 1, "Total"); det.merge_cells(f"A{tr}:J{tr}")
    for col, L in ((11, "K"), (12, "L"), (13, "M")):
        det.cell(tr, col, f"=SUM({L}{FIRST}:{L}{last})")
    style_row(det, tr, 0, 13, center=(1,), fmt={11: MONEY, 12: MONEY, 13: MONEY}, total=True)
    det.freeze_panes = f"A{FIRST}"; det.auto_filter.ref = f"A6:M{last}"; det.print_title_rows = "6:6"
    det.page_setup.orientation = "landscape"
    RNG = lambda col: f"'LR Details'!${col}${FIRST}:${col}${last}"

    # ---- Day-wise ----
    dw = wb.create_sheet("Day-wise", 0)
    header(dw, "DAY-WISE LR REPORT", 7, (6, 13, 12, 10, 16, 16, 16))
    head_row(dw, ["SN", "Date", "Day", "No. of LR", "Total (Freight+Pickup+GST)", "Advance (Rs)", "Balance (Rs)"])
    days = [d_from + dt.timedelta(days=k) for k in range((d_to - d_from).days + 1)]
    for n, day in enumerate(days):
        i = FIRST + n
        dw.cell(i, 1, n + 1); dw.cell(i, 2, day); dw.cell(i, 3, day.strftime("%A"))
        dw.cell(i, 4, f"=COUNTIFS({RNG('B')},B{i})")
        dw.cell(i, 5, f"=SUMIFS({RNG('K')},{RNG('B')},B{i})")
        dw.cell(i, 6, f"=SUMIFS({RNG('L')},{RNG('B')},B{i})")
        dw.cell(i, 7, f"=E{i}-F{i}")
        style_row(dw, i, n, 7, center=(1, 2, 3, 4), fmt={4: CNT, 5: MONEY, 6: MONEY, 7: MONEY})
        dw.cell(i, 2).number_format = "dd-mm-yyyy"
    dl = FIRST + len(days) - 1; t = dl + 1
    dw.cell(t, 1, "Total"); dw.merge_cells(f"A{t}:C{t}")
    for col, L in ((4, "D"), (5, "E"), (6, "F"), (7, "G")):
        dw.cell(t, col, f"=SUM({L}{FIRST}:{L}{dl})")
    style_row(dw, t, 0, 7, center=(1, 4), fmt={4: CNT, 5: MONEY, 6: MONEY, 7: MONEY}, total=True)
    dw.freeze_panes = f"A{FIRST}"; dw.print_title_rows = "6:6"; dw.page_setup.orientation = "portrait"

    # ---- Month-wise ----
    mw = wb.create_sheet("Month-wise", 1)
    header(mw, "MONTH-WISE LR REPORT", 6, (6, 16, 10, 17, 17, 17))
    head_row(mw, ["SN", "Month", "No. of LR", "Total (Freight+Pickup+GST)", "Advance (Rs)", "Balance (Rs)"])
    months = _months(d_from, d_to)
    for n, m1 in enumerate(months):
        i = FIRST + n
        nxt = dt.date(m1.year + (m1.month == 12), m1.month % 12 + 1, 1)
        lo, hi = max(m1, d_from), min(nxt - dt.timedelta(days=1), d_to)
        mw.cell(i, 1, n + 1); mw.cell(i, 2, m1.strftime("%B %Y"))
        cond = f'{RNG("B")},">="&DATE({lo.year},{lo.month},{lo.day}),{RNG("B")},"<="&DATE({hi.year},{hi.month},{hi.day})'
        mw.cell(i, 3, f"=COUNTIFS({cond})")
        mw.cell(i, 4, f"=SUMIFS({RNG('K')},{cond})")
        mw.cell(i, 5, f"=SUMIFS({RNG('L')},{cond})")
        mw.cell(i, 6, f"=D{i}-E{i}")
        style_row(mw, i, n, 6, center=(1, 2, 3), fmt={3: CNT, 4: MONEY, 5: MONEY, 6: MONEY})
    ml = FIRST + len(months) - 1; t = ml + 1
    mw.cell(t, 1, "Total"); mw.merge_cells(f"A{t}:B{t}")
    for col, L in ((3, "C"), (4, "D"), (5, "E"), (6, "F")):
        mw.cell(t, col, f"=SUM({L}{FIRST}:{L}{ml})")
    style_row(mw, t, 0, 6, center=(1, 3), fmt={3: CNT, 4: MONEY, 5: MONEY, 6: MONEY}, total=True)
    mw.freeze_panes = f"A{FIRST}"; mw.page_setup.orientation = "portrait"
    wb.active = 0
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()

def reports_page():
    import pandas as pd
    st.subheader("📊 LR Reports")
    today = dt.date.today()
    fy0 = today.year if today.month >= 4 else today.year - 1
    mode = st.radio("Kis samay ki report?", ["Is mahina", "Mahina chunein", "Financial year", "Apni dates"], horizontal=True, key="rp_mode")
    if mode == "Is mahina":
        d_from, d_to = today.replace(day=1), today
    elif mode == "Mahina chunein":
        opts = []
        y, m = today.year, today.month
        for _ in range(24):
            opts.append(dt.date(y, m, 1)); m -= 1
            if m == 0:
                y, m = y - 1, 12
        m1 = st.selectbox("Mahina", opts, format_func=lambda x: x.strftime("%B %Y"), key="rp_month")
        nxt = dt.date(m1.year + (m1.month == 12), m1.month % 12 + 1, 1)
        d_from, d_to = m1, min(nxt - dt.timedelta(days=1), today) if m1 <= today else nxt - dt.timedelta(days=1)
    elif mode == "Financial year":
        fy = st.selectbox("Financial year", [fy0 - k for k in range(5)], format_func=lambda y: f"{y}-{str(y + 1)[2:]} (Apr {y} - Mar {y + 1})", key="rp_fy")
        d_from, d_to = dt.date(fy, 4, 1), min(dt.date(fy + 1, 3, 31), today)
    else:
        c1, c2 = st.columns(2)
        d_from = c1.date_input("Kab se", value=today.replace(day=1), format="DD-MM-YYYY", key="rp_from")
        d_to = c2.date_input("Kab tak", value=today, format="DD-MM-YYYY", key="rp_to")
        if d_to < d_from:
            st.error("'Kab tak' ki date 'Kab se' ke baad honi chahiye."); return
    try:
        rows = report_data(d_from, d_to)
    except Exception as e:
        st.error(f"LR nahi mil paye: {e}"); return
    fr = sum(num(r.get("freight")) for r in rows); adv = sum(num(r.get("advance")) for r in rows)
    st.caption(f"{d_from.strftime('%d-%m-%Y')} se {d_to.strftime('%d-%m-%Y')}")
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Kul LR", len(rows)); k2.metric("Total (GST sahit)", f"₹ {inr(fr)}"); k3.metric("Advance", f"₹ {inr(adv)}"); k4.metric("Balance", f"₹ {inr(fr - adv)}")
    if not rows:
        st.info("Is samay mein koi LR nahi bani.")
    t1, t2, t3 = st.tabs(["📅 Day-wise", "🗓️ Month-wise", "📄 LR list"])
    with t1:
        by = {}
        for r in rows:
            g = by.setdefault(_lr_date(r), [0, 0.0, 0.0]); g[0] += 1; g[1] += num(r.get("freight")); g[2] += num(r.get("advance"))
        st.dataframe(pd.DataFrame([{"Date": dd.strftime("%d-%m-%Y"), "Day": dd.strftime("%A"), "No. of LR": v[0],
                                    "Total": inr(v[1]), "Advance": inr(v[2]), "Balance": inr(v[1] - v[2])}
                                   for dd, v in sorted(by.items())]), hide_index=True, use_container_width=True)
        st.caption("Screen par sirf LR wale din. Excel mein poore samay ka har din aata hai.")
    with t2:
        bm = {}
        for r in rows:
            k = _lr_date(r).replace(day=1); g = bm.setdefault(k, [0, 0.0, 0.0]); g[0] += 1; g[1] += num(r.get("freight")); g[2] += num(r.get("advance"))
        st.dataframe(pd.DataFrame([{"Month": k.strftime("%B %Y"), "No. of LR": v[0], "Total": inr(v[1]), "Advance": inr(v[2]),
                                    "Balance": inr(v[1] - v[2])} for k, v in sorted(bm.items())]), hide_index=True, use_container_width=True)
    with t3:
        pick_table(pd.DataFrame([{"Date": _lr_date(r).strftime("%d-%m-%Y"), "LR No": r["lr_no"], "Consignor": r.get("consignor", ""),
                                    "Consignee": r.get("consignee", ""), "From": r.get("frm", ""), "To": r.get("to", ""),
                                    "Train": r.get("truck", ""), "Freight": inr(r["only_freight"]), "Pickup": inr(num(r.get("pickup"))), "Total (GST sahit)": inr(num(r.get("freight")))} for r in rows]), [A_lr(r) for r in rows], "tb3")
        st.caption(CLICK)
    st.download_button("📥 Excel Report download karein (Day-wise + Month-wise + LR Details)", report_xlsx(rows, d_from, d_to),
                       file_name=f"LR_Report_{d_from.strftime('%d-%m-%Y')}_to_{d_to.strftime('%d-%m-%Y')}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary", use_container_width=True)
    rk_lr_pdf(rows, d_from, d_to)

# ---------- Password (login ID nahi, sirf password) ----------
import secrets as _secrets

def _pw_hash(pw, salt=None):
    salt = salt or _secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), 200_000).hex()
    return f"{salt}${h}"

def _pw_ok(pw, stored):
    try:
        salt, h = stored.split("$", 1)
        return hmac.compare_digest(_pw_hash(pw, salt).split("$", 1)[1], h)
    except Exception:
        return False

def pw_get():
    """Saved password ka hash ('' = abhi password nahi bana). Online ho to Supabase, warna lr.db."""
    sb = _sb()
    if sb:
        import requests
        r = requests.get(sb[0] + f"/rest/v1/{SB_TABLE}?select=data&lr_no=eq.{PW_ROW}", headers=sb[1], timeout=20)
        _chk(r)
        rows = r.json()
        return rows[0]["data"] if rows else ""
    with db() as c:
        r = c.execute("select v from settings where k='APP_PASSWORD_HASH'").fetchone()
    return r[0] if r and r[0] else ""

def pw_set(pw):
    hv = _pw_hash(pw)
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        r = requests.post(sb[0] + "/rest/v1/" + SB_TABLE + "?on_conflict=lr_no", headers=h, timeout=20,
                          json={"lr_no": PW_ROW, "data": hv, "updated": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"})
        _chk(r)
        return
    with db() as c:
        c.execute("insert or replace into settings values('APP_PASSWORD_HASH', ?)", (hv,))

def pw_check(pw, stored):
    """Saved password, ya secrets ka MASTER_PASSWORD (password bhool jaane par)."""
    master = str(S.get("MASTER_PASSWORD", "")).strip()
    return bool(pw) and ((stored and _pw_ok(pw, stored)) or (master and hmac.compare_digest(pw, master)))

def _login_header(name, emoji="🚚", logo_file="msl_blue.png"):
    """Login page par beech mein company ka logo aur naam (logo na ho to purana title)."""
    import base64, html as _h
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), logo_file)
    if os.path.exists(p):
        try:
            b64 = base64.b64encode(open(p, "rb").read()).decode()
            st.markdown(
                f'<div style="text-align:center;margin:6px 0 2px"><img src="data:image/png;base64,{b64}" '
                f'style="max-height:140px;max-width:85%;object-fit:contain"></div>'
                f'<h2 style="text-align:center;margin:4px 0 10px">{_h.escape(str(name))}</h2>', unsafe_allow_html=True)
            return
        except Exception:
            pass
    st.title(f"{emoji} {name}")


def login_gate():
    ss = st.session_state
    if ss.get("auth"):
        return
    try:
        stored = pw_get()
    except Exception as e:
        st.error(f"Password check nahi ho paya: {e}")
        st.stop()
    _login_header((cfg("COMPANY_NAME") or "Voice LR"), "🚂")
    if not stored:
        st.subheader("🔐 Naya password banayein")
        st.caption("Pehli baar: app ke liye password rakhein. Aage se app kholne par sirf yahi password daalna hoga.")
        with st.form("pw_new"):
            p1 = st.text_input("Naya password", type="password")
            p2 = st.text_input("Password dobara", type="password")
            if st.form_submit_button("✅ Password set karein", type="primary", use_container_width=True):
                if len(p1) < 4:
                    st.error("Password kam se kam 4 akshar ka rakhein.")
                elif p1 != p2:
                    st.error("Dono password ek jaise nahi hain.")
                else:
                    try:
                        pw_set(p1); ss["auth"] = True; st.rerun()
                    except Exception as e:
                        st.error(f"Password save nahi hua: {e}")
    else:
        st.subheader("🔐 Password daalein")
        with st.form("pw_login"):
            p = st.text_input("Password", type="password")
            if st.form_submit_button("🔓 Kholein", type="primary", use_container_width=True):
                if pw_check(p, stored):
                    ss["auth"] = True; st.rerun()
                else:
                    st.error("Password galat hai.")
    st.stop()

# ---------- QR viewer: QR scan karne par LR khulta hai ----------
if "lr" in st.query_params or "no" in st.query_params:
    try:
        if "no" in st.query_params:
            _no = str(st.query_params["no"])
            if not S.get("QR_SECRET") or not hmac.compare_digest(lr_no_sig(_no), str(st.query_params.get("k", ""))):
                raise ValueError("signature galat")
            _d = next((x for x in lr_all() if _norm_no(x["lr_no"]) == _norm_no(_no)), None)
            if not _d:
                st.warning("Ye LR abhi save nahi hui hai ya hata di gayi hai."); st.stop()
        else:
            _d = lr_from_token(str(st.query_params["lr"]))
        st.title("🚂 " + (cfg("COMPANY_NAME") or "LR"))
        st.subheader(f"TCR No: {_d['lr_no']}")
        _pdf = make_pdf(_d)
        _png = pdf_to_png(_pdf)
        if _png:
            st.image(_png, use_container_width=True)
        else:
            st.info(f"{_d['frm']} se {_d['to']} | {_d['consignor']} -> {_d['consignee']}")
        st.download_button("📄 LR PDF download karein", _pdf, file_name=pdf_name(_d), mime="application/pdf",
                           use_container_width=True, type="primary")
    except Exception:
        st.error("Ye LR link sahi nahi hai ya badal diya gaya hai. Nayi QR scan karein.")
    st.stop()


# ---------- Bill QR viewer: QR scan karne par bill khulta hai ----------
if "bill" in st.query_params or "bno" in st.query_params:
    try:
        if "bno" in st.query_params:
            _no = str(st.query_params["bno"])
            if not S.get("QR_SECRET") or not hmac.compare_digest(bill_no_sig(_no), str(st.query_params.get("k", ""))):
                raise ValueError("signature galat")
            _d = next((x for x in lr_all() if _norm_no(x["lr_no"]) == _norm_no(_no)), None) or {}
            _b = _d.get("bill")
            if not _b:
                st.warning("Ye bill abhi save nahi hua hai ya hata diya gaya hai."); st.stop()
        else:
            _d, _b = bill_from_token(str(st.query_params["bill"]))
        st.title("🧾 " + (cfg("COMPANY_NAME") or "Invoice"))
        st.subheader(f"Invoice No: {_b['inv_no']}  |  TCR: {_d['lr_no']}")
        _pdf = make_bill_pdf(_d, _b)
        _png = pdf_to_png(_pdf)
        if _png:
            st.image(_png, use_container_width=True)
        st.download_button("📄 Bill PDF download karein", _pdf, file_name=bill_pdf_name(_d, _b), mime="application/pdf",
                           use_container_width=True, type="primary")
    except Exception:
        st.error("Ye bill link sahi nahi hai ya badal diya gaya hai. Nayi QR scan karein.")
    st.stop()


# ---------- SOFTWARE_ACCESS (Secrets): "on" / "off" - poora software chalu ya band ----------
def access_on():
    """Secrets mein SOFTWARE_ACCESS na ho to chalu. off / false / no / 0 / band = band."""
    v = next((v for k, v in S.items() if str(k).strip().upper() == "SOFTWARE_ACCESS"), "on")
    return str(v).strip().lower() not in ("off", "false", "no", "0", "band", "stop", "disabled")

if not access_on():
    st.session_state["auth"] = False      # jo pehle se login hain wo bhi bahar
    _login_header(cfg("COMPANY_NAME") or "Voice LR")
    st.error("🔒 Software ka access abhi band hai.")
    st.info(str(S.get("ACCESS_MESSAGE") or "Dobara chalu karwane ke liye SSG Softech Solution se sampark karein: 9993199719"))
    st.caption("Aapka saara data surakshit hai.")
    st.stop()

login_gate()

# ---------- UI ----------
init()   # yahan, taaki saare helper functions pehle ban chuke hon (warna agla LR number galat aata tha)
st.title("🎤 बोलकर या फॉर्म भरकर LR (TCR) बनाएं")
with st.expander("📲 Mobile par icon banayein – baar baar WhatsApp mein link na dhoondhein"):
    st.markdown(
        "Ek baar ye kar lein, phir mobile ki screen par software ka **icon** ban jayega. Us par tap karte hi software seedha khulega.\n\n"
        "**Android (Chrome):**\n"
        "1. Ye software **Chrome** mein kholein (WhatsApp ke andar khula ho to upar ⋮ dabakar **Open in Chrome** chunein).\n"
        "2. Chrome mein upar daayein **⋮ (teen dot)** dabayein.\n"
        "3. **Add to Home screen** (ya *Home screen par jodein*) dabayein, naam rakhein, phir **Add**.\n\n"
        "**iPhone (Safari):**\n"
        "1. Ye software **Safari** mein kholein.\n"
        "2. Neeche **Share ⬆️** button dabayein.\n"
        "3. **Add to Home Screen** chunkar **Add** dabayein.\n\n"
        "💡 Computer par: Chrome mein upar address bar ke paas ⭐ dabakar bookmark kar lein, ya ⋮ → *Cast, save and share* → **Install page as app**."
    )
st.caption(cfg("COMPANY_NAME"))
# ---------- 💾 Backup / Restore (saara data ek file mein; password kabhi file mein nahi jaata) ----------
def _bk_skip(k):
    k = str(k or "")
    return k == globals().get("PW_ROW", "__APP_PASSWORD__") or "PASSWORD" in k.upper()

def _bk_sb_fetch(sb):
    import requests
    out, off = [], 0
    while True:
        r = requests.get(sb[0] + "/rest/v1/" + SB_TABLE + f"?select=lr_no,data,updated&order=lr_no.asc&limit=1000&offset={off}", headers=sb[1], timeout=60)
        _chk(r)
        part = r.json()
        out += part; off += len(part)
        if len(part) < 1000:
            return out

def backup_make():
    """Saare LR, bill, party aur settings ek JSON dict mein."""
    out = {"app": "VoiceLR", "made": dt.datetime.now().isoformat(timespec="seconds"), "version": 1,
           "rows": [], "settings": {}, "parties": []}
    sb = _sb()
    if sb:
        for x in _bk_sb_fetch(sb):
            if not _bk_skip(x.get("lr_no")):
                out["rows"].append({"lr_no": x["lr_no"], "data": x.get("data") or "", "updated": x.get("updated") or ""})
    else:
        for d in lr_all(True):
            out["rows"].append({"lr_no": d["lr_no"], "data": json.dumps(lr_pack(d), ensure_ascii=False), "updated": d.get("_updated", "")})
    with db() as c:   # Company Details aur baaki settings
        try:
            for k, v in c.execute("select k, v from settings"):
                if not _bk_skip(k):
                    out["settings"][k] = v
        except Exception:
            pass
        try:
            out["parties"] = [r[0] for r in c.execute("select name from parties")]
        except Exception:
            pass
    return out

def backup_excel(bk):
    """Padhne layak Excel: LR sheet + Bills sheet (sirf dekhne/rakhne ke liye; restore JSON se hota hai)."""
    import io
    lrs, bills = [], []
    for x in bk["rows"]:
        if str(x["lr_no"]).startswith("__"):
            continue
        try:
            d = json.loads(x["data"])
        except Exception:
            continue
        try:
            pk, pg, ds = items_summary(d.get("items") or [])
        except Exception:
            pk, pg, ds = d.get("packages", ""), d.get("packing", ""), d.get("descr", "")
        lrs.append({"LR No": d.get("lr_no", ""), "Date": d.get("date", ""), "Consignor": d.get("consignor", ""),
                    "Consignee": d.get("consignee", ""), "From": d.get("frm", ""), "To": d.get("to", ""),
                    "Truck": d.get("truck", ""), "Packages": pk, "Packing": pg, "Description": ds,
                    "Weight": d.get("weight", ""), "Freight": d.get("freight", ""), "Advance": d.get("advance", ""),
                    "Pay Type": d.get("ftype", ""), "PO No": d.get("po_no", ""), "Bill No": (d.get("bill") or {}).get("inv_no", "")})
        b = d.get("bill")
        if b:
            bills.append({"Bill No": b.get("inv_no", ""), "Bill Date": b.get("inv_date", ""), "Party": b.get("buyer", ""),
                          "LR No": d.get("lr_no", ""), "Amount": b.get("amount", "") or d.get("freight", ""),
                          "Tax": b.get("tax", ""), "Remarks": b.get("remarks", "")})
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        pd.DataFrame(lrs or [{"LR No": ""}]).to_excel(w, sheet_name="LR", index=False)
        pd.DataFrame(bills or [{"Bill No": ""}]).to_excel(w, sheet_name="Bills", index=False)
    return buf.getvalue(), len(lrs), len(bills)

def backup_restore(bk):
    """Backup file ka data wapas daalta hai. Jo LR software mein abhi hain aur file mein nahi, wo nahi mitte."""
    rows = [x for x in bk.get("rows", []) if x.get("lr_no") and not _bk_skip(x.get("lr_no"))]
    n = 0
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        for i in range(0, len(rows), 500):
            part = [{"lr_no": x["lr_no"], "data": x["data"], "updated": x.get("updated") or "2000-01-01T00:00:00Z"} for x in rows[i:i + 500]]
            r = requests.post(sb[0] + "/rest/v1/" + SB_TABLE + "?on_conflict=lr_no", headers=h, timeout=60, json=part)
            _chk(r)
        n = len([x for x in rows if not str(x["lr_no"]).startswith("__")])
    else:
        for x in rows:
            if str(x["lr_no"]).startswith("__"):
                kv_set(x["lr_no"], x["data"])
                continue
            try:
                d = json.loads(x["data"])
            except Exception:
                continue
            d.setdefault("lr_no", x["lr_no"])
            try:
                d["packages"], d["packing"], d["descr"] = items_summary(d.get("items") or [])
            except Exception:
                pass
            for k in ("consignor", "consignee"):
                d.setdefault(k, "")
            lr_save(d); n += 1
    with db() as c:
        for k, v in (bk.get("settings") or {}).items():
            if not _bk_skip(k):
                c.execute("insert or replace into settings values(?,?)", (k, v))
        for p in bk.get("parties") or []:
            try:
                c.execute("insert or ignore into parties values(?)", (p,))
            except Exception:
                pass
    try:
        _lr_cache().clear()
    except Exception:
        pass
    st.cache_data.clear()
    return n

def backup_page():
    st.subheader("💾 Data Backup / Restore")
    if "is_super" in globals() and not is_super():
        st.warning("Backup / Restore sirf Super Admin kar sakta hai.")
        return
    try:
        where = storage_mode()
    except Exception:
        where = "Supabase (online)" if _sb() else "Is computer ki file"
    st.caption(f"Data abhi yahan hai: **{where}**. Hafte mein kam se kam ek baar backup download karke mobile / computer / Google Drive mein rakh lein.")
    st.markdown("#### 1️⃣ Backup download karein")
    if st.button("📦 Backup taiyaar karein", type="primary", key="bk_make"):
        try:
            with st.spinner("Saara data ikattha ho raha hai..."):
                bk = backup_make()
                st.session_state["_bk"] = (json.dumps(bk, ensure_ascii=False).encode("utf-8"), backup_excel(bk), bk["made"])
        except Exception as e:
            st.error(f"Backup nahi ban paya: {e}")
    if st.session_state.get("_bk"):
        js, (xl, n_lr, n_bill), made = st.session_state["_bk"]
        stamp = made[:16].replace(":", "-").replace("T", "_")
        st.success(f"Backup taiyaar ({made[:16].replace('T', ' ')}): **{n_lr} LR**, **{n_bill} Bill**.")
        a, b_ = st.columns(2)
        a.download_button("⬇️ Poora Backup (.json) – restore ke liye", js, f"VoiceLR_Backup_{stamp}.json", "application/json",
                          use_container_width=True, key="bk_dl_json")
        b_.download_button("⬇️ Excel (LR + Bills) – dekhne ke liye", xl, f"VoiceLR_Data_{stamp}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True, key="bk_dl_xl")
        st.caption("🔒 Password backup file mein nahi jaata. JSON file sambhal kar rakhein, isme aapka poora data hai.")
    st.divider()
    st.markdown("#### 2️⃣ Backup se data wapas laayein (Restore)")
    st.caption("Pehle liya hua **.json** backup chunein. File ke LR / Bill software mein wapas aa jayenge. Jo LR abhi software mein hain aur file mein nahi, wo nahi mitenge. Same LR number ho to file wala data lag jayega.")
    up = st.file_uploader("Backup file (.json)", type=["json"], key="bk_up")
    if up is not None:
        try:
            bk = json.loads(up.getvalue().decode("utf-8"))
            assert isinstance(bk, dict) and isinstance(bk.get("rows"), list)
        except Exception:
            st.error("Ye sahi backup file nahi hai. Isi software ka '📦 Backup' wala .json file chunein.")
            return
        n = len([x for x in bk["rows"] if not str(x.get("lr_no", "")).startswith("__")])
        nb = 0
        for x in bk["rows"]:
            try:
                nb += 1 if json.loads(x.get("data") or "{}").get("bill") else 0
            except Exception:
                pass
        st.info(f"File: {str(bk.get('made', ''))[:16].replace('T', ' ')} ka backup – **{n} LR**, **{nb} Bill**.")
        ok = st.checkbox("Haan, main is backup ka data software mein wapas daalna chahta hoon", key="bk_ok")
        if st.button("♻️ Restore karein", type="primary", disabled=not ok, key="bk_restore"):
            try:
                with st.spinner("Data wapas daala ja raha hai..."):
                    cnt = backup_restore(bk)
                st.success(f"✅ {cnt} LR wapas aa gaye. 'Saved LR' / 'Saved Bills' mein dekh lein.")
            except Exception as e:
                st.error(f"Restore nahi ho paya: {e}")

# ===================== TURANT DELETE + "WAPAS LAAYEIN" + HAR LINE MEIN EDIT / DELETE =====================
# Ek click = delete (kuch poochha nahi jaata). Usi page par "Wapas laayein" se entry jaisi thi waisi hi laut aati hai.
HAS_BTN = hasattr(st.column_config, "ButtonColumn")   # list ke andar button (naya Streamlit)
CLICK = "👉 Har line ke aakhir mein ✏️ Edit aur 🗑️ Delete hai (mobile par list ko side mein khiskayein)." if HAS_BTN else "👆 Line par click karein, neeche Edit aur Delete aayega."
_FULL = {"width": "stretch"} if tuple(int(x) for x in re.findall(r"\d+", st.__version__)[:2]) >= (1, 52) else {"use_container_width": True}

def _can_del():
    return True

def _row_url(sb):
    return sb[0] + "/rest/v1/" + SB_TABLE

def _row_get(key):
    """Database ki ek poori line jaisi hai waisi (na ho to None)."""
    sb = _sb(); key = str(key)
    if sb:
        import requests
        r = requests.get(_row_url(sb), headers=sb[1], params={"select": "lr_no,data,updated", "lr_no": "eq." + key}, timeout=20)
        _chk(r); j = r.json()
        return j[0] if j else None
    with db() as c:
        if key.startswith("__"):
            r = c.execute("select v from settings where k=?", (key,)).fetchone()
            return {"data": r[0]} if r else None
        c.row_factory = sqlite3.Row
        r = c.execute("select * from lr where lr_no=?", (key,)).fetchone()
        return dict(r) if r else None

def _row_put(key, row):
    sb = _sb(); key = str(key)
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        _chk(requests.post(_row_url(sb), headers=h, params={"on_conflict": "lr_no"}, json={"lr_no": key, "data": row["data"], "updated": row["updated"]}, timeout=20))
        return
    with db() as c:
        if key.startswith("__"):
            c.execute("insert or replace into settings(k, v) values(?,?)", (key, row["data"]))
        else:
            ks = list(row)
            c.execute(f"insert or replace into lr({','.join(ks)}) values({','.join('?' * len(ks))})", [row[k] for k in ks])

def _row_del(key):
    sb = _sb(); key = str(key)
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "return=representation"
        r = requests.delete(_row_url(sb), headers=h, params={"lr_no": "eq." + key}, timeout=20)
        _chk(r)
        if not r.json():
            raise RuntimeError("Supabase ne entry nahi hatayi")
        return
    with db() as c:
        c.execute("delete from settings where k=?" if key.startswith("__") else "delete from lr where lr_no=?", (key,))

def _row_edit(ops, key, fn):
    """Line ka data badlo; purani line 'Wapas laayein' ke liye yaad rakho."""
    r = _row_get(key)
    if not r or not r.get("data"):
        raise RuntimeError(f"{key} nahi mila")
    ops.append((key, r)); d = json.loads(r["data"]); fn(d)
    n = dict(r, data=json.dumps(d, ensure_ascii=False))
    if not str(key).startswith("__"):
        n["updated"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if _sb() else dt.datetime.now().isoformat(timespec="seconds")
    _row_put(key, n)

def _row_drop(ops, key):
    r = _row_get(key)
    if not r:
        raise RuntimeError("ye entry ab list mein nahi hai")
    ops.append((key, r)); _row_del(key)

def _undo_ops(ops):
    for o in reversed(ops):
        if callable(o):
            o()
        else:
            _row_put(*o)

def _fresh():
    """Delete / wapas ke baad har list taaza ho."""
    st.cache_data.clear()
    pass

def _all_lr():
    return lr_all(True)

def _bill_auto(ds):
    """Bill ke wo khaane jo LR se apne aap bharte hain."""
    if not ds:
        return {}
    a, z = bill_period([x["date"] for x in ds])
    return {"per_from": str(a), "per_to": str(z)}

def _bill_unlink(inv, lrs, ops):
    pass

def _bill_del(rows, main, ops):
    """Bill hatao. LR rehte hain."""
    n = _norm_no(main["lr_no"]); inv = str((main.get("bill") or {}).get("inv_no", ""))
    for x in rows:
        if _norm_no((x.get("billed_in") or {}).get("lr")) == n:
            _row_edit(ops, x["lr_no"], lambda d: d.pop("billed_in", None))
    _row_edit(ops, main["lr_no"], lambda d: d.pop("bill", None))
    _bill_unlink(inv, [], ops)
    return inv

def _trim(x):
    return f"{x:.2f}".rstrip("0").rstrip(".") if x else ""

def _bill_drop(rows, main, n, ops):
    """Kai LR wale bill se ek LR nikaalo; bill baaki LR ka bana rehta hai. Bill hi hat gaya to uska number lautata hai."""
    b = json.loads(json.dumps(main["bill"])); by = {_norm_no(x["lr_no"]): x for x in rows}; m = _norm_no(main["lr_no"])
    own = "rows" if b.get("rows") else "lines"
    ls = b["rows"] if own == "rows" else bill_lines(main, b)
    keep = [x for x in ls if _norm_no(x.get("lr_no")) != n]
    left = [by[k] for k in dict.fromkeys(_norm_no(x.get("lr_no")) for x in keep) if k in by and (k == m or not by[k].get("bill"))]
    if not keep or not left:
        return _bill_del(rows, main, ops)
    head = main if m != n else left[0]
    if own == "rows":
        b["rows"] = keep
    else:
        was = _bill_auto([by[_norm_no(x.get("lr_no"))] for x in ls if _norm_no(x.get("lr_no")) in by]); now = _bill_auto(left)
        for k, v in now.items():      # haath se badla hua mat chhedo
            if k in b and str(b.get(k) or "").strip().upper() == str(was.get(k) or "").strip().upper():
                b[k] = v
        b["lines"] = keep; b["lrs"] = [str(x.get("lr_no")) for x in keep]
        for k in ("rate", "runit", "descr", "hamali", "extra", "fr", "oth", "pickup"):
            if k in b:
                b[k] = keep[0].get(k, "")
        if "qty" in b:
            b["qty"] = keep[0].get("qty", "") if len(keep) == 1 else qty_total(keep)
        b["amount"] = _trim(round(sum(num(x.get("amount")) + sum(num(x.get(k)) for k in ("pickup",)) for x in keep), 2))
    h = _norm_no(head["lr_no"])
    for x in [main] if h == m else left if own == "lines" else [head]:
        def fn(d, me=_norm_no(x["lr_no"]) == h):
            if me:
                d["bill"] = b; d.pop("billed_in", None)
            else:
                d.pop("bill", None); d["billed_in"] = {"inv_no": b.get("inv_no", ""), "lr": head["lr_no"]}
        _row_edit(ops, x["lr_no"], fn)
    return ""

def _lr_unlink(n, ops):
    """LR se judi payment / kharcha / challan ka link hatao. Paisa hisab mein rehta hai."""
    return ""

def _bill_of(rows, n):
    """LR n jis bill mein hai, us bill wali LR (ya None)."""
    d = next((x for x in rows if _norm_no(x["lr_no"]) == n), None) or {}
    if (d.get("bill") or {}).get("inv_no"):
        return d
    k = _norm_no((d.get("billed_in") or {}).get("lr"))
    return next((x for x in rows if x.get("bill") and ((k and _norm_no(x["lr_no"]) == k) or
                 any(_norm_no(y.get("lr_no")) == n for y in x["bill"].get("rows") or [] if isinstance(y, dict)))), None)

def _lr_del(no, ops):
    """Ek LR hatao; bill mein ho to bill se bhi nikal jaata hai (akela LR ho to bill bhi)."""
    n = _norm_no(no); d = next((x for x in lr_all() if _norm_no(x["lr_no"]) == n), None)
    if not d:
        raise RuntimeError("ye LR ab list mein nahi hai")
    rows = _all_lr(); more = ""
    me = _row_get(d["lr_no"])
    if not me:
        raise RuntimeError("ye LR ab list mein nahi hai")
    ops.append((d["lr_no"], me))
    main = _bill_of(rows, n)
    if main:
        inv = str(main["bill"].get("inv_no", ""))
        more = f" Uska Bill {inv} bhi delete ho gaya." if _bill_drop(rows, main, n, ops) else f" Bill {inv} ab baaki LR ka hai."
    more += _lr_unlink(n, ops) or ""
    _row_del(d["lr_no"])
    return more

def _party_del(k, ops):
    p = json.loads(kv_get(PARTY_KEY) or "{}")
    if k not in p:
        raise RuntimeError("ye party ab list mein nahi hai")
    rec = p.pop(k); kv_set(PARTY_KEY, json.dumps(p, ensure_ascii=False))
    def back():
        q = json.loads(kv_get(PARTY_KEY) or "{}"); q.setdefault(k, rec); kv_set(PARTY_KEY, json.dumps(q, ensure_ascii=False))
    ops.append(back)
    return f"Party {rec.get('name', k)} delete ho gayi."

def _reg_del(v, ops):
    idx, no = v; rows = json.loads(kv_get(REG_KEY) or "[]")
    if not (0 <= idx < len(rows) and _norm_no(rows[idx].get("lr_no")) == _norm_no(no)):
        idx = next((i for i, r in enumerate(rows) if _norm_no(r.get("lr_no")) == _norm_no(no)), -1)
    if idx < 0:
        raise RuntimeError("ye entry ab register mein nahi hai")
    rec = rows.pop(idx); reg_manual_save(rows); st.session_state["rg_edit"] = None
    def back():
        rs = json.loads(kv_get(REG_KEY) or "[]"); rs.insert(min(idx, len(rs)), rec); reg_manual_save(rs)
    ops.append(back)
    return f"LR {rec.get('lr_no')} register se delete ho gayi."

def _undo_cb():
    ss = st.session_state; u = ss.pop("undo", None)
    if not u:
        return
    try:
        if u["lr"] and _row_get(u["lr"]):
            raise RuntimeError(f"LR {u['lr']} number se nayi LR ban chuki hai")
        _undo_ops(u["ops"]); ss["delmsg"] = ("success", "Wapas aa gaya.")
    except Exception as e:
        ss["undo"] = u; ss["delmsg"] = ("error", f"Wapas nahi aaya: {e}.")
    _fresh(); ss["_tbl_gen"] = ss.get("_tbl_gen", 0) + 1

def _delete_cb(kind, no):
    ss = st.session_state; ops = []; lr = ""
    try:
        if not _can_del():
            raise PermissionError("delete sirf Super Admin kar sakta hai")
        if kind == "bill":
            rows = _all_lr(); main = next((x for x in lr_all(True) if _norm_no(x["lr_no"]) == _norm_no(no) and x.get("bill")), None)
            if not main:
                raise RuntimeError("ye bill ab list mein nahi hai")
            msg = f"Bill {_bill_del(rows, main, ops)} delete ho gaya. Uske LR saved hain."
        elif kind == "party":
            msg = _party_del(no, ops)
            if ss.get("pt_pick") == no:
                ss["pt_pick"] = "__new__"; _pt_load_cb()
        elif kind == "reg":
            msg = _reg_del(no, ops)
        else:
            lr = str(no); msg = f"LR {no} delete ho gaya." + _lr_del(no, ops)
            if _norm_no(ss.get("edit_lr")) == _norm_no(no):
                reset_form()          # form mein khula tha - galti se dobara save na ho
    except Exception as e:
        try:   # beech mein ruka to jo badla tha use wapas karo
            _undo_ops(ops)
        except Exception:
            pass
        _fresh(); ss["delmsg"] = ("error", f"Delete nahi hua: {e}."); return
    _fresh()
    ss["undo"] = {"ops": ops, "msg": msg, "page": ss.get("page"), "lr": lr}
    ss["bill_lr"] = ss["b_for"] = None
    for k in ("b_pick", "lr_pick", "sb_pick", "b_open_no"):
        ss.pop(k, None)
    ss["lr_jump"] = ss["sb_jump"] = ""
    ss["_tbl_gen"] = ss.get("_tbl_gen", 0) + 1   # list ka purana selection hatao

def _del_msg():
    ss = st.session_state
    if "delmsg" in ss:
        k_, t_ = ss.pop("delmsg"); getattr(st, k_)(t_)
    u = ss.get("undo")
    if u and u["page"] != ss.get("page"):
        ss.pop("undo"); u = None
    if u:
        c1, c2 = st.columns([3, 1])
        c1.success("🗑️ " + u["msg"]); c2.button("↩️ Wapas laayein", key="undo_btn", on_click=_undo_cb, **_FULL)

def delete_ui(kind, no, label, note="", k=""):
    """Ek click = turant delete."""
    if _can_del():
        st.button(f"🗑️ {label} Delete karein", key=f"del_{kind}_{no}{k}", help=note or None, on_click=_delete_cb, args=(kind, no), **_FULL)

def _tbl_sig(df):
    """List badalte hi purana click hat jaaye - warna wahi line number doosri entry par lag jaata."""
    return f"{hashlib.md5(df.to_csv(index=False).encode('utf-8')).hexdigest()[:12]}_{st.session_state.get('_tbl_gen', 0)}"

def _click_wins(sel, jump, last):
    """List mein nayi line par click hua to upar likha purana number hata do."""
    ss = st.session_state
    if sel and sel != ss.get(last):
        ss[jump] = ""
    ss[last] = list(sel or [])

def _row_cb(ck, acts, which):
    c = st.session_state.get(ck)
    x = acts[c["row"]].get(which) if c and c["row"] < len(acts) else None
    if x and which == "d":
        _delete_cb(*x)
    elif x:
        x[0](*x[1])

def act_cols(df, acts, key):
    """Har line ke aakhir mein Edit aur Delete button. acts[i] = {"e": (function, args), "d": (kind, no)}, na ho to None."""
    sig = f"{key}_{_tbl_sig(df)}"
    if not HAS_BTN:
        return df, {}, sig
    df = df.copy(); cc = {}
    for w, h, lab in (("e", "Edit", "✏️ Edit"), ("d", "Delete", "🗑️ Delete")):
        if w == "d" and not _can_del() or not any(x and x.get(w) for x in acts):
            continue
        df[h] = [lab if x and x.get(w) else None for x in acts]
        cc[h] = st.column_config.ButtonColumn(h, width=92, type="secondary", key=f"{w}_{sig}", on_click=_row_cb, args=(f"{w}_{sig}", [x or {} for x in acts], w))
    return df, cc, sig

def pick_table(df, acts, key):
    acts = list(acts); d, cc, sig = act_cols(df, acts, key)
    if HAS_BTN:
        st.dataframe(d, hide_index=True, column_config=cc, key=sig, **_FULL)
        return
    try:      # purana Streamlit: chuni hui line ke button neeche
        ev = st.dataframe(d, hide_index=True, on_select="rerun", selection_mode="single-row", key=sig, **_FULL)
        s = list(ev.selection.rows) if ev is not None else []
    except TypeError:
        st.dataframe(d, hide_index=True, **_FULL); s = []
    x = acts[s[0]] if s and s[0] < len(acts) else None
    if x:
        c1, c2 = st.columns(2)
        if x.get("e"):
            c1.button("✏️ Edit", key="re_" + key, on_click=x["e"][0], args=x["e"][1], **_FULL)
        if x.get("d") and _can_del():
            c2.button("🗑️ Delete", key="rd_" + key, on_click=_delete_cb, args=x["d"], **_FULL)

def sel_table(df, acts, key):
    """Edit / Delete wali list jisme line par click karke bhi chun sakte hain. Chuni hui rows lautata hai."""
    st.caption(CLICK)
    try:
        d, cc, sig = act_cols(df, list(acts), key)
        ev = st.dataframe(d, hide_index=True, on_select="rerun", selection_mode="single-row", key=sig, column_config=cc, **_FULL)
        return list(ev.selection.rows) if ev is not None else []
    except TypeError:   # bahut purana Streamlit
        st.dataframe(df, hide_index=True, **_FULL)
        return []

def A_lr(r):
    return {"e": (edit_lr_cb, (r,)), "d": ("lr", str(r["lr_no"]))} if r else None

def A_bill(r):
    return {"e": (open_bill_cb, (r["lr_no"],)), "d": ("bill", str(r["lr_no"]))}

def _pt_edit_cb(k):
    ss = st.session_state; ss["pt_pick"] = k; _pt_load_cb()
    ss["delmsg"] = ("info", f"✏️ {ss.get('pt_name') or 'Party'}: neeche form mein khul gayi hai. Badalkar Save karein.")

def A_party(k):
    return {"e": (_pt_edit_cb, (k,)), "d": ("party", k)}

def _reg_edit_cb(r):
    ss = st.session_state; ss["rg_edit"] = r["idx"]
    try:
        ss["rg_date"] = dt.date.fromisoformat(r["date"])
    except ValueError:
        pass
    for k, f in (("rg_lr", "lr_no"), ("rg_cnor", "consignor"), ("rg_cnee", "consignee"), ("rg_frm", "frm"), ("rg_place_to", "to"), ("rg_truck", "truck")):
        ss[k] = str(r.get(f, "") or "")
    ss["delmsg"] = ("info", f"✏️ LR {r.get('lr_no')}: form mein khul gayi hai. Badalkar 'Badlav save karein' dabayein.")

def _reg_put(rows, new):
    """Edit chal raha ho to wahi entry badlo, warna nayi jodo."""
    ed = st.session_state.get("rg_edit")
    if ed is not None and 0 <= ed < len(rows):
        rows[ed] = {**rows[ed], **{k: v for k, v in new.items() if k not in ("branch", "br")}}
    else:
        rows.append(new)

def A_regs(rows):
    by = {_norm_no(x["lr_no"]): x for x in lr_all()}
    return [{"e": (_reg_edit_cb, (dict(r),)), "d": ("reg", (r["idx"], str(r["lr_no"])))} if r.get("src") == "Form" else A_lr(by.get(_norm_no(r["lr_no"]))) for r in rows]

# ===================== REPORTS: PDF + EXCEL =====================
# Har report wahi data dikhati hai jo software mein pehle se hai. table = {"title", "heads": [(naam, chaudai, kism)], "rows", "total"}
# kism: t = likha hua, d = date, c = beech mein, n = ginti, r = rakam. total = True ho to n / r ka jod neeche.
_XL = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

def _rk_txt(v, k):
    if v is None or v == "":
        return ""
    if isinstance(v, dt.date):
        return v.strftime("%d-%m-%Y")
    if k == "r" and isinstance(v, (int, float)):
        return inr(v)
    if k == "n" and isinstance(v, (int, float)):
        return f"{v:,.3f}".rstrip("0").rstrip(".") if v % 1 else f"{int(v)}"
    return re.sub(r"\s*\n\s*", ", ", str(v)).replace("→", "-").replace("₹", "Rs ").replace("–", "-").replace("\u200b", "").strip()

def _rk_total(t):
    out = []
    for i, (_h, _w, k) in enumerate(t["heads"]):
        vs = [r[i] for r in t["rows"] if isinstance(r[i], (int, float))]
        out.append(round(sum(vs), 2) if k in "nr" and vs and _h not in t.get("nosum", ()) else "")
    if out and out[0] == "":
        out[0] = "TOTAL"
    return out

def _rk_head():
    g = lambda k: str(cfg(k) or "").strip()
    return g("COMPANY_NAME"), re.sub(r"\s*\n\s*", ", ", g("COMPANY_ADDRESS")), " | ".join(x for x in (f"GSTIN: {g('GSTIN')}" if g("GSTIN") else "", f"Mob: {g('MOBILES')}" if g("MOBILES") else "") if x)

def _rk_uni(items):
    """Hindi / Gujarati likhawat: har alag shabd-samuh ek chhote page par, font ek hi baar. items = [(html, chaudai, unchai)]"""
    try:
        import pymupdf as mu
    except ImportError:
        import fitz as mu
    buf = io.BytesIO(); wr = mu.DocumentWriter(buf)
    for h, w, ht in items:
        rc = mu.Rect(0, 0, w, ht + 2); dev = wr.begin_page(rc); t = mu.Story(h, user_css="body{margin:0;padding:0}", em=8); t.place(mu.Rect(0, 2, w, ht + 2)); t.draw(dev); wr.end_page()
    wr.close(); d = mu.open("pdf", buf.getvalue())
    return mu, d

@st.cache_data(ttl=900, max_entries=30, show_spinner=False)
def _rk_pdf(head, title, sub, tables, metrics):
    from html import escape
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas
    wide = max(sum(h[1] for h in t["heads"]) for t in tables) > 560
    W, H = (842, 595) if wide else (595, 842)
    M, SZ, LH = 24, 7.8, 10.2
    buf = io.BytesIO(); C = canvas.Canvas(buf, pagesize=(W, H)); C.setTitle(title); S_ = {"y": 0.0, "n": 0}; late, wm, lm = [], {}, {}
    DARK, SOFT, ZEB, LINE = (.17, .24, .36), (.88, .91, .95), (.97, .975, .985), (.72, .75, .8)
    def lat(s):
        if s not in lm:
            lm[s] = all(ord(ch) < 256 for ch in s)
        return lm[s]
    def tw(s, sz, b):
        k = (s, sz, b)
        if k not in wm:
            wm[k] = stringWidth(s, "Helvetica-Bold" if b else "Helvetica", sz) if lat(s) else len(s) * sz * .56
        return wm[k]
    def wrap(s, w, sz, b):
        if not s or tw(s, sz, b) <= w:
            return [s]
        out, cur = [], ""
        for word in s.split(" "):
            if tw((cur + " " + word).strip(), sz, b) <= w:
                cur = (cur + " " + word).strip(); continue
            if cur:
                out.append(cur)
            while tw(word, sz, b) > w and len(word) > 1:      # lamba shabd tod do
                k = len(word) - 1
                while k > 1 and tw(word[:k], sz, b) > w:
                    k -= 1
                out.append(word[:k]); word = word[k:]
            cur = word
        return out + ([cur] if cur else [])
    def put(x, y, w, lines, sz, b=False, al="l", col=(0, 0, 0)):
        """y = pehli line ka upar"""
        if all(map(lat, lines)):
            C.setFillColorRGB(*col); C.setFont("Helvetica-Bold" if b else "Helvetica", sz)
            for i, s in enumerate(lines):
                k = tw(s, sz, b); C.drawString(x if al == "l" else x + (w - k) / 2 if al == "c" else x + w - k, H - (y + sz + i * sz * 1.3), s)
        else:
            late.append((S_["n"] - 1, x, y - 1, (f'<p style="margin:0;font-family:sans-serif;font-size:{sz}px;line-height:1.15;{"font-weight:bold;" if b else ""}text-align:{dict(l="left", c="center", r="right")[al]};color:rgb({",".join(str(int(v * 255)) for v in col)})">{escape(" ".join(lines))}</p>', round(w, 1), round(len(lines) * sz * 1.35 + 6, 1))))
    def box(x, y, w, h, fill=None, line=LINE):
        C.setStrokeColorRGB(*line); C.setLineWidth(.5)
        if fill:
            C.setFillColorRGB(*fill)
        C.rect(x, H - y - h, w, h, stroke=1, fill=1 if fill else 0)
    def close():
        if S_["n"]:
            put(M, H - 20, W - 2 * M, [f"Page {S_['n']}"], 7, al="r", col=(.4, .4, .4)); put(M, H - 20, W - 2 * M, [title], 7, col=(.4, .4, .4)); C.showPage()
    def page():
        close(); S_["n"] += 1; S_["y"] = 22
    page()
    put(M, S_["y"], W - 2 * M, [head[0].upper()], 17, True, "c", DARK); S_["y"] += 24
    for s in head[1:]:
        if s:
            ls = wrap(s, W - 2 * M, 8, False); put(M, S_["y"], W - 2 * M, ls, 8, al="c"); S_["y"] += 11 * len(ls)
    S_["y"] += 5; box(M, S_["y"], W - 2 * M, 21, DARK, DARK)
    put(M + 7, S_["y"] + 4, (W - 2 * M) * .6, [title.upper()], 11, True, col=(1, 1, 1)); put(M + (W - 2 * M) * .5, S_["y"] + 5, (W - 2 * M) * .5 - 7, wrap(sub, (W - 2 * M) * .5 - 7, 9, True)[:1], 9, True, "r", (1, 1, 1)); S_["y"] += 27
    if metrics:
        w = (W - 2 * M) / len(metrics)
        for i, (a, v) in enumerate(metrics):
            box(M + i * w, S_["y"], w, 31, SOFT); put(M + i * w, S_["y"] + 4, w, [str(a)], 7.5, al="c"); put(M + i * w, S_["y"] + 14, w, [v if isinstance(v, str) else "Rs " + inr(v)], 11, True, "c", (.72, .1, .1) if not isinstance(v, str) and v < 0 else (0, 0, 0))
        S_["y"] += 38
    for t in tables:
        hs = t["heads"]; k = (W - 2 * M) / sum(h[1] for h in hs); ws = [h[1] * k for h in hs]; sz = SZ if k >= .8 else max(5.8, SZ * k / .8); lh = sz * 1.31      # bahut column = chhote akshar
        need = [tw("00-00-0000", sz, False) + 6.5 if h[2] == "d" else 0 for h in hs]; short = sum(max(0, n - w) for n, w in zip(need, ws)); free = sum(w for n, w, h in zip(need, ws, hs) if h[2] == "t") or 1      # date ek hi line mein
        ws = [max(n, w) if n else w - short * w / free if h[2] == "t" else w for n, w, h in zip(need, ws, hs)]; al = [dict(r="r", n="r", d="c", c="c").get(h[2], "l") for h in hs]
        def header():
            ls = [wrap(h[0], w - 5, sz, True) for h, w in zip(hs, ws)]; hh = max(map(len, ls)) * lh + 6; x = M
            for l_, w in zip(ls, ws):
                box(x, S_["y"], w, hh, DARK); put(x + 2.5, S_["y"] + 2.5, w - 5, l_, sz, True, "c", (1, 1, 1)); x += w
            S_["y"] += hh
        if S_["y"] > H - 95:
            page()
        if t.get("title"):
            put(M, S_["y"], W - 2 * M, [t["title"]], 10, True, col=DARK); S_["y"] += 16
        header()
        body = [(r, False) for r in t["rows"]] + ([(_rk_total(t), True)] if t.get("total") and t["rows"] else [])
        if not t["rows"]:
            put(M, S_["y"] + 5, W - 2 * M, ["Is samay mein koi entry nahi."], 8.5); S_["y"] += 20
        for n, (r, tot) in enumerate(body):
            ls = [wrap(_rk_txt(v, h[2]), w - 5, sz, tot) for v, h, w in zip(r, hs, ws)]; hh = max(max(map(len, ls)), 1) * lh + 4.5
            if S_["y"] + hh > H - 30:
                page(); header()
            x = M
            for i, (l_, w) in enumerate(zip(ls, ws)):
                box(x, S_["y"], w, hh, SOFT if tot else ZEB if n % 2 else None)
                put(x + 2.5, S_["y"] + 1.5, w - 5, l_, sz, tot, al[i], (.72, .1, .1) if hs[i][2] == "r" and isinstance(r[i], (int, float)) and r[i] < 0 else (0, 0, 0)); x += w
            S_["y"] += hh
        S_["y"] += 13
    close(); C.save()
    if not late:
        return buf.getvalue()
    uq = list(dict.fromkeys(x[3] for x in late)); mu, src = _rk_uni(uq); ix = {u: i for i, u in enumerate(uq)}; doc = mu.open("pdf", buf.getvalue())
    for pn, x, y, it in late:
        if ix[it] < src.page_count:
            doc[pn].show_pdf_page(mu.Rect(x, y, x + it[1], y + it[2] + 2), src, ix[it])
    try:
        doc.subset_fonts()
    except Exception:
        pass
    return doc.tobytes(garbage=3, deflate=True)

@st.cache_data(ttl=900, max_entries=30, show_spinner=False)
def _rk_xlsx(head, title, sub, tables, metrics):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter as GL
    s_ = Side(style="thin", color="B5BBC6"); bx = Border(left=s_, right=s_, top=s_, bottom=s_); F = lambda **k: Font(name="Arial", **k)
    wb = Workbook(); wb.remove(wb.active); used = set()
    def text(c, v):
        c.value = v
        if isinstance(v, str):
            c.data_type = "s"      # naam formula na ban jaaye
    for t in tables:
        nm = re.sub(r"[\[\]:*?/\\']", " ", t.get("sheet") or t.get("title") or title)[:28].strip() or "Report"; b, i = nm, 2
        while nm.lower() in used:
            nm = f"{b[:25]} {i}"; i += 1
        used.add(nm.lower()); ws = wb.create_sheet(nm); hs = t["heads"]; nc = max(len(hs), 2)
        top = [(head[0].upper(), 15, True), (head[1], 9, False), (head[2], 9, False), (f"{title.upper()}   ({sub})" if sub else title.upper(), 11.5, True)] + ([(t["title"], 10.5, True)] if t.get("title") and t["title"].upper() != title.upper() else [])
        for r, (v, sz, bold) in enumerate(top, 1):
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=nc); c = ws.cell(r, 1); text(c, v); c.font = F(size=sz, bold=bold); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.row_dimensions[r].height = 24 if r == 1 else 17
        r0 = len(top) + 1
        for i, (h, w, _k) in enumerate(hs, 1):
            c = ws.cell(r0, i); text(c, h); c.font = F(size=10, bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="2B3D5C"); c.border = bx; c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.column_dimensions[GL(i)].width = max(9, w / 5.2)
        ws.row_dimensions[r0].height = 30
        n = r0
        for row in t["rows"]:
            n += 1
            for i, v in enumerate(row, 1):
                k = hs[i - 1][2]; c = ws.cell(n, i); text(c, None if v == "" else v); c.border = bx; c.font = F(size=10)
                c.alignment = Alignment(vertical="center", wrap_text=k == "t", horizontal="center" if k in "cd" else "right" if k in "nr" else None)
                c.number_format = {"r": "#,##0.00", "n": "#,##0.###", "d": "dd-mm-yyyy"}.get(k, "@")
                if k == "n" and isinstance(v, (int, float)) and not v % 1:
                    c.number_format = "#,##0"
        if t.get("total") and t["rows"]:
            for i, v in enumerate(_rk_total(t), 1):
                c = ws.cell(n + 1, i); c.border = bx; c.font = F(size=10, bold=True); c.fill = PatternFill("solid", fgColor="E1E7F0")
                if isinstance(v, (int, float)):
                    c.value = f"=SUM({GL(i)}{r0 + 1}:{GL(i)}{n})"; c.number_format = "#,##0.00" if hs[i - 1][2] == "r" else "#,##0.###" if v % 1 else "#,##0"
                elif v:
                    text(c, v)
        ws.freeze_panes = f"A{r0 + 1}"; ws.page_setup.paperSize = 9; ws.page_setup.orientation = "landscape" if len(hs) > 7 else "portrait"
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0; ws.sheet_properties.pageSetUpPr.fitToPage = True; ws.print_title_rows = f"{r0}:{r0}"
        if t["rows"]:
            ws.auto_filter.ref = f"A{r0}:{GL(len(hs))}{n}"
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()

def rk_buttons(title, sub, tables, metrics=(), key="rk", xl=True):
    """PDF + Excel download button."""
    fn = re.sub(r"[\s\\/:*?\"<>|&%#.,()=]+", "_", f"{title}_{sub}").strip("_")[:90]; cs = st.columns(2) if xl else [st]
    a = (_rk_head(), title, sub, tables, tuple(metrics))
    try:
        cs[0].download_button("📄 PDF download karein", _rk_pdf(*a), file_name=fn + ".pdf", mime="application/pdf", type="primary", key=key + "_pdf", **_FULL)
    except Exception as e:
        cs[0].error(f"PDF nahi bani: {e}")
    if xl:
        cs[1].download_button("📥 Excel download karein", _rk_xlsx(*a), file_name=fn + ".xlsx", mime=_XL, key=key + "_xl", **_FULL)

def rk_show(title, sub, tables, metrics=(), key="rk"):
    """Report screen par + PDF / Excel button."""
    if metrics:
        for c, (n, v) in zip(st.columns(len(metrics)), metrics):
            c.metric(n, v if isinstance(v, str) else f"₹ {inr(v)}")
    rk_buttons(title, sub, tables, metrics, key)
    for i, t in enumerate(tables):
        if t.get("title"):
            st.markdown(f"**{t['title']}**")
        if not t["rows"]:
            st.info("Is samay mein koi entry nahi."); continue
        rows = t["rows"] + ([_rk_total(t)] if t.get("total") else [])
        st.dataframe(pd.DataFrame([[_rk_txt(v, h[2]) for v, h in zip(r, t["heads"])] for r in rows], columns=[h[0] for h in t["heads"]]), hide_index=True, key=f"{key}_{i}", **_FULL)

def rk_df_table(df, title="", total=True):
    """DataFrame se report table: number wale khaane = rakam."""
    hs = []
    for c in df.columns:
        num_ = pd.api.types.is_numeric_dtype(df[c]); ln = max([len(str(c))] + [min(len(_rk_txt(v, "r" if num_ else "t")), 34) for v in df[c]])
        hs.append((str(c), max(38, ln * 4.6), ("n" if pd.api.types.is_integer_dtype(df[c]) else "r") if num_ else "t"))
    return {"title": title, "nosum": ("Din",), "heads": hs, "rows": [[None if v is None or v != v else v.item() if hasattr(v, "item") else v for v in r] for r in df.itertuples(index=False)], "total": total and any(h[2] in "nr" for h in hs)}

def _rk_ft(r):
    return re.sub(r"[^a-z]", "", str(r.get("ftype") or "").lower())

def _rk_tot(r):
    if _rk_ft(r) == "foc":      # FOC = muft
        return 0.0
    return round(float(lr_totals(r)["gross"]), 2)

def _rk_got(r):
    """LR par mila paisa: advance; Paid LR = poora."""
    a = num(r.get("advance"))
    return max(a, _rk_tot(r)) if _rk_ft(r) in ("paid", "prepaid") else a

def _rk_goods(r):
    d = str(r.get("descr") or "").strip()
    return d or ", ".join(dict.fromkeys(str(i.get("descr") or "").strip() for i in r.get("items") or [] if str(i.get("descr") or "").strip()))

def _rk_pk(r):
    return sum(num(i.get("packages")) for i in r.get("items") or []) if r.get("items") else num(r.get("packages"))

def _rk_no(r):
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", str(r.get("lr_no") or ""))]

def _rk_period(key, first="Is mahina", every=False):
    """(kab se, kab tak) - na bane to None"""
    today = dt.date.today(); fy0 = today.year - (today.month < 4)
    o = ["Is mahina", "Mahina chunein", "Financial year", "Apni dates"] + (["Shuru se aaj tak"] if every else [])
    m = st.radio("Kis samay ki report?", o, index=o.index(first), horizontal=True, key=key + "m")
    if m == "Is mahina":
        return today.replace(day=1), today
    if m == "Mahina chunein":
        ms = [dt.date(today.year + (today.month - 1 - k) // 12, (today.month - 1 - k) % 12 + 1, 1) for k in range(36)]
        a = st.selectbox("Mahina", ms, format_func=lambda x: x.strftime("%B %Y"), key=key + "mm")
        return a, dt.date(a.year + a.month // 12, a.month % 12 + 1, 1) - dt.timedelta(days=1)
    if m == "Financial year":
        y = st.selectbox("Financial year", [fy0 - k for k in range(5)], format_func=lambda y: f"{y}-{str(y + 1)[2:]}", key=key + "fy")
        return dt.date(y, 4, 1), dt.date(y + 1, 3, 31)
    if m == "Apni dates":
        c1, c2 = st.columns(2)
        a = c1.date_input("Kab se", value=today.replace(day=1), format="DD-MM-YYYY", key=key + "a"); z = c2.date_input("Kab tak", value=today, format="DD-MM-YYYY", key=key + "z")
        if z < a:
            st.error("'Kab tak' ki date 'Kab se' ke baad honi chahiye."); return None
        return a, z
    return dt.date(2000, 1, 1), dt.date(2100, 1, 1)

def _rk_sub(p):
    return "Shuru se aaj tak" if p[0].year == 2000 else f"{p[0]:%d-%m-%Y} se {p[1]:%d-%m-%Y}"

def _rk_iso(x):
    try:
        return dt.date.fromisoformat(str(x)[:10])
    except ValueError:
        return None

# ---------- LR list ----------
def _rk_nb(t):
    """LR ka baaki = total - advance"""
    if not False:
        return t
    ix = [i for i, h in enumerate(t["heads"]) if h[0] != "Baaki Rs"]
    return {**t, "heads": [("LR par mila Rs" if h[0] == "Mila Rs" else h[0], *h[1:]) for h in t["heads"] if h[0] != "Baaki Rs"], "rows": [[r[i] for i in ix] for r in t["rows"]]}

def rk_lr_table(rows, title="LR list"):
    return _rk_nb({"title": title, "total": True, "heads": [("Date", 54, "d"), ("LR No", 48, "t"), ("Consignor", 116, "t"), ("Consignee", 118, "t"), ("From", 62, "t"), ("To", 62, "t"), ("Truck", 66, "t"), ("Maal", 84, "t"), ("Pkgs", 34, "n"), ("Weight", 46, "t"),
            ("Bhada type", 42, "c"), ("Total Rs", 62, "r"), ("Mila Rs", 58, "r"), ("Baaki Rs", 62, "r")],
            "rows": [[_lr_date(r) or "", str(r["lr_no"]), r.get("consignor", ""), r.get("consignee", ""), r.get("frm", ""), r.get("to", ""), str(r.get("truck") or "").upper(), _rk_goods(r), _rk_pk(r), wtxt(r), str(r.get("ftype") or ""),
                      _rk_tot(r), _rk_got(r), round(_rk_tot(r) - _rk_got(r), 2)] for r in sorted(rows, key=lambda r: (_lr_date(r) or dt.date.max, _rk_no(r)))]})

def rk_lr_day(rows):
    by, bm = {}, {}
    for r in rows:
        d = _lr_date(r)
        if d:
            for g, k in ((by, d), (bm, d.replace(day=1))):
                x = g.setdefault(k, [0, 0.0, 0.0]); x[0] += 1; x[1] += _rk_tot(r); x[2] += _rk_got(r)
    H = lambda n, k: [(n, 90, k), ("LR", 50, "n"), ("Total Rs", 100, "r"), ("Mila Rs", 100, "r"), ("Baaki Rs", 100, "r")]
    f = lambda v: [v[0], round(v[1], 2), round(v[2], 2), round(v[1] - v[2], 2)]
    return [_rk_nb(t) for t in [{"title": "Month-wise", "total": True, "heads": H("Mahina", "t"), "rows": [[k.strftime("%B %Y")] + f(v) for k, v in sorted(bm.items())]},
            {"title": "Day-wise", "total": True, "heads": H("Date", "d"), "rows": [[k] + f(v) for k, v in sorted(by.items())]}]]

def rk_lr_pdf(rows, a, z, key="rklr"):
    """Purani LR report ke saath PDF button."""
    rk_buttons("LR Report", _rk_sub((a, z)), rk_lr_day(rows) + [rk_lr_table(rows)], (), key, xl=False)

def rk_reg_pdf(rows, period, key="rkreg"):
    rk_buttons("LR Register", period, [{"title": "", "heads": [("SN", 26, "n"), ("Date", 54, "d"), ("LR No", 56, "t"), ("Consignor", 150, "t"), ("Consignee", 150, "t"), ("From", 76, "t"), ("To", 76, "t"), ("Truck No", 74, "t")],
                "rows": [[i + 1, _rk_iso(r.get("date")) or str(r.get("date") or ""), str(r.get("lr_no", "")), r.get("consignor", ""), r.get("consignee", ""), r.get("frm", ""), r.get("to", ""), str(r.get("truck") or "").upper()] for i, r in enumerate(rows)]}], (), key, xl=False)

# ---------- Invoice report ----------
def _rk_calc(b):
    """(rakam GST ke bina, GST, GST kaun bharega, bill total)"""
    t = tax_calc(b); m = tax_mode(b.get("tax")); return round(t["taxable"], 2), round(t["tax"], 2), "" if m == "NONE" else f"RCM {t['rcm']}%" if m.startswith("RCM") else f"{t['rate']}%", round(t["grand"], 2)

def _rk_blrs(r, b):
    return [str(x) for x in (b.get("lrs") or [y.get("lr_no") for y in b.get("rows") or b.get("lines") or [] if isinstance(y, dict)]) if str(x or "").strip()] or [str(r["lr_no"])]

def rk_invoice():
    st.subheader("🧾 Invoice Report")
    p = _rk_period("rki_")
    if not p:
        return
    rows = [(r, r["bill"], _rk_iso(r["bill"].get("inv_date")) or _lr_date(r)) for r in lr_all(True) if (r.get("bill") or {}).get("inv_no")]
    rows = sorted([x for x in rows if x[2] and p[0] <= x[2] <= p[1]], key=lambda x: (x[2], _rk_no({"lr_no": x[1]["inv_no"]})))
    ps = {}
    for _r, b, _d in rows:
        ps.setdefault(_pkey(b.get("buyer")), str(b.get("buyer") or "").strip())
    who = st.selectbox("Party", [""] + sorted(ps, key=lambda k: ps[k].lower()), key="rki_p", format_func=lambda k: ps.get(k, "Sabhi party"))
    if who:
        rows = [x for x in rows if _pkey(x[1].get("buyer")) == who]
    T, by, bm = [], {}, {}
    for r, b, d in rows:
        amt, gst, how, tot = _rk_calc(b); T.append([str(b["inv_no"]), d, str(b.get("buyer") or ""), str(b.get("buyer_gstin") or ""), ", ".join(_rk_blrs(r, b)), amt, gst, how, tot])
        for g, k in ((by, _pkey(b.get("buyer"))), (bm, d.replace(day=1))):
            x = g.setdefault(k, [0, 0.0, 0.0, 0.0]); x[0] += 1; x[1] += amt; x[2] += gst; x[3] += tot
    f = lambda v: [v[0]] + [round(y, 2) for y in v[1:]]
    H = [("Bill", 45, "n"), ("Rakam Rs", 90, "r"), ("GST Rs", 80, "r"), ("Bill Total Rs", 95, "r")]
    ts = [{"title": "Invoice list", "total": True, "heads": [("Invoice No", 66, "t"), ("Date", 54, "d"), ("Party (Bill to)", 150, "t"), ("GSTIN", 92, "t"), ("LR No", 96, "t"), ("Rakam Rs", 74, "r"), ("GST Rs", 62, "r"), ("GST", 58, "c"), ("Bill Total Rs", 78, "r")], "rows": T},
          {"title": "Party-wise", "total": True, "heads": [("Party", 220, "t")] + H, "rows": [[ps[k]] + f(v) for k, v in sorted(by.items(), key=lambda x: -x[1][3])]},
          {"title": "Month-wise", "total": True, "heads": [("Mahina", 220, "t")] + H, "rows": [[k.strftime("%B %Y")] + f(v) for k, v in sorted(bm.items())]}]
    rk_show("Invoice Report" + (f" - {ps[who]}" if who else ""), _rk_sub(p), ts if T else ts[:1], (("Kul bill", str(len(T))), ("Rakam (bina GST)", round(sum(x[5] for x in T), 2)), ("GST", round(sum(x[6] for x in T), 2)), ("Bill Total", round(sum(x[8] for x in T), 2))), "rki")
    if any(str(x[7]).startswith("RCM") for x in T):
        st.caption("RCM wala GST party khud bharti hai, isliye wo Bill Total mein nahi juda.")

# ---------- Consignor / Consignee ledger aur party-wise baaki ----------
def _rk_payer(r):
    return str(r.get("consignee" if _rk_ft(r) == "topay" else "consignor") or r.get("consignor") or r.get("consignee") or "").strip()

def _rk_book():
    """Har entry: party, date, LR/Bill, vivran, rakam (Dr), mila (Cr). Bill bana ho to bill wali party aur bill ki rakam, warna To Pay = consignee, baaki = consignor."""
    rows = lr_all(True); ent, billed = [], {}
    for r in rows:
        b = r.get("bill") or {}
        if not b.get("inv_no"):
            continue
        amt, _g, _h, tot = _rk_calc(b); ls = [x for x in b.get("lines") or b.get("rows") or [] if isinstance(x, dict)]
        w = {_norm_no(x.get("lr_no")): num(x.get("amount")) + num(x.get("pickup")) for x in ls}; nos = _rk_blrs(r, b)
        for n in nos:
            k = _norm_no(n); billed[k] = {"party": str(b.get("buyer") or "").strip(), "inv": str(b["inv_no"]), "amt": round(tot * w[k] / sum(w.values()), 2) if sum(w.values()) and k in w else round(tot / len(nos), 2)}
        ent.append({"party": str(b.get("buyer") or "").strip(), "date": _rk_iso(b.get("inv_date")) or _lr_date(r) or dt.date.today(), "o": 0, "no": f"Bill {b['inv_no']}", "txt": "LR " + ", ".join(nos), "dr": tot, "cr": 0.0})
        if num(b.get("amt_recd")):
            ent.append({"party": str(b.get("buyer") or "").strip(), "date": _rk_iso(b.get("inv_date")) or _lr_date(r) or dt.date.today(), "o": 2, "no": f"Bill {b['inv_no']}", "txt": "Bill par mila", "dr": 0.0, "cr": num(b["amt_recd"])})
    for r in rows:
        k = _norm_no(r["lr_no"]); b = billed.get(k); d = _lr_date(r) or dt.date.today(); due = b["amt"] if b else _rk_tot(r); who = b["party"] if b else _rk_payer(r)
        way = f"{r.get('frm', '')} - {r.get('to', '')}".strip(" -"); txt = " | ".join(x for x in (way, str(r.get("truck") or "").upper(), _rk_goods(r)) if x)
        if not b and due:
            ent.append({"party": who, "date": d, "o": 0, "no": f"LR {r['lr_no']}", "txt": txt, "dr": due, "cr": 0.0})
        got = max(num(r.get("advance")), due) if _rk_ft(r) in ("paid", "prepaid") else num(r.get("advance"))
        if got:
            ent.append({"party": who, "date": d, "o": 1, "no": f"LR {r['lr_no']}", "txt": "Bhada mila (Paid)" if _rk_ft(r) in ("paid", "prepaid") else "LR par advance mila", "dr": 0.0, "cr": got})
    return rows, ent, billed

def _rk_names(rows, role):
    out = {}
    for r in rows:
        for n in ([r.get("consignor")] if role != "Consignee" else []) + ([r.get("consignee")] if role != "Consignor" else []) + ([(r.get("bill") or {}).get("buyer")] if role == "Sabhi party" else []):
            if str(n or "").strip():
                out.setdefault(_pkey(n), str(n).strip())
    return out

def rk_ledger():
    st.subheader("📗 Consignor / Consignee Ledger")
    role = st.radio("Kiska ledger?", ["Consignor", "Consignee", "Sabhi party"], horizontal=True, key="rkl_r")
    rows, ent, billed = _rk_book(); names = _rk_names(rows, role)
    if not names:
        st.info("Abhi koi party kisi saved LR mein nahi hai."); return
    if st.session_state.get("rkl_p") not in names:
        st.session_state["rkl_p"] = None
    pk = st.selectbox("Party chunein", sorted(names, key=lambda k: names[k].lower()), index=None, key="rkl_p", format_func=lambda k: names.get(k, ""), placeholder="Naam type karke dhoondhein")
    p = _rk_period("rkl_", "Financial year", True)
    if not pk or not p:
        return
    mine = [e for e in ent if _pkey(e["party"]) == pk]
    if st.checkbox("Jin LR ka bhada doosri party degi wo bhi dikhayein (rakam nahi judegi)", value=True, key="rkl_e"):
        for r in rows:
            b = billed.get(_norm_no(r["lr_no"])); who = b["party"] if b else _rk_payer(r)
            if _pkey(who) != pk and pk in (_pkey(r.get("consignor")), _pkey(r.get("consignee"))):
                mine.append({"date": _lr_date(r) or dt.date.today(), "o": 0, "no": f"LR {r['lr_no']}", "txt": f"{r.get('frm', '')} - {r.get('to', '')} | Bhada {who} dega", "dr": 0.0, "cr": 0.0})
    mine.sort(key=lambda e: (e["date"], e["o"], e["no"]))
    op = bal = round(sum(e["dr"] - e["cr"] for e in mine if e["date"] < p[0]), 2); T = [["", "", "Opening balance", None, None, op]] if p[0].year > 2000 else []
    for e in mine:
        if p[0] <= e["date"] <= p[1]:
            bal = round(bal + e["dr"] - e["cr"], 2); T.append([e["date"], e["no"], e["txt"], e["dr"] or None, e["cr"] or None, bal])
    dr, cr = (round(sum(x[i] or 0 for x in T), 2) for i in (3, 4))
    rk_show(f"Ledger - {names[pk]}", _rk_sub(p), [{"title": "", "sheet": "Ledger", "total": True, "nosum": ("Baaki Rs",), "heads": [("Date", 54, "d"), ("LR / Bill", 74, "t"), ("Vivran", 210, "t"), ("Rakam Rs (Dr)", 74, "r"), ("Mila Rs (Cr)", 74, "r"), ("Baaki Rs", 74, "r")], "rows": T}],
            (("Opening", op), ("Rakam", dr), ("Mila", cr), ("Lena baaki" if bal >= 0 else "Party ka jama", abs(bal))), "rkl")
    st.caption("Baaki mein minus (-) ka matlab party ka paisa jama hai. Bill bana ho to bill wali party ka naam aur bill ki rakam, warna To Pay LR consignee ka aur baaki LR consignor ka. Mila = LR ka advance aur Paid LR (baad mein aaya payment is software mein likha nahi jaata).")

def rk_due():
    st.subheader("👥 Party-wise baaki")
    _rows, ent, _b = _rk_book(); g = {}
    for e in ent:
        x = g.setdefault(_pkey(e["party"]), [e["party"] or "(naam nahi likha)", 0.0, 0.0]); x[1] += e["dr"]; x[2] += e["cr"]
    only = st.checkbox("Sirf jinse paisa baaki hai", value=True, key="rkd_o")
    T = sorted([[x[0], round(x[1], 2), round(x[2], 2), round(x[1] - x[2], 2)] for x in g.values() if not only or x[1] - x[2] > .5], key=lambda x: -x[3])
    rk_show("Party-wise baaki", f"{dt.date.today():%d-%m-%Y} tak", [{"title": "", "sheet": "Party baaki", "total": True, "heads": [("Party", 240, "t"), ("Kul rakam Rs", 95, "r"), ("Mil chuka Rs", 95, "r"), ("Baaki Rs", 95, "r")], "rows": T}], (("Party", str(len(T))), ("Kul baaki", round(sum(x[3] for x in T), 2))), "rkd")
    st.caption("Bill bana ho to bill wali party ka naam aur bill ki rakam, warna To Pay LR consignee ka aur baaki LR consignor ka. Mila = LR ka advance aur Paid LR (baad mein aaya payment is software mein likha nahi jaata).")

# ---------- Truck-wise ----------
def _rk_trucks(r):
    """{key: naam}"""
    return {re.sub(r"[^A-Z0-9]", "", str(x).upper()): str(x).strip().upper() for x in [r.get("truck")] if re.sub(r"[^A-Z0-9]", "", str(x).upper())}

def rk_truck():
    st.subheader("🚛 Truck-wise Report")
    p = _rk_period("rkt_")
    if not p:
        return
    rows = [r for r in lr_all() if _lr_date(r) and p[0] <= _lr_date(r) <= p[1]]; g, nm = {}, {}
    for r in rows:
        for k, n in (_rk_trucks(r) or {"": "(truck nahi likha)"}).items():
            nm.setdefault(k, n); g.setdefault(k, []).append(r)
    tk = st.selectbox("Truck", ["*"] + sorted(k for k in g if k), key="rkt_t", format_func=lambda k: "Sabhi truck" if k == "*" else nm.get(k, k))
    if tk != "*" and tk in g:
        L = g[tk]; t = rk_lr_table(L, "")
        rk_show(f"Truck Report - {nm[tk]}", _rk_sub(p), [t], (("LR", str(len(L))), ("Total", round(sum(map(_rk_tot, L)), 2)), ("LR par mila", round(sum(map(_rk_got, L)), 2)), ("Baaki", round(sum(_rk_tot(r) - _rk_got(r) for r in L), 2))), "rkt1"); return
    T = [[nm[k], len(v), _rk_pk_sum(v), ", ".join(dict.fromkeys(str(r.get("to") or "").strip() for r in v if r.get("to"))), max(map(_lr_date, v)), round(sum(map(_rk_tot, v)), 2), round(sum(map(_rk_got, v)), 2), round(sum(_rk_tot(r) - _rk_got(r) for r in v), 2)] for k, v in sorted(g.items(), key=lambda x: (x[0] == "", x[0]))]
    rk_show("Truck-wise Report", _rk_sub(p), [_rk_nb({"title": "", "sheet": "Truck-wise", "total": True, "heads": [("Truck", 84, "t"), ("LR", 34, "n"), ("Pkgs", 44, "n"), ("Kahan gaya", 170, "t"), ("Aakhri LR", 56, "d"), ("Total Rs", 74, "r"), ("Mila Rs", 74, "r"), ("Baaki Rs", 74, "r")], "rows": T})],
            (("Truck", str(len([k for k in g if k]))), ("LR", str(len(rows))), ("Total", round(sum(map(_rk_tot, rows)), 2))), "rkt")

def _rk_pk_sum(v):
    return round(sum(map(_rk_pk, v)), 2)

# ---------- Reports page ----------
def rep_center():
    R = {"📄 LR Report (day / month / LR list)": reports_page, "🧾 Invoice Report": rk_invoice, "🚛 Truck-wise Report": rk_truck, "📗 Consignor / Consignee Ledger": rk_ledger, "👥 Party-wise baaki": rk_due}
    w = st.selectbox("📑 Kaunsi report chahiye?", list(R), key="rk_which") if len(R) > 1 else list(R)[0]
    R[w]()

MENU = ["Naya LR", "Saved LR", "🧾 Bill", "🗂️ Saved Bills", "🏢 Parties", "📒 LR Register", "📊 Reports", "Company Details", "💾 Backup", "🔐 Password"]
if st.session_state.get("_open_bill_next"):
    open_bill_cb(st.session_state.pop("_open_bill_next"))
page = st.radio("Menu", MENU, horizontal=True, key="page", label_visibility="collapsed")
if page not in ("Naya LR", "🧾 Bill", "Company Details", "💾 Backup", "🔐 Password", "🚚 Challan", "Subscription"):   # list wale page chaude, taaki Edit / Delete dikhe
    st.markdown("<style>[data-testid='stMainBlockContainer'], .block-container {max-width: 1500px !important;}</style>", unsafe_allow_html=True)
if page != "📒 LR Register":
    st.session_state["rg_edit"] = None      # adhura badlav agli nayi entry par na lage
_del_msg()   # kisi bhi page par delete ka jawab

if page == "💾 Backup":
    backup_page()

if page == "🔐 Password":
    st.subheader("Password badlein")
    with st.form("pw_change", clear_on_submit=True):
        old = st.text_input("Purana password", type="password")
        n1 = st.text_input("Naya password", type="password")
        n2 = st.text_input("Naya password dobara", type="password")
        if st.form_submit_button("💾 Password badlein", type="primary", use_container_width=True):
            try:
                if not pw_check(old, pw_get()):
                    st.error("Purana password galat hai.")
                elif len(n1) < 4:
                    st.error("Naya password kam se kam 4 akshar ka rakhein.")
                elif n1 != n2:
                    st.error("Naye dono password ek jaise nahi hain.")
                else:
                    pw_set(n1)
                    st.success("Password badal gaya. Agli baar naya password daalein.")
            except Exception as e:
                st.error(f"Password nahi badla: {e}")
    st.caption("Password bhool jaayein to Streamlit Secrets mein MASTER_PASSWORD = \"koi password\" daalkar usse khol sakte hain, phir yahan naya password rakh dein.")
    st.divider()
    if st.button("🚪 Logout", use_container_width=True):
        st.session_state["auth"] = False
        st.rerun()

if page == "🧾 Bill":
    bill_page()

if page == "🗂️ Saved Bills":
    saved_bills_page()

if page == "🏢 Parties":
    parties_page()

if page == "📒 LR Register":
    register_page()

if page == "📊 Reports":
    rep_center()


if page == "Naya LR":
    if st.session_state.get("edit_lr"):
        st.info(f"✏️ Edit mode: LR {st.session_state['edit_lr']} - badlav karke PDF download karein, LR apne aap update ho jaayega.")
    _g = st.session_state.get("audio_gen", 0)
    st.audio_input("🎤 Mic dabake bolein, phir rok dein", key=f"mic_{_g}")
    st.file_uploader("📁 Ya voice file upload karein (WhatsApp voice note, mp3, m4a, wav, ogg, opus)",
                     type=["wav", "mp3", "m4a", "aac", "ogg", "opus", "oga", "flac"], key=f"upl_{_g}")
    st.text_area("Ya yahan type karein / bola hua text edit karein", key="spoken", height=80)
    st.button("🤖 Form bharein", type="primary", use_container_width=True, on_click=do_fill)
    if "msg" in st.session_state:
        kind, txt = st.session_state.pop("msg")
        getattr(st, kind)(txt)

    st.subheader("LR Form")
    plist = parties()
    c1, c2 = st.columns(2)
    c1.text_input("T.C.R. (LR) No.", key="f_lr_no")
    c2.date_input("Date", key="f_date", format="DD-MM-YYYY")
    _no = _norm_no(st.session_state["f_lr_no"])
    if _no and _no in lr_numbers() and _norm_no(st.session_state.get("edit_lr")) != _no:
        st.warning(f"⚠️ LR {st.session_state['f_lr_no'].strip()} pehle se ban chuki hai! Naya LR number daalein, "
                   "ya purani LR badalni ho to 'Saved LR' se Edit karein.")
    st.session_state["_pb_full"] = True
    _party_block()
    st.session_state["_pb_full"] = False
    c1, c2, c3 = st.columns(3)
    c1.text_input("Challan No.", key="f_challan"); c2.text_input("G.P. No.", key="f_gpno")
    c3.text_input("Party Inv. No.", key="f_invoice", help="Ek se zyada ho to comma se")
    c1.text_input("E-way Bill No.", key="f_ewaybill"); c2.text_input("Value (As declared)", key="f_value")
    c3.text_input("Train / Vehicle", key="f_truck", placeholder=f"khaali = bill mein {cfg('TRAIN') or '-'}")
    st.markdown("**Items** (Nag · Packing · Description · Weight sirf pehli line mein)")
    for i in range(int(st.session_state["n_items"])):
        if i:
            st.markdown(f"<div style='margin-top:4px;font-size:0.85em;opacity:.7'>Item {i + 1}</div>", unsafe_allow_html=True)
        if i == 0:
            a, b, w1, w2 = st.columns([1, 1.5, 1.4, 1.4])
        else:
            a, b = st.columns([1, 1.6])
        a.text_input("Nag (Pkgs)", key=f"f_ipk_{i}", on_change=_lr_rate_cb)
        b.text_input("Packing", key=f"f_ipack_{i}", placeholder="Bundle / Box")
        st.text_area("Description (Said to Contain)", key=f"f_idesc_{i}", height=72, placeholder="Saamaan ka naam")
        if i == 0:
            w1.text_input("Actual Weight", key="f_weight", placeholder="500 KG / 2 MT", on_change=_lr_rate_cb,
                          help="Unit saath mein likhein: 500 KG, 2 MT ya Fixed. Sirf number likha to KG maana jaayega.")
            w2.text_input("Charge Weight", key="f_cweight", placeholder="na ho to khaali", on_change=_lr_rate_cb)
    i1, i2 = st.columns(2)
    i1.button("➕ Item jodein", use_container_width=True, on_click=add_item, disabled=st.session_state["n_items"] >= MAXI)
    i2.button("➖ Aakhri item hatayein", use_container_width=True, on_click=del_item, disabled=st.session_state["n_items"] <= 1)
    st.markdown("**Freight · Pickup · GST**")
    r1, r2, r3 = st.columns(3)
    r1.text_input("Rate Rs.", key="f_rate", on_change=_lr_rate_cb, placeholder="jaise 1000",
                  help="Rate daalte hi Freight apne aap banta hai (Nag ya Weight x Rate). Freight haath se bhi badal sakte hain.")
    r2.selectbox("Rate kis par", list(RATE_UNITS), key="f_runit", format_func=RATE_UNITS.get, on_change=_lr_rate_cb)
    r3.text_input("Freight Rs.", key="f_freight")
    r1.text_input("🛻 Pickup Charges Rs.", key="f_pickup", help="TCR mein Pickup ke khane mein, aur bill mein alag line 'PICKUP CHARGES' aati hai.")
    r2.text_input("GST %", key="f_gstpct", placeholder="na lage to khaali")
    r3.selectbox("GST kaunsa", list(GST_TYPES), key="f_gst_type", format_func=GST_TYPES.get)
    r1.selectbox("Bhaada", ["TBB", "To Pay", "Paid", "FOC"], key="f_ftype", format_func=lambda v: {"TBB": "To Be Billed"}.get(v, v))
    r2.text_input("Advance Rs.", key="f_advance"); r3.text_input("PO Number", key="f_po_no")
    st.text_input("Notes (TCR par chhapega)", key="f_notes")
    st.checkbox("✍️ Digital signature lagayein", key="f_sign")
    d = {k: st.session_state["f_" + k] for k in KEYS}
    d["items"] = get_items(st.session_state)
    d["packages"], d["packing"], d["descr"] = items_summary(d["items"])
    d["sign"] = st.session_state["f_sign"]
    d["weight"], d["wunit"] = parse_wt(st.session_state["f_weight"])
    d["ftype"] = st.session_state["f_ftype"]; d["date"] = str(st.session_state["f_date"])
    d["consignor_gst"] = str(st.session_state["f_cnor_gst"]).strip().upper()
    d["consignee_gst"] = str(st.session_state["f_cnee_gst"]).strip().upper()
    d["runit"] = st.session_state["f_runit"]; d["gst_type"] = st.session_state["f_gst_type"]
    _t = lr_totals(d)
    _g = "IGST" if _t["igst"] else "CGST+SGST"
    st.write(f"Freight Rs {inr(num(d['freight']))} + Pickup Rs {inr(num(d['pickup']))}" + (f" + {_g} {_t['pct']:g}% Rs {inr(_t['gst'])}" if _t["gst"] else "")
             + f" = **Grand Total Rs {inr(_t['gross'])}**" + (f"  |  Balance Rs {inr(_t['topay'])}" if _t["adv"] else ""))
    copy_choice("ncopy_new"); sheet_choice("LR", "sheet_new")
    b1, b2, b3 = st.columns(3)
    editing = st.session_state.get("edit_lr")
    sv = "💾 Update" if editing else "💾 Save"
    pdf1 = make_pdf(d); pdf = sheet_pdf("LR", pdf1)   # WhatsApp par hamesha poore page wali jaati hai
    fname = pdf_name(d)
    wa_to = cfg("WA_TO", "")
    if wa_ready() and wa_number(wa_to):
        st.checkbox(f"📲 PDF download karte hi WhatsApp par {wa_number(wa_to)} ko bhejein", value=True, key="f_wa")
    send = wa_ready() and wa_number(wa_to) and st.session_state.get("f_wa", True)
    _prob = lr_save_problem(d)
    if _prob:
        st.warning("⚠️ " + _prob + "  (Save hone ke baad hi PDF / Print milega.)")
    if send:
        summary = f"{d['lr_no']} | {d['frm']} se {d['to']} | {d['consignor']}"[:200]
        caption = f"LR No: {d['lr_no']}\n{d['frm']} to {d['to']}\nConsignor: {d['consignor']}\nConsignee: {d['consignee']}\nGoods: {d['packages']} {d['packing']} {d['descr']}"
        b1.button(f"{sv} + 📄 PDF + WhatsApp", use_container_width=True, type="primary", disabled=bool(_prob), key='dfr2985', on_click=_defer_cb, args=('dfr2985',))
        _run_defer('dfr2985', dl_cb, (d, pdf1, fname, wa_to, caption, summary), dl=(pdf, fname))
    else:
        b1.button(f"{sv} + 📄 PDF", use_container_width=True, type="primary", disabled=bool(_prob), key='dfr2988', on_click=_defer_cb, args=('dfr2988',))
        _run_defer('dfr2988', dl_cb, (d,), dl=(pdf, fname))
        if not wa_ready():
            st.caption("WhatsApp par apne aap bhejne ke liye secrets mein WA_TOKEN aur WA_PHONE_ID daalein.")
    try:
        b3.download_button("🔳 QR (PNG)", qr_png(lr_qr_payload(d)), file_name=f"{d['lr_no']}_QR.png", mime="image/png", use_container_width=True)
    except Exception as e:
        b3.caption(f"QR nahi bana: {e}")
    b2.button(f"{sv} + 🖨️ Print", use_container_width=True, disabled=bool(_prob), key='dfr2996', on_click=_defer_cb, args=('dfr2996',))
    _run_defer('dfr2996', save_print_cb, (d,))
    if st.session_state.pop("do_print_lr", False):
        st.caption("LR save ho gaya. Print window na khule (mobile par) to ye button dabayein:")
        print_button(pdf, "🖨️ LR Print karein", "plr", auto=True)
    if "msg2" in st.session_state:
        kind, txt = st.session_state.pop("msg2")
        getattr(st, kind)(txt)
    st.button("🧾 Is LR ka Bill banayein", use_container_width=True, key='dfr3003', on_click=_defer_cb, args=('dfr3003',))
    _run_defer('dfr3003', bill_from_form_cb, (d,))
    st.button("➕ Naya LR (form saaf)", use_container_width=True, on_click=reset_form)


def _lr_table(df, acts):
    """List: line par click karke LR chunein; aakhri mein Edit / Delete."""
    st.caption("👇 List mein kisi bhi LR ki line par click karein, neeche uske Edit / Bill / Print button aa jayenge.")
    return sel_table(df, acts, "lr_table")


def _lr_pick_ui(shown, sel):
    """List click ya LR number se ek LR chunein; kuch na chuna ho to None."""
    _click_wins(sel, "lr_jump", "_lr_last")
    j1, _j2 = st.columns([3, 1])
    jn = j1.text_input("Ya LR number likhein", key="lr_jump", placeholder="LR number").strip().upper()
    if jn:
        hit = [i for i, r in enumerate(shown) if str(r.get("lr_no", "")).strip().upper() == jn]
        if hit:
            pick = hit[0]
        else:
            j1.caption("Ye LR number list mein nahi mila.")
            return None
    elif sel and sel[0] < len(shown):
        pick = sel[0]
    else:
        st.info("Upar list mein LR par click karein (ya LR number likhein).")
        return None
    r_ = shown[pick]
    st.markdown(f"**Chuna gaya LR: {r_.get('lr_no', '')}** | {r_.get('date', '')} | {r_.get('consignor', '')} ➜ {r_.get('consignee', '')}")
    return pick


if page == "Saved LR":
    st.caption("Storage: " + storage_mode())
    try:
        rows = lr_all()
    except Exception as e:
        rows = []
        st.error(f"Saved LR nahi mil paye: {e}")
    if not rows:
        st.info("Abhi koi LR save nahi hua. PDF download karte hi LR apne aap save ho jaata hai.")
    else:
        q = st.text_input("🔎 Khojein (TCR number, party, train, city...)", key="lr_q").strip().lower()
        def _line(r):
            return " ".join(str(r.get(k, "")) for k in ("lr_no", "consignor", "consignee", "frm", "to", "truck", "invoice")).lower()
        shown = [r for r in rows if q in _line(r)] if q else rows
        def _dd(x):
            try:
                return dt.date.fromisoformat(str(x)).strftime("%d-%m-%Y")
            except ValueError:
                return str(x)
        df = pd.DataFrame([{"TCR No": r["lr_no"], "Date": _dd(r["date"]), "Consignor": r["consignor"], "Consignee": r["consignee"],
                            "From": r["frm"], "To": r["to"], "Train": r["truck"], "Weight": wtxt(r), "Freight": r["freight"], "Pickup": r.get("pickup", ""), "Grand Total": inr(lr_totals(r)["gross"]),
                            "Advance": r["advance"], "Invoice": r["invoice"],
                            "Bill No": (r.get("bill") or r.get("billed_in") or {}).get("inv_no", "")} for r in shown])
        _sel_rows = _lr_table(df, [A_lr(r) for r in shown])
        if shown:
            idx = _lr_pick_ui(shown, _sel_rows)
            if idx is not None:
                e1, e2 = st.columns(2)
                e1.button("✏️ Ye LR edit karein / PDF dobara banayein", type="primary", use_container_width=True,
                          on_click=edit_lr_cb, args=(shown[idx],))
                e2.button("🧾 Bill dekhein" if (shown[idx].get("bill") or shown[idx].get("billed_in")) else "🧾 Is LR ka Bill banayein", use_container_width=True,
                          on_click=open_bill_cb, args=(shown[idx]["lr_no"],))
                delete_ui("lr", shown[idx]["lr_no"], f"LR {shown[idx]['lr_no']}")
                copy_choice("ncopy_saved"); sheet_choice("LR", "sheet_saved")
                _oth = None
                if sheet_mode("LR") == "2":
                    _oth = st.selectbox("A4 ke doosre aadhe hisse mein", [r["lr_no"] for r in shown if r["lr_no"] != shown[idx]["lr_no"]], index=None, key="lr_second",
                                        placeholder="Isi LR ki doosri copy (ya doosri LR chunein)")
                p1, p2 = st.columns(2)
                with p1:
                    try:
                        print_button(sheet_pdf("LR", make_pdf(shown[idx]), make_pdf(next(r for r in shown if r["lr_no"] == _oth)) if _oth else None), f"🖨️ LR {shown[idx]['lr_no']} Print", "slr")
                    except Exception as e:
                        st.caption(f"LR print nahi bana: {e}")
                with p2:
                    if shown[idx].get("bill"):
                        try:
                            print_button(sheet_pdf("BILL", make_bill_pdf(shown[idx], shown[idx]["bill"])), f"🖨️ Bill {shown[idx]['bill'].get('inv_no', '')} Print", "sbill")
                        except Exception as e:
                            st.caption(f"Bill print nahi bana: {e}")
        else:
            st.warning("Koi LR nahi mila.")
        st.download_button("⬇️ Excel/CSV", df.to_csv(index=False).encode("utf-8-sig"), "lr_list.csv", "text/csv")

if page == "Company Details":
    st.caption("Ye details TCR aur Bill ke PDF mein chhapti hain. Badalkar Save karein.")
    FIELDS = [("COMPANY_NAME", "Company ka naam", ""), ("TAGLINE", "Tagline (naam ke neeche)", ""), ("COMPANY_ADDRESS", "Poora address", ""),
              ("GSTIN", "GSTIN", ""), ("PAN", "PAN No.", ""), ("UDYAM", "UDYAM number (bill par)", ""),
              ("MOBILES", "Mobile numbers (comma se alag, max 3)", ""), ("EMAIL", "Email", ""), ("ROUTES", "TCR ki sabse neeche wali line (routes)", ""),
              ("GST_RATE", "Naye TCR mein GST % (khaali = na lage)", ""), ("TRAIN", "Bill ke Train khane mein (TCR mein na likha ho to)", ""), ("HSN", "Bill ka HSN Code", ""),
              ("LR_COPIES", "TCR ki copies (comma se alag; har copy ka alag page)", "CONSIGNEE COPY,CONSIGNOR COPY,DRIVER COPY,TRANSPORTER COPY"),
              ("APP_URL", "App ka online link (QR scan par TCR / bill isi se khulega, jaise https://xxxx.streamlit.app)", ""),
              ("LR_PREFIX", "TCR number ka prefix (khaali = sirf number)", ""), ("LR_START", "Pehla TCR number (is software se)", ""),
              ("WA_TO", "WhatsApp number jis par LR PDF jaana hai (country code ke saath, jaise 919876543210)", ""),
              ("BILL_PREFIX", "Bill number ka prefix (naye financial year mein badlein)", ""), ("BILL_START", "Pehla bill number (is software se)", ""),
              ("BILL_COPIES", "Bill ki copies (khaali = 1 bina naam; jaise ORIGINAL FOR RECIPIENT,DUPLICATE)", ""),
              ] + BANK_FIELDS
    with st.form("company"):
        vals = {k: st.text_input(lab, value=cfg(k, dflt), key="cfg_" + k) for k, lab, dflt in FIELDS}
        vals["BANK_QR"] = st.selectbox("Bill par bank ke paas wala QR", list(QR_MODES), format_func=QR_MODES.get, key="cfg_BANK_QR",
                                       index=list(QR_MODES).index(cfg("BANK_QR")) if cfg("BANK_QR") in QR_MODES else 0)
        vals["BILL_TERMS"] = st.text_area("Bill ki Terms & Condition (har line alag)", value=cfg("BILL_TERMS"), key="cfg_BILL_TERMS", height=110)
        logo = st.file_uploader("Logo (png/jpg) - TCR aur Bill mein MSL logo ki jagah lagega", type=["png", "jpg", "jpeg"])
        stamp_up = st.file_uploader("Rubber stamp (png/jpg) - bill par sign ke saath lagega", type=["png", "jpg", "jpeg"])
        sign_up = st.file_uploader("Digital signature (png/jpg) - TCR aur Bill dono par lagega", type=["png", "jpg", "jpeg"])
        if st.form_submit_button("💾 Save Company Details", use_container_width=True):
            try:
                cfg_save(vals)
                if logo is not None:
                    img_save("logo", prep_png(logo.getvalue(), max_w=900))
                if stamp_up is not None:
                    img_save("stamp", prep_png(stamp_up.getvalue(), ink=(88, 60, 185), max_w=900))
                if sign_up is not None:
                    img_save("sign", prep_png(sign_up.getvalue(), ink=(20, 50, 200), max_w=700))
            except Exception as e:
                st.error(f"Poora save nahi hua: {e}")
            else:
                st.success("Save ho gaya. Ab se PDF mein ye details aayengi.")
    cc1, cc2 = st.columns(2)
    if os.path.exists(LOGO):
        cc1.image(LOGO, width=90, caption="Current logo")
    if os.path.exists(SIGN):
        cc2.image(SIGN, width=140, caption="Current signature")
    if os.path.exists(STAMP):
        st.image(STAMP, width=200, caption="Current rubber stamp")

st.session_state.pop("_defer", None)   # na chala ho to agli baar mat chalao
