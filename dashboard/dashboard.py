"""Dashboard Streamlit (client al API-ului backend). Rulare: streamlit run dashboard/dashboard.py"""
import html
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # rădăcina proiectului

import pandas as pd
import requests
import streamlit as st

API = os.getenv("API_URL", "http://localhost:8000")
REFRESH_S = int(os.getenv("REFRESH_S", "2"))
STATE_LABEL = {"free": "liber", "occupied": "ocupat", "unknown": "necunoscut"}

st.set_page_config(page_title="Smart Parking Sharing", page_icon="🅿️", layout="wide")
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Barlow:wght@400;500;600&family=Barlow+Condensed:wght@500;600;700&display=swap');
html, body, .stApp, p, label, li, input, textarea, button, th, td { font-family: 'Barlow', system-ui, sans-serif; }
[data-testid="stIconMaterial"], [class*="material-symbols"], [class*="material-icons"] {
  font-family: 'Material Symbols Rounded', 'Material Icons' !important; }
h1, h2, h3, [data-testid="stMetricValue"] { font-family: 'Barlow Condensed', 'Arial Narrow', sans-serif; letter-spacing: .01em; }
.brand { display: flex; align-items: center; gap: 14px; margin: 0 0 .5rem; }
.brand .sign { background: #0B5CAD; color: #fff; font: 700 2rem/1 'Barlow Condensed', sans-serif;
  width: 2.6rem; height: 2.6rem; display: grid; place-items: center; border-radius: 6px; border: 2px solid #fff;
  box-shadow: 0 0 0 2px #0B5CAD; }
.brand h1 { margin: 0; padding: 0; font-size: 2.2rem; font-weight: 700; }
[data-testid="stMetricValue"] { font-weight: 600; }
[data-testid="stMetricLabel"] { opacity: .75; }
.lot { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); column-gap: 6px; row-gap: 26px;
  background-color: #151B20; border: 1px solid rgba(255,255,255,.14); padding: 22px 20px 34px; border-radius: 10px;
  margin: .5rem 0 1.2rem;
  background-image: linear-gradient(90deg, rgba(255,255,255,.28) 50%, transparent 0);
  background-size: 30px 3px; background-repeat: repeat-x; background-position: 0 calc(100% - 14px); }
.bay { display: flex; flex-direction: column; justify-content: space-between; gap: 8px; min-height: 120px;
  padding: 10px 14px 12px; color: #fff; border: 2px solid #E9ECEE; border-top-width: 5px; border-bottom: 0;
  border-radius: 3px 3px 0 0; }
.bay-id { font: 700 2.1rem/1 'Barlow Condensed', sans-serif; letter-spacing: .02em; }
.bay-state { font-weight: 600; font-size: 1.05rem; }
.bay-meta { font-size: .78rem; color: #AEB9C1; }
.bay.free { background: #123D29; border-top-color: #3DDC84; } .bay.free .bay-state { color: #6FF0A5; }
.bay.occupied { background: #43201F; border-top-color: #FF6B5E; } .bay.occupied .bay-state { color: #FF9C92; }
.bay.unknown { background: repeating-linear-gradient(135deg, #1E262C 0 9px, #283139 9px 11px); border-top-color: #8A949C; }
.bay.unknown .bay-state { color: #C6CFD5; }
.lot-empty { color: #C6CFD5; padding: 0 0 22px; }
.cal { overflow-x: auto; margin: .4rem 0 .6rem; }
.cal-grid { min-width: 700px; }
.cal-head, .cal-row { display: grid; grid-template-columns: 4.6rem repeat(24, 1fr); align-items: center; }
.cal-head span { font-size: .72rem; opacity: .75; }
.cal-row { margin-top: 4px; }
.cal-day { font-weight: 600; font-size: .88rem; }
.cal-day.today { color: var(--primary-color, #0B5CAD); }
.cal-h { display: flex; height: 32px; border-left: 1px solid rgba(128,128,128,.4); }
.cal-h i { flex: 1; }
.s.free { background: #2FA866; }
.s.mine { background: #2F7DE1; }
.s.busy { background: repeating-linear-gradient(135deg, #B8352B 0 4px, #8E241C 4px 7px); }
.s.off { background: repeating-linear-gradient(135deg, rgba(128,128,128,.10) 0 4px, rgba(128,128,128,.26) 4px 6px); }
.s.past { background: rgba(128,128,128,.10); }
.legend { display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: .85rem; margin: 0 0 1rem; }
.legend span::before { content: ""; display: inline-block; width: 14px; height: 14px; margin-right: 6px; vertical-align: -2px;
  border-radius: 2px; background: var(--c); }
[data-testid="stForm"] { background: transparent; border: 1px solid rgba(128,128,128,.4); border-radius: 8px; }
</style>
<div class="brand"><div class="sign">P</div><h1>Smart Parking Sharing</h1></div>
""", unsafe_allow_html=True)


def api(method: str, path: str, **kw):
    headers = {"Authorization": f"Bearer {st.session_state['token']}"} if st.session_state.get("token") else {}
    try:
        r = requests.request(method, API + path, headers=headers, timeout=3, **kw)
        if r.status_code == 401 and st.session_state.get("token"):
            st.session_state.pop("token")                 # token expirat => cere din nou login
        return r.status_code, r.json()
    except requests.RequestException as e:
        return 0, {"detail": str(e)}


def login_sidebar() -> bool:
    """Autentificare în bara laterală; tokenul JWT trăiește doar în sesiunea Streamlit."""
    with st.sidebar:
        if st.session_state.get("token"):
            st.success(f"Autentificat: {st.session_state['user']} ({st.session_state['role']})")
            if st.button("Deconectare"):
                for k in ("token", "user", "role"):
                    st.session_state.pop(k, None)
                st.rerun()
            return True
        with st.form("login"):
            u, p = st.text_input("Utilizator"), st.text_input("Parolă", type="password")
            if st.form_submit_button("Autentificare"):
                code, res = api("POST", "/auth/login", json={"username": u, "password": p})
                if code == 200:
                    st.session_state.update(token=res["access_token"], user=u, role=res["role"]); st.rerun()
                else:
                    st.error(res.get("detail", "eroare"))
    return False


def local(iso_or_epoch) -> str:
    """Conversie UTC -> ora locală doar la afișare."""
    if iso_or_epoch is None:
        return "-"
    dt = (datetime.fromtimestamp(iso_or_epoch, timezone.utc) if isinstance(iso_or_epoch, (int, float))
          else datetime.fromisoformat(iso_or_epoch))
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def lot_html(spots: list) -> str:
    """Locurile ca niște boxe de parcare pe asfalt; starea apare și ca text, nu doar ca culoare."""
    if not spots:
        return '<div class="lot"><p class="lot-empty">Niciun loc înregistrat încă. Proprietarii pot lista un loc mai jos.</p></div>'
    bays = []
    for sp in spots:
        lost = f", {sp['lost']} pierdute" if sp.get("lost") else ""
        bays.append(
            f'<div class="bay {sp["state"]}"><span class="bay-id">{html.escape(sp["id"])}</span>'
            f'<span class="bay-state">{STATE_LABEL[sp["state"]]}</span>'
            f'<span class="bay-meta">{html.escape(str(sp["owner"]))}, {local(sp["last_seen"])[11:19]}{lost}</span></div>')
    return f'<div class="lot">{"".join(bays)}</div>'


def show_result(code: int, res, ok_msg: str) -> None:
    """Succes: mesajul se afișează după reîncărcare (listele se actualizează); eroare: imediat, cu motivul."""
    if code == 200:
        st.session_state["flash"] = ok_msg
        st.rerun()
    detail = res.get("detail", res) if isinstance(res, dict) else res
    st.error(f"Nu s-a putut face: {detail}" if code else f"Backend indisponibil: {detail}")


@st.fragment(run_every=REFRESH_S)     # reîmprospătare periodică fără să blocheze UI-ul
def live_panel():
    code, spots = api("GET", "/spots")
    if code != 200:
        st.error(f"Backend indisponibil: {spots}"); return
    _, stats = api("GET", "/stats")
    if "occupancy" not in stats:
        return
    occ, lat, msg = stats["occupancy"], stats["sensor_latency_ms"], stats["messages"]
    c = st.columns(5)
    c[0].metric("Libere", occ["free"]); c[1].metric("Ocupate", occ["occupied"])
    c[2].metric("Necunoscute", occ["unknown"])
    c[3].metric("Latență senzor p95 (ms)", f"{lat.get('p95', 0):.1f}")
    c[4].metric("Mesaje pierdute", f"{msg['lost']} ({msg['loss_rate']:.1%})")
    st.markdown(lot_html(spots), unsafe_allow_html=True)
    _, cmds = api("GET", "/commands?limit=10")
    st.subheader("Ultimele comenzi de deschidere")
    st.dataframe(pd.DataFrame([{"loc": x["spot_id"], "trimisă": local(x["sent_ts"]), "stare": x["status"],
                                "latență ack (ms)": x["latency_ms"], "încercări": x["attempts"]}
                               for x in cmds]), width="stretch", hide_index=True)


DAYS_RO = ["lun", "mar", "mie", "joi", "vin", "sâm", "dum"]
SLOT_LABEL = {"free": "liber", "mine": "rezervat de tine", "busy": "rezervat", "off": "nelistat", "past": "trecut"}


def slot_grid(spot_id: str, days: int) -> list:
    """[zi][oră][sfert] -> (început, stare). Starea: past | off (nelistat) | mine | busy | free."""
    ls = [x for x in listings if x["spot_id"] == spot_id]
    iv = lambda a, b: (datetime.fromisoformat(a), datetime.fromisoformat(b))
    wins = [iv(x["start_ts"], x["end_ts"]) for x in ls]
    busy = [iv(b["start_ts"], b["end_ts"]) for b in (ls[0]["busy"] if ls else [])]
    mine = [iv(m["start_ts"], m["end_ts"]) for m in mine_active.values() if m["spot_id"] == spot_id]
    overlaps = lambda ivs, s, e: any(a < e and b > s for a, b in ivs)
    today = now.astimezone().date()
    grid = []
    for dd in range(days):
        day, rows = today + timedelta(days=dd), []
        for h in range(24):
            qs = []
            for q in range(4):
                s = datetime.combine(day, datetime.min.time().replace(hour=h, minute=15 * q)).astimezone()
                e = s + timedelta(minutes=15)
                if e <= now:
                    st_ = "past"
                elif not any(a <= s and b >= e for a, b in wins):
                    st_ = "off"
                elif overlaps(mine, s, e):
                    st_ = "mine"
                elif overlaps(busy, s, e):
                    st_ = "busy"
                else:
                    st_ = "free"
                qs.append((s, st_))
            rows.append(qs)
        grid.append(rows)
    return grid


def calendar_html(spot_id: str, grid: list) -> str:
    head = "".join(f"<span>{h}</span>" for h in range(24))
    rows = []
    for dd, rows_h in enumerate(grid):
        day = rows_h[0][0][0]
        cells = "".join('<span class="cal-h">' + "".join(
            f'<i class="s {st_}" title="{html.escape(spot_id)}, {DAYS_RO[s.weekday()]} {s:%d.%m} {s:%H:%M}, {SLOT_LABEL[st_]}"></i>'
            for s, st_ in qs) + "</span>" for qs in rows_h)
        rows.append(f'<div class="cal-row"><span class="cal-day{" today" if dd == 0 else ""}">'
                    f'{DAYS_RO[day.weekday()]} {day:%d.%m}</span>{cells}</div>')
    legend = ('<div class="legend"><span style="--c:#2FA866">liber</span><span style="--c:#B8352B">rezervat</span>'
              '<span style="--c:#2F7DE1">rezervat de tine</span><span style="--c:#9AA3AA">nelistat sau trecut</span></div>')
    return (f'<div class="cal"><div class="cal-grid"><div class="cal-head"><span></span>{head}</div>'
            f'{"".join(rows)}</div></div>{legend}')


def next_free(grid: list) -> str | None:
    for rows_h in grid:
        for qs in rows_h:
            for s, st_ in qs:
                if st_ == "free":
                    return f"{DAYS_RO[s.weekday()]} {s:%d.%m} la {s:%H:%M}"
    return None


if not login_sidebar():
    st.info("Autentifică-te în bara laterală."); st.stop()
role = st.session_state["role"]
now = datetime.now(timezone.utc)


def still_valid(iso: str) -> bool:
    return datetime.fromisoformat(iso) > now


_, rsv = api("GET", "/reservations")
mine_active = {x["id"]: x for x in rsv
               if x["status"] == "active" and still_valid(x["end_ts"])} if isinstance(rsv, list) else {}
_, all_spots = api("GET", "/spots")
spot_state = {x["id"]: x["state"] for x in all_spots} if isinstance(all_spots, list) else {}
_, lst = api("GET", "/listings")
listings = [x for x in lst if still_valid(x["end_ts"])] if isinstance(lst, list) else []

if flash := st.session_state.pop("flash", None):
    st.success(flash)
tab_names = ["Parcare live", "Disponibilitate"] + (["Bariera"] if role == "driver" else []) \
    + (["Locurile mele"] if role == "owner" else [])
tabs = dict(zip(tab_names, st.tabs(tab_names)))

with tabs["Parcare live"]:
    live_panel()

with tabs["Disponibilitate"]:
    spot_ids = sorted({x["spot_id"] for x in listings})
    if not spot_ids:
        st.info("Niciun loc nu e listat acum. Un proprietar trebuie să listeze unul.")
    else:
        c1, c2 = st.columns([4, 1], vertical_alignment="bottom")
        sid = c1.radio("Loc", spot_ids, horizontal=True,
                       format_func=lambda i: f"{i}, {STATE_LABEL.get(spot_state.get(i), '?')}")
        ndays = c2.selectbox("Zile afișate", [7, 14], index=0)
        grid = slot_grid(sid, ndays)
        st.markdown(calendar_html(sid, grid), unsafe_allow_html=True)
        nf = next_free(grid)
        st.caption(f"Următorul interval liber: {nf}." if nf else "Niciun interval liber în zilele afișate.")
        if spot_state.get(sid) == "unknown":
            st.warning("Senzorul locului e offline: starea e necunoscută și locul nu poate fi rezervat acum.")

        with st.form("reserve"):
            my_l = next(x for x in listings if x["spot_id"] == sid)
            st.subheader(f"Rezervă locul {sid}" + ("" if role == "driver" else " (doar șofer)"))
            st.caption(f"{my_l['price_per_hour']} pe oră. Locul e listat între {local(my_l['start_ts'])[5:16]} "
                       f"și {local(my_l['end_ts'])[5:16]}.")
            local_now = now.astimezone()
            d1, d2 = st.columns(2)
            day = d1.date_input("Ziua", value=local_now.date(), min_value=local_now.date())
            at_time = d2.time_input("Începe la", value=local_now.time().replace(second=0, microsecond=0), step=60)
            h1, h2 = st.columns(2)
            dur_h = h1.number_input("Ore", 0, 24, 1)
            dur_m = h2.number_input("Minute", 0, 59, 0, step=5)
            blocked = role != "driver" or spot_state.get(sid) == "unknown"
            if st.form_submit_button("Rezervă locul", type="primary", disabled=blocked):
                start = datetime.combine(day, at_time).astimezone().astimezone(timezone.utc)   # ora locală -> UTC
                end = start + timedelta(hours=dur_h, minutes=dur_m)
                lst_x = next((x for x in listings if x["spot_id"] == sid
                              and datetime.fromisoformat(x["start_ts"]) <= start
                              and end <= datetime.fromisoformat(x["end_ts"])), None)
                clash = next((b for b in my_l["busy"] if datetime.fromisoformat(b["start_ts"]) < end
                              and datetime.fromisoformat(b["end_ts"]) > start), None)
                if dur_h == 0 and dur_m == 0:
                    st.error("Durata trebuie să fie de cel puțin 1 minut.")
                elif start < now - timedelta(minutes=1):
                    st.error("Ora de început e în trecut. Alege o oră de acum încolo.")
                elif not lst_x:
                    st.error("Intervalul nu e în fereastra listată (zonele hașurate din calendar). Alege altă oră.")
                elif clash:
                    st.error(f"Locul e deja rezervat între {local(clash['start_ts'])[5:16]} și "
                             f"{local(clash['end_ts'])[5:16]}. Alege altă oră sau alt loc.")
                else:
                    code, res = api("POST", "/reservations", json={
                        "listing_id": int(lst_x["id"]), "start": max(start, now).isoformat(), "end": end.isoformat()})
                    show_result(code, res, f"Rezervare #{res.get('id')} confirmată pentru locul {res.get('spot_id')}, "
                                           f"{local(res.get('start_ts'))[5:16]} → {local(res.get('end_ts'))[11:16]}, "
                                           f"preț total {res.get('price')}.")

if role == "driver":
    with tabs["Bariera"]:
        with st.form("open"):
            st.subheader("Deschide bariera")
            if mine_active:
                rid = st.selectbox("Rezervarea ta", list(mine_active), format_func=lambda i: (
                    f"#{i}, locul {mine_active[i]['spot_id']}, până la {local(mine_active[i]['end_ts'])[11:16]}"))
            else:
                rid = None
                st.info("Nu ai nicio rezervare activă. Rezervă un loc ca să poți deschide bariera.")
            if st.form_submit_button("Deschide bariera", type="primary", disabled=rid is None):
                code, res = api("POST", f"/reservations/{int(rid)}/open")
                show_result(code, res, "Comandă de deschidere trimisă; vezi starea în tabelul „Ultimele comenzi”.")
        if mine_active:
            st.subheader("Rezervările mele")
            for rid_, x in mine_active.items():
                c1, c2 = st.columns([5, 1], vertical_alignment="center")
                c1.write(f"**#{rid_}**, locul {x['spot_id']}, {local(x['start_ts'])[5:16]} → "
                         f"{local(x['end_ts'])[11:16]}, {x['price']} total")
                if c2.button("Anulează", key=f"cancel{rid_}"):
                    code, res = api("DELETE", f"/reservations/{rid_}")
                    show_result(code, res, f"Rezervarea #{rid_} a fost anulată.")

if role == "owner":
    with tabs["Locurile mele"]:
        with st.form("listing"):
            st.subheader("Listează un loc")
            spot = st.text_input("Loc", placeholder="A001")
            hours = st.number_input("Disponibil (ore)", 1, 72, 4)
            price = st.number_input("Preț pe oră", 0.0, 100.0, 5.0)
            if st.form_submit_button("Listează locul", type="primary"):
                api("POST", "/spots", json={"id": spot})
                code, res = api("POST", "/listings", json={"spot_id": spot, "price_per_hour": price,
                                "start": now.isoformat(), "end": (now + timedelta(hours=hours)).isoformat()})
                show_result(code, res, f"Locul {spot} a fost listat (listarea #{res.get('id')}).")
        st.subheader("📈 Când să-ți listezi locul? (predicție de ocupare)")
        code, spots = api("GET", "/spots")
        mine = [x["id"] for x in spots] if code == 200 else []
        if mine:
            sel = st.selectbox("Loc", mine, key="forecast_spot")
            thr = st.slider("Listează când P(ocupat) este sub", 0.05, 0.6, 0.3, 0.05)
            code, fc = api("GET", f"/spots/{sel}/forecast", params={"hours": 24, "threshold": thr})
            if code != 200:
                st.warning(fc.get("detail", "predicție indisponibilă"))
            else:
                df = pd.DataFrame(fc["forecast"])
                df["ora"] = [local(t)[5:16] for t in df["ts"]]
                st.bar_chart(df.set_index("ora")["p_occupied"], y_label="P(ocupat)")
                if fc["history_hours"] < 24:
                    st.caption(f"Istoric local scurt ({fc['history_hours']} h): predicția se bazează în principal pe tiparul învățat din date ({fc['model_data']}).")
                wins = fc["suggested_windows"]
                if wins:
                    for w in wins:
                        st.success(f"Bun de listat: {local(w['start'])[5:16]} → {local(w['end'])[5:16]} ({w['hours']} h, P medie {w['mean_p_occupied']:.0%})")
                else:
                    st.info("Nu există intervale cu probabilitate de ocupare sub prag în următoarele 24 h.")
