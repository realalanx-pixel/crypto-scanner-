import os, asyncio, time, datetime as dt
from collections import deque
from contextlib import asynccontextmanager

import ccxt
import pandas as pd
import requests
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from strategy import scan

COINS = [c.strip().upper() for c in os.getenv("COINS", "BTC,ETH,XRP,SOL,BNB,DOGE,ADA,TRX,LINK,AVAX").split(",")]
EXCHANGE = os.getenv("EXCHANGE", "bitget")
INTERVAL = int(os.getenv("SCAN_INTERVAL", "120"))
TG_TOKEN, TG_CHAT = os.getenv("TELEGRAM_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")

ex = getattr(ccxt, EXCHANGE)({"enableRateLimit": True})
state = {"signals": deque(maxlen=200), "zones": {}, "status": {}, "last_scan": None}
seen = set()


def fetch(sym, tf, limit):
    raw = ex.fetch_ohlcv(f"{sym}/USDT", tf, limit=limit)
    df = pd.DataFrame(raw, columns=["time", "open", "high", "low", "close", "volume"])
    return df.iloc[:-1].reset_index(drop=True)          # last candle abhi band nahi hui


def notify(sig):
    if not (TG_TOKEN and TG_CHAT):
        return
    txt = (f"{sig['side'].upper()} {sig['sym']}\nEntry {sig['entry']:.6g}\nSL {sig['sl']:.6g}\n"
           f"TP {sig['tp']:.6g}\nRR {sig['rr']}")
    try:
        requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                      json={"chat_id": TG_CHAT, "text": txt}, timeout=10)
    except Exception:
        pass


def scan_all():
    for sym in COINS:
        try:
            d4, d15 = fetch(sym, "4h", 200), fetch(sym, "15m", 500)
            sigs, zones = scan(d4, d15)
            state["zones"][sym] = dict(price=float(d15.close.iloc[-1]), zones=zones)
            for s in sigs:
                key = (sym, s["side"], s["time"])
                if key in seen:
                    continue
                seen.add(key)
                s["sym"] = sym
                s["time"] = dt.datetime.fromtimestamp(s["time"] / 1000, dt.timezone.utc).isoformat()
                state["signals"].appendleft(s)
                notify(s)
            state["status"][sym] = "ok"
        except Exception as e:
            state["status"][sym] = f"error: {str(e)[:150]}"
    state["last_scan"] = dt.datetime.now(dt.timezone.utc).isoformat()


async def loop():
    while True:
        await asyncio.to_thread(scan_all)
        await asyncio.sleep(INTERVAL)


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(loop())
    yield
    task.cancel()


app = FastAPI(title="Crypto SMC Scanner", lifespan=lifespan)


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/api/signals")
def signals():
    return list(state["signals"])


@app.get("/api/zones")
def zones():
    return state["zones"]


@app.get("/api/status")
def status():
    return {"exchange": EXCHANGE, "coins": COINS, "last_scan": state["last_scan"], "status": state["status"]}


PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Crypto Scanner</title>
<style>:root{color-scheme:light dark;font-family:system-ui,sans-serif}body{margin:0;padding:12px;max-width:900px;margin:auto}
h2{margin:18px 0 6px}table{width:100%;border-collapse:collapse;font-size:13px}
td,th{padding:6px 4px;border-bottom:1px solid #8884;text-align:left}.long{color:#16a34a}.short{color:#dc2626}
.wrap{overflow-x:auto}small{opacity:.7}</style></head><body>
<h1>Crypto Scanner</h1><small id="st">loading...</small>
<h2>Signals</h2><div class="wrap"><table id="sig"></table></div>
<h2>4H Liquidity Zones</h2><div class="wrap"><table id="zn"></table></div>
<script>
const f=n=>Number(n).toPrecision(6).replace(/\\.?0+$/,'');
async function load(){
 try{
  const [s,z,t]=await Promise.all(['signals','zones','status'].map(x=>fetch('/api/'+x).then(r=>r.json())));
  const bad=Object.entries(t.status).filter(([k,v])=>v!=='ok').map(([k,v])=>k+': '+v);
  document.getElementById('st').textContent='Exchange: '+t.exchange+' | last scan: '+(t.last_scan||'pending')+(bad.length?' | '+bad.join('; '):'');
  document.getElementById('sig').innerHTML='<tr><th>Time</th><th>Coin</th><th>Side</th><th>Entry</th><th>SL</th><th>TP</th><th>RR</th></tr>'+
   (s.length?s.map(x=>`<tr><td>${x.time.slice(5,16).replace('T',' ')}</td><td>${x.sym}</td><td class="${x.side}">${x.side}</td><td>${f(x.entry)}</td><td>${f(x.sl)}</td><td>${f(x.tp)}</td><td>${x.rr}</td></tr>`).join(''):'<tr><td colspan=7>No signals yet</td></tr>');
  let rows='';
  for(const [c,d] of Object.entries(z)){
   rows+=d.zones.map(q=>`<tr><td>${c}</td><td>${f(d.price)}</td><td class="${q.side}">${q.side==='long'?'support':'resistance'}</td><td>${f(q.lo)} - ${f(q.top)}</td></tr>`).join('');
  }
  document.getElementById('zn').innerHTML='<tr><th>Coin</th><th>Price</th><th>Type</th><th>Zone</th></tr>'+(rows||'<tr><td colspan=4>Scanning...</td></tr>');
 }catch(e){document.getElementById('st').textContent='error: '+e}
}
load();setInterval(load,30000);
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
def home():
    return PAGE
