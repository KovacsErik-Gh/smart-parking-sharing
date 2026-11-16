"""Dashboard Streamlit (client al API-ului backend). Rulare: streamlit run dashboard/dashboard.py"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # rădăcina proiectului

import pandas as pd
import requests
import streamlit as st

API = os.getenv("API_URL", "http://localhost:8000")
REFRESH_S = int(os.getenv("REFRESH_S", "2"))
ICON = {"free": "🟢 liber", "occupied": "🔴 ocupat", "unknown": "⚪ necunoscut"}

st.set_page_config(page_title="Smart Parking Sharing", layout="wide")
st.title("🅿️ Smart Parking Sharing")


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
    st.dataframe(pd.DataFrame([{"loc": s["id"], "proprietar": s["owner"], "stare": ICON[s["state"]],
                                "ultimul mesaj": local(s["last_seen"]), "pierdute": s["lost"]}
                               for s in spots]), width="stretch", hide_index=True)
    _, cmds = api("GET", "/commands?limit=10")
    st.subheader("Ultimele comenzi de deschidere")
    st.dataframe(pd.DataFrame([{"loc": x["spot_id"], "trimisă": local(x["sent_ts"]), "stare": x["status"],
                                "latență ack (ms)": x["latency_ms"], "încercări": x["attempts"]}
                               for x in cmds]), width="stretch", hide_index=True)


if not login_sidebar():
    st.info("Autentifică-te în bara laterală."); st.stop()
live_panel()
st.divider()
l, r, o = st.columns(3)
role = st.session_state["role"]
now = datetime.now(timezone.utc)
with l.form("listing"):
    st.subheader("Listează un loc" + ("" if role == "owner" else " (doar proprietar)"))
    spot = st.text_input("Loc (ex. A001)")
    hours = st.number_input("Disponibil (ore)", 1, 72, 4); price = st.number_input("Preț/oră", 0.0, 100.0, 5.0)
    if st.form_submit_button("Listează"):
        api("POST", "/spots", json={"id": spot})
        code, res = api("POST", "/listings", json={"spot_id": spot, "price_per_hour": price,
                        "start": now.isoformat(), "end": (now + timedelta(hours=hours)).isoformat()})
        st.success(res) if code == 200 else st.error(res)
with r.form("reserve"):
    st.subheader("Rezervă" + ("" if role == "driver" else " (doar șofer)"))
    lid = st.number_input("ID listare", 1, step=1)
    rh = st.number_input("Durată (ore)", 1, 24, 1)
    if st.form_submit_button("Rezervă"):
        code, res = api("POST", "/reservations", json={"listing_id": int(lid), "start": now.isoformat(),
                        "end": (now + timedelta(hours=rh)).isoformat()})
        st.success(res) if code == 200 else st.error(res)
with o.form("open"):
    st.subheader("Deschide bariera")
    rid = st.number_input("ID rezervare", 1, step=1)
    if st.form_submit_button("Deschide"):
        code, res = api("POST", f"/reservations/{int(rid)}/open")
        st.success(res) if code == 200 else st.error(res)


if role == "owner":
    st.divider()
    st.subheader("📈 Când să-ți listezi locul? (predicție de ocupare)")
    code, spots = api("GET", "/spots")
    mine = [x["id"] for x in spots] if code == 200 else []
    if mine:
        sel = st.selectbox("Loc", mine)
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
