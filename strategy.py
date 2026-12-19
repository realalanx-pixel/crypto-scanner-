"""4H liquidity zone + 15m CHoCH/retest signal engine. Short = mirrored long."""
import os
import numpy as np
import pandas as pd

H4 = 4 * 3600 * 1000
L = R = 3                                   # 15m swing pivots
ZL = ZR = 4                                 # 4H swing pivots
ZONE_ATR = float(os.getenv("ZONE_ATR", 0.25))
ZONE_LIFE = int(os.getenv("ZONE_LIFE", 60))          # 4H candles
TOUCH_WAIT, RETEST_WAIT = 40, 24                     # 15m candles
RETEST_TOL = 0.001
SL_ATR = float(os.getenv("SL_ATR", 0.3))
MIN_RR = float(os.getenv("MIN_RR", 2.0))


def _atr(df, n=14):
    pc = df.close.shift()
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean().values


def _pivots(x, left, right):
    s = pd.Series(x)
    return (s == s.rolling(left + right + 1, center=True).max()).fillna(False).values


def _mirror(df):
    m = df.copy()
    m["open"], m["close"] = -df.open, -df.close
    m["high"], m["low"] = -df.low, -df.high
    return m


def _scan_long(d4, d15, recent):
    a4, a15 = _atr(d4), _atr(d15)
    t4, lo4 = d4.time.values.astype("int64"), d4.low.values
    zones = []
    for j in np.where(_pivots(-lo4, ZL, ZR))[0]:
        k = j + ZR
        if k >= len(d4) or np.isnan(a4[k]):
            continue
        avail = t4[k] + H4
        zones.append(dict(avail=avail, end=avail + ZONE_LIFE * H4, lo=lo4[j] - ZONE_ATR * a4[k],
                          top=lo4[j] + ZONE_ATR * a4[k], atr=a4[k]))
    zones.sort(key=lambda z: z["avail"])

    t = d15.time.values.astype("int64")
    o, h, l, c = (d15[k].values for k in ("open", "high", "low", "close"))
    is_sh = _pivots(h, L, R)
    n = len(c)
    sh, active, p, st, sigs = [], [], 0, None, []
    for i in range(n):
        if i - R >= 0 and is_sh[i - R]:
            sh.append(h[i - R])
        while p < len(zones) and zones[p]["avail"] <= t[i]:
            active.append(zones[p]); p += 1
        active = [z for z in active if z["end"] > t[i]]
        if np.isnan(a15[i]):
            continue
        if st is None:
            if not sh:
                continue
            for z in active:
                if l[i] <= z["top"]:
                    active.remove(z)
                    level = sh[-1]
                    tp = next((v for v in reversed(sh[-200:]) if v > level + 0.002 * abs(level)), None)
                    if level > c[i] and tp:
                        st = dict(z=z, ti=i, sweep=l[i], level=level, tp=tp, ph=0)
                    break
            continue
        st["sweep"] = min(st["sweep"], l[i])
        z = st["z"]
        if st["ph"] == 0:
            if st["sweep"] < z["lo"] - 1.5 * z["atr"] or i - st["ti"] > TOUCH_WAIT:
                st = None
            elif c[i] > st["level"]:
                st["ph"], st["ci"] = 1, i
        else:
            if i - st["ci"] > RETEST_WAIT or c[i] < st["sweep"]:
                st = None
            elif l[i] <= st["level"] + RETEST_TOL * abs(st["level"]) and c[i] > st["level"] and c[i] > o[i]:
                e = c[i]
                sl = st["sweep"] - SL_ATR * a15[i]
                risk = e - sl
                if risk > 0 and (st["tp"] - e) / risk >= MIN_RR and i >= n - recent:
                    sigs.append(dict(time=int(t[i]), entry=e, sl=sl, tp=st["tp"], level=st["level"],
                                     rr=round((st["tp"] - e) / risk, 2)))
                st = None
    return sigs, [z for z in active if z["end"] > t[-1]]


def scan(d4, d15, recent=3):
    """d4/d15: DataFrames (time in ms, open, high, low, close) of CLOSED candles.
    Returns (signals, zones) in real prices."""
    out_sigs, out_zones = [], []
    for side, sign, a, b in (("long", 1, d4, d15), ("short", -1, _mirror(d4), _mirror(d15))):
        sigs, zones = _scan_long(a, b, recent)
        for s in sigs:
            out_sigs.append(dict(side=side, time=s["time"], entry=sign * s["entry"], sl=sign * s["sl"],
                                 tp=sign * s["tp"], level=sign * s["level"], rr=s["rr"]))
        for z in zones:
            lo, top = sorted((sign * z["lo"], sign * z["top"]))
            out_zones.append(dict(side=side, lo=lo, top=top))
    return out_sigs, out_zones
