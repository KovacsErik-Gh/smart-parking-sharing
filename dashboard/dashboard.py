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
    try:
        r = requests.request(method, API + path, timeout=3, **kw)
        return r.status_code, r.json()
    except requests.RequestException as e:
        return 0, {"detail": str(e)}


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


live_panel()
st.divider()
l, r, o = st.columns(3)
now = datetime.now(timezone.utc)
with l.form("listing"):
    st.subheader("Listează un loc")
    spot = st.text_input("Loc (ex. A001)"); owner = st.text_input("Proprietar", "ana")
    hours = st.number_input("Disponibil (ore)", 1, 72, 4); price = st.number_input("Preț/oră", 0.0, 100.0, 5.0)
    if st.form_submit_button("Listează"):
        api("POST", "/spots", json={"id": spot, "owner": owner})
        code, res = api("POST", "/listings", json={"spot_id": spot, "price_per_hour": price,
                        "start": now.isoformat(), "end": (now + timedelta(hours=hours)).isoformat()})
        st.success(res) if code == 200 else st.error(res)
with r.form("reserve"):
    st.subheader("Rezervă")
    lid = st.number_input("ID listare", 1, step=1); drv = st.text_input("Șofer", "dan")
    rh = st.number_input("Durată (ore)", 1, 24, 1)
    if st.form_submit_button("Rezervă"):
        code, res = api("POST", "/reservations", json={"listing_id": lid, "driver": drv, "start": now.isoformat(),
                        "end": (now + timedelta(hours=rh)).isoformat()})
        st.success(res) if code == 200 else st.error(res)
with o.form("open"):
    st.subheader("Deschide bariera")
    rid = st.number_input("ID rezervare", 1, step=1); drv2 = st.text_input("Șofer ", "dan")
    if st.form_submit_button("Deschide"):
        code, res = api("POST", f"/reservations/{int(rid)}/open", json={"driver": drv2})
        st.success(res) if code == 200 else st.error(res)
