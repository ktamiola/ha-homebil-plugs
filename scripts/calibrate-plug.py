#!/usr/bin/env python3
"""Calibrate the BL0937 energy meter of an OpenBeken plug (Hombli HBSS-3200) over HTTP.

Python 3 standard library only. Run it from any machine that can reach the plug.

  calibrate-plug.py --ip 192.168.0.177 coeffs                  # stored factors (read from flash)
  calibrate-plug.py --ip 192.168.0.177 sample --secs 15        # live readings + statistics
  calibrate-plug.py --ip <new plug> apply-model                # copy the model factors (see MODEL)
  calibrate-plug.py --ip <new plug> apply-model --align-voltage-to 192.168.0.177
  calibrate-plug.py --ip <plug> align-voltage --ref <calibrated plug on the same circuit>
  calibrate-plug.py --ip <plug> match --voltage 231.4 --power 2043 --current 8.83   # reference meter
  calibrate-plug.py --ip <plug> observe --secs 60              # relay on, record, relay off
  calibrate-plug.py --ip <plug> load-run --siemens 0.019573    # known resistive load via the relay

How the firmware behaves (OpenBK7231T_App 1.18.322, drv_pwrCal.c / drv_bl0937.c), and
why this script works the way it does:

  * VoltageSet / CurrentSet / PowerSet each store  factor = real / raw  where raw is the
    pulse count of the single most recent ~1 s window. A Set is therefore a one-window
    snapshot. There is no command that sets a factor directly.
  * So we never "Set" a reference value blindly. We decide the factor we want, ask for
    X = latest_reading * wanted / current, read the stored factor back from flash and
    repeat until it is right. Any load works as the carrier, even a few watts.
  * The three factors are independent of each other.
  * GET /cm?cmnd=... never reports a rejected command; POST /api/cmnd does. A Set is
    rejected while the driver has no reading (no load for power/current, or the first
    seconds after the driver starts).
  * The factors live in the config blob (BK7231T: flash 0x1E1000, +0x498) and reach
    flash within about a second.
  * Readings show occasional one-second dips of 2-4 %; statistics here are trimmed.
"""
import argparse
import csv
import json
import os
import statistics as st
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# Model calibration: Hombli HBSS-3200 (WB2S / BK7231T + BL0937) on OpenBeken 1.18.322.
# Units are volts / amps / watts per pulse in the driver's 1 s window.
# Derived 2026-12-14 on plug hombli_91e3 (see docs/RUNBOOK.md section 5):
#   voltage - against a multimeter (about 1 %)
#   power, current - against a heat gun taken as 1690 W at 230 V (estimate, 5-7 %)
# Units of the same model differ by a few percent (2.4 % seen on voltage), so a copied
# factor is less exact than one measured on the unit itself.
MODEL = {"voltage": 0.119827121, "current": 0.0111533916, "power": 1.31879604}

FIRMWARE_DEFAULTS = {"voltage": 0.13253012048, "current": 0.0118577075, "power": 1.5}
CFG_ADDR_BK7231T = 0x1E1000
CAL_OFFSET = 0x498
SET_CMD = {"voltage": "VoltageSet", "current": "CurrentSet", "power": "PowerSet"}
UNIT = {"voltage": "V", "current": "A", "power": "W"}
DEADMAN_ID = 919


# --------------------------------------------------------------------------- plug I/O

def http_get(url, timeout=5.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


def read_energy(ip):
    raw = http_get(f"http://{ip}/cm?cmnd=" + urllib.parse.quote("Status 8"))
    e = json.loads(raw)["StatusSNS"]["ENERGY"]
    return {"voltage": float(e["Voltage"]), "current": float(e["Current"]), "power": float(e["Power"])}


def read_relay(ip):
    return json.loads(http_get(f"http://{ip}/cm?cmnd=State")).get("POWER")


def read_coeffs(ip):
    """Stored factors, read from flash. Touches only the 4-byte ident and the 32-byte
    calibration block, never the parts of the config that hold Wi-Fi or MQTT secrets."""
    ident = http_get(f"http://{ip}/api/flash/{CFG_ADDR_BK7231T:x}-4")
    if ident[:3] != b"CFG":
        raise RuntimeError(f"no OpenBeken config at 0x{CFG_ADDR_BK7231T:X} (not a BK7231T?): {ident!r}")
    blob = http_get(f"http://{ip}/api/flash/{CFG_ADDR_BK7231T + CAL_OFFSET:x}-20")
    f = struct.unpack("<8f", blob)
    i = struct.unpack("<8i", blob)
    out = {}
    for idx, name in enumerate(("voltage", "current", "power")):
        out[name] = {"value": FIRMWARE_DEFAULTS[name] if i[idx] == 0 else f[idx], "is_default": i[idx] == 0}
    return out


def run_cmd(ip, cmd):
    """POST /api/cmnd -> (ok, body). Unlike /cm this reports rejected commands."""
    req = urllib.request.Request(f"http://{ip}/api/cmnd", data=cmd.encode(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=6) as r:
            return True, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return False, e.read().decode(errors="replace")


def fmt_coeffs(c):
    return ", ".join(f"{k}={v['value']:.9g}{' (firmware default)' if v['is_default'] else ''}" for k, v in c.items())


# --------------------------------------------------------------------------- sampling

def tmean(xs, frac=0.1):
    """Trimmed mean: drops the top and bottom `frac` so one-second glitches don't count."""
    ys = sorted(xs)
    k = int(len(ys) * frac)
    core = ys[k:len(ys) - k] if len(ys) - 2 * k >= 1 else ys
    return st.fmean(core)


def log_row(log, e, tag):
    if not log:
        return
    new = not os.path.exists(log)
    with open(log, "a", newline="") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["epoch", "iso", "tag", "voltage", "current", "power"])
        w.writerow([f"{e['t']:.2f}", time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(e["t"])), tag,
                    f"{e['voltage']:.4f}", f"{e['current']:.6f}", f"{e['power']:.4f}"])


def sample(ip, secs, log=None, quiet=False, tag=""):
    """One reading per second for `secs` seconds."""
    rows = []
    t0 = time.monotonic()
    n = 0
    while True:
        target = t0 + n * 1.0
        now = time.monotonic()
        if target > now:
            time.sleep(target - now)
        if time.monotonic() - t0 >= secs:
            break
        n += 1
        try:
            e = read_energy(ip)
        except Exception as ex:
            if not quiet:
                print(f"  {time.strftime('%H:%M:%S')}  (read failed: {ex})")
            continue
        e["t"] = time.time()
        e["el"] = time.monotonic() - t0
        rows.append(e)
        if not quiet:
            va = e["voltage"] * e["current"]
            pf = f"{e['power'] / va:5.2f}" if va > 0 else "    -"
            print(f"  {time.strftime('%H:%M:%S')}  V={e['voltage']:7.2f}  I={e['current']:7.4f} A  P={e['power']:8.2f} W  PF={pf}")
        log_row(log, e, tag)
    return rows


def show_stats(rows):
    for key in ("voltage", "current", "power"):
        xs = [r[key] for r in rows]
        if not xs:
            continue
        m = st.fmean(xs)
        sd = st.pstdev(xs) if len(xs) > 1 else 0.0
        rel = f"{100 * sd / m:5.2f}%" if m else "    -"
        print(f"  {key:8s} n={len(xs):3d}  mean={m:10.4f} {UNIT[key]}  trimmed={tmean(xs):10.4f}  sd={sd:8.4f} ({rel})"
              f"  min={min(xs):10.4f}  max={max(xs):10.4f}")


# --------------------------------------------------------------------------- writing factors

def set_coeff(ip, quantity, c_target, tol_pct=0.15, max_tries=12):
    """Drive the stored factor to c_target and confirm it from flash.

    A Set stores  value / raw(latest window). Asking for
        X = latest_reading * c_target / c_current
    lands the stored factor on c_target; the value read back from flash tells us exactly
    what was stored, so we loop until it is right. Needs a reading above zero, so power
    and current need some load running (any size)."""
    # The reading is normalised by the window length but the Set uses the raw count, so a
    # window that is not exactly 1 s long stores c_goal / window_seconds. We learn that
    # ratio from what actually got stored and aim off by it on the next try.
    phi = []
    for attempt in range(1, max_tries + 1):
        c_cur = read_coeffs(ip)[quantity]["value"]
        err = 100 * (c_cur / c_target - 1)
        if abs(err) <= tol_pct:
            print(f"   {quantity} factor {c_cur:.9g} is within {tol_pct}% of target {c_target:.9g} ({err:+.3f}%)")
            return True
        r = read_energy(ip)[quantity]
        if r <= 0:
            print(f"   CANNOT SET {quantity}: it reads {r:g} - a load must be running through the plug")
            return False
        # With only a handful of pulses per window a miss means "wrong window" (4 vs 5
        # pulses), not a window-length bias, so there is nothing to learn from it.
        few_pulses = (r / c_cur) < 150
        c_goal = c_target / (st.median(phi) if (phi and not few_pulses) else 1.0)
        x = r * c_goal / c_cur
        ok, msg = run_cmd(ip, f"{SET_CMD[quantity]} {x:.5f}")
        if not ok:
            print(f"   try {attempt}: command rejected: {msg.strip()}")
            return False
        c_new = c_cur
        for _ in range(8):  # the config is flushed to flash within about a second
            time.sleep(0.6)
            c_new = read_coeffs(ip)[quantity]["value"]
            if c_new != c_cur:
                break
        if c_new != c_cur:
            phi.append(c_new / c_goal)
        print(f"   try {attempt}: reading {r:.4f} -> {SET_CMD[quantity]} {x:.4f}; stored {c_cur:.9g} -> {c_new:.9g} "
              f"(target {c_target:.9g}, off {100 * (c_new / c_target - 1):+.3f}%)")
    c_cur = read_coeffs(ip)[quantity]["value"]
    ok = abs(100 * (c_cur / c_target - 1)) <= tol_pct
    if not ok:
        print(f"   GAVE UP: {quantity} factor is {c_cur:.9g}, wanted {c_target:.9g}")
    return ok


def paired_voltage_ratio(ip, ref_ip, secs=30):
    """Median of V(ref) / V(ip) from simultaneous 1 Hz readings."""
    ratios = []
    t0 = time.monotonic()
    n = 0
    while time.monotonic() - t0 < secs:
        target = t0 + n * 1.0
        now = time.monotonic()
        if target > now:
            time.sleep(target - now)
        n += 1
        try:
            a = read_energy(ip)["voltage"]
            b = read_energy(ref_ip)["voltage"]
        except Exception:
            continue
        if a > 0 and b > 0:
            ratios.append(b / a)
    if len(ratios) < 8:
        return None
    return {"ratio": st.median(ratios), "sd_pct": 100 * st.pstdev(ratios) / st.fmean(ratios), "n": len(ratios)}


def align_voltage(ip, ref_ip, secs=30, tol_pct=0.1):
    """Make `ip` read the same voltage as the already-calibrated plug `ref_ip`.

    Valid only when both plugs sit on the same circuit and the reference plug carries no
    load: a loaded plug sees a lower voltage than its neighbours."""
    ref = read_energy(ref_ip)
    if ref["power"] > 20:
        print(f"REFUSING: reference plug carries {ref['power']:.0f} W - its voltage is not the circuit voltage")
        return False
    before = paired_voltage_ratio(ip, ref_ip, secs)
    if not before:
        print("ABORT: could not read both plugs")
        return False
    c_cur = read_coeffs(ip)["voltage"]["value"]
    c_target = c_cur * before["ratio"]
    print(f"   {ip} reads {100 * (1 / before['ratio'] - 1):+.2f}% vs {ref_ip} (n={before['n']}, scatter {before['sd_pct']:.2f}%)")
    print(f"   voltage factor {c_cur:.9g} -> target {c_target:.9g}")
    if before["sd_pct"] > 0.5:
        print("ABORT: the two plugs do not track each other closely enough - not on the same circuit?")
        return False
    if not set_coeff(ip, "voltage", c_target, tol_pct=tol_pct):
        return False
    time.sleep(2.5)
    after = paired_voltage_ratio(ip, ref_ip, 16)
    if after:
        print(f"   after: {ip} reads {100 * (1 / after['ratio'] - 1):+.2f}% vs {ref_ip} (n={after['n']})")
    return True


def apply_model(ip, voltage=True, align_to=None):
    """Copy the model factors onto a plug. Returns 0 ok, 3 power/current still need a load."""
    print("before: " + fmt_coeffs(read_coeffs(ip)))
    ok = True
    if align_to:
        ok = align_voltage(ip, align_to) and ok
    elif voltage:
        ok = set_coeff(ip, "voltage", MODEL["voltage"], tol_pct=0.1) and ok
    need_load = False
    for q in ("power", "current"):
        c = read_coeffs(ip)[q]["value"]
        if abs(c / MODEL[q] - 1) <= 0.003:
            print(f"   {q} factor already at the model value ({c:.9g})")
            continue
        if read_energy(ip)[q] <= 0:
            time.sleep(2.2)  # current refreshes only every other second
        if read_energy(ip)[q] <= 0:
            need_load = True
            print(f"   {q}: no load on the plug - switch its relay on with any appliance of 5 W or more plugged in, then re-run")
            continue
        ok = set_coeff(ip, q, MODEL[q], tol_pct=0.3) and ok
    print("after:  " + fmt_coeffs(read_coeffs(ip)))
    if not ok:
        return 1
    return 3 if need_load else 0


def match(ip, refs, secs=15):
    """Scale factors so the plug agrees with values read off a reference meter.

    The load must be steady and the reference values must be read while this runs."""
    rows = sample(ip, secs, quiet=True)
    if len(rows) < 5:
        print("ABORT: could not read the plug")
        return 1
    c = read_coeffs(ip)
    plan = {}
    for q, ref in refs.items():
        xs = [r[q] for r in rows]
        m = tmean(xs)
        if m <= 0:
            print(f"ABORT: {q} reads zero - is the load on?")
            return 1
        sd = 100 * st.pstdev(xs) / m
        if sd > 1.5:
            print(f"ABORT: {q} is not steady (sd {sd:.2f}%) - nothing changed")
            return 1
        plan[q] = c[q]["value"] * ref / m
        print(f"   {q}: plug {m:.4f}, reference {ref:g} -> plug reads {100 * (m / ref - 1):+.2f}%; factor {c[q]['value']:.9g} -> {plan[q]:.9g}")
    ok = True
    for q, target in plan.items():
        ok = set_coeff(ip, q, target, tol_pct=0.1 if q == "voltage" else 0.2) and ok
    time.sleep(2.5)
    v = sample(ip, 10, quiet=True)
    for q, ref in refs.items():
        m = tmean([r[q] for r in v])
        print(f"   after: {q} reads {m:.4f} vs reference {ref:g} ({100 * (m / ref - 1):+.2f}%; the load itself may have moved)")
    return 0 if ok else 1


# --------------------------------------------------------------------------- relay-switched runs

def relay_set(ip, on, tries=6):
    """Switch the relay and confirm the state. Never raises."""
    want = "ON" if on else "OFF"
    for _ in range(tries):
        try:
            run_cmd(ip, f"setChannel 1 {1 if on else 0}")
            time.sleep(0.4)
            if read_relay(ip) == want:
                return True
        except Exception as ex:
            print(f"   (relay {want} attempt failed: {ex})")
        time.sleep(1.0)
    return False


class RelayRun:
    """Relay on for the duration of a `with` block, off on every exit path.

    A timer inside the plug switches the relay off after `deadman` seconds even if this
    script or the network dies. Refuses to start unless the relay is off, so the load
    can be prepared (its own switch on) without it starting."""

    def __init__(self, ip, deadman):
        self.ip, self.deadman, self.off_confirmed = ip, deadman, False

    def __enter__(self):
        if read_relay(self.ip) != "OFF":
            raise RuntimeError("relay is not OFF at start")
        ok, msg = run_cmd(self.ip, f"addRepeatingEventUID {self.deadman} 1 {DEADMAN_ID} setChannel 1 0")
        if not ok:
            raise RuntimeError(f"could not arm the plug-side off timer: {msg.strip()}")
        print(f"plug-side off timer armed: {self.deadman} s")
        if not relay_set(self.ip, True):
            relay_set(self.ip, False)
            raise RuntimeError("relay did not switch on")
        self.t_start = time.monotonic()
        print(f"{time.strftime('%H:%M:%S')} relay ON")
        return self

    def __exit__(self, *exc):
        self.off_confirmed = relay_set(self.ip, False)
        if self.off_confirmed:
            print(f"{time.strftime('%H:%M:%S')} relay OFF (confirmed)")
            try:
                run_cmd(self.ip, f"cancelRepeatingEvent {DEADMAN_ID}")
            except Exception:
                pass
        else:
            print("!!! COULD NOT CONFIRM RELAY OFF - the plug-side timer stays armed; switch the load off by hand !!!")
        return False


def observe_run(ip, secs, log=None, deadman=None, tag="observe"):
    """Measurement only: relay on, record every second, relay off. Changes no calibration."""
    with RelayRun(ip, deadman or int(secs) + 40):
        rows = sample(ip, secs, log=log, tag=tag)
        if not rows or max(r["power"] for r in rows) < 50:
            print("NOTE: the load drew no power (is it switched on at its own switch?)")
            return 4
    steady = rows[len(rows) // 2:]
    v = st.median(r["voltage"] for r in steady)
    p = tmean([r["power"] for r in steady])
    i = tmean([r["current"] for r in steady])
    print(f"second half: {p:.1f} W at {v:.2f} V, {i:.4f} A; P/V^2 = {1000 * p / v ** 2:.3f} mS; P/(V*I) = {p / (v * i):.4f}")
    return 0


def load_run(ip, g_ref, log=None, deadman=200, warm_max=90, measure=15, verify=12, gate=(0.7, 1.4), dry_run=False):
    """Switch a known resistive load on via the relay and calibrate power + current to
    P = g_ref * V^2 and I = g_ref * V (power factor 1), then switch it off again.

    Stops without changing anything if the load draws nothing, never becomes steady, or
    reads so far from the reference that it cannot be a calibration error."""
    c0 = read_coeffs(ip)
    print("before: " + fmt_coeffs(c0))
    rc = 1
    run = RelayRun(ip, deadman)
    with run:
        rows = []
        steady = False
        n = 0
        while time.monotonic() - run.t_start < warm_max:
            target = run.t_start + 1.0 + n * 1.0
            now = time.monotonic()
            if target > now:
                time.sleep(target - now)
            n += 1
            try:
                e = read_energy(ip)
            except Exception as ex:
                print(f"   (read failed: {ex})")
                continue
            e["t"] = time.time()
            el = time.monotonic() - run.t_start
            rows.append(e)
            print(f"   +{el:5.1f}s  V={e['voltage']:7.2f}  I={e['current']:7.4f}  P={e['power']:8.2f}")
            log_row(log, e, "run-warmup")
            if el >= 8 and max(r["power"] for r in rows) < 50:
                print("ABORT: the load is drawing no power (is it switched on at its own switch?)")
                return 4
            if len(rows) >= 14 and el >= 15:
                last = rows[-10:]
                vmed = st.median(r["voltage"] for r in last)
                g = [r["power"] / vmed ** 2 for r in last]
                gm = st.fmean(g)
                rel_sd = 100 * st.pstdev(g) / gm if gm else 999
                drift = 100 * (st.fmean(g[5:]) - st.fmean(g[:5])) / gm if gm else 999
                if rel_sd < 0.6 and abs(drift) < 0.4:
                    steady = True
                    print(f"   steady after {el:.0f} s (last 10 s: sd {rel_sd:.2f}%, drift {drift:+.2f}%)")
                    break
        if not steady:
            print("ABORT: the load never became steady (thermostat or electronic control?) - nothing changed")
            return 5
        m = sample(ip, measure, log=log, quiet=True, tag="run-measure")
        v_med = st.median(r["voltage"] for r in m)
        p_meas = tmean([r["power"] for r in m])
        i_meas = tmean([r["current"] for r in m])
        p_sd = 100 * st.pstdev([r["power"] for r in m]) / p_meas
        p_ref, i_ref = g_ref * v_med ** 2, g_ref * v_med
        print(f"   voltage under load {v_med:.2f} V -> reference {p_ref:.1f} W, {i_ref:.3f} A")
        print(f"   plug reads {p_meas:.1f} W (sd {p_sd:.2f}%), {i_meas:.4f} A -> power {100 * (p_meas / p_ref - 1):+.1f}%, "
              f"current {100 * (i_meas / i_ref - 1):+.1f}% vs reference")
        if not (gate[0] <= p_meas / p_ref <= gate[1]):
            print(f"STOP: reading is {p_meas / p_ref:.2f}x the reference - too far off to be a calibration error; nothing changed")
            return 6
        if p_sd > 1.5:
            print("STOP: power not steady enough during the measurement; nothing changed")
            return 5
        k_p, k_i = p_ref / p_meas, i_ref / i_meas
        if dry_run:
            print(f"dry run: would scale the power factor by {k_p:.5f} and the current factor by {k_i:.5f}")
            rc = 0
        else:
            ok_p = set_coeff(ip, "power", c0["power"]["value"] * k_p, tol_pct=0.2)
            ok_i = set_coeff(ip, "current", c0["current"]["value"] * k_i, tol_pct=0.3)
            v = sample(ip, verify, log=log, quiet=True, tag="run-verify")
            v2 = st.median(r["voltage"] for r in v)
            p2 = tmean([r["power"] for r in v])
            i2 = tmean([r["current"] for r in v])
            print(f"   after: {p2:.1f} W at {v2:.2f} V and {i2:.4f} A; reference {g_ref * v2 ** 2:.1f} W, {g_ref * v2:.4f} A")
            print(f"   power error {100 * (p2 / (g_ref * v2 ** 2) - 1):+.2f}%, current error {100 * (i2 / (g_ref * v2) - 1):+.2f}%, "
                  f"power factor {p2 / (v2 * i2):.3f}")
            rc = 0 if (ok_p and ok_i) else 7
    if run.off_confirmed:
        time.sleep(2.5)  # let the last loaded window age out of the readings
        z = sample(ip, 6, log=log, quiet=True, tag="run-zero")
        if z:
            print(f"   load off: power reads max {max(r['power'] for r in z):.2f} W")
    print("after:  " + fmt_coeffs(read_coeffs(ip)))
    return rc


# --------------------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ip", required=True, help="plug address (host or host:port)")
    ap.add_argument("--log", default=None, help="append every reading to this CSV")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("coeffs", help="show the stored factors")
    p = sub.add_parser("sample", help="print live readings and statistics")
    p.add_argument("--secs", type=float, default=15)
    p = sub.add_parser("set-coeff", help="write one factor exactly (power/current need a load running)")
    p.add_argument("quantity", choices=["voltage", "current", "power"])
    p.add_argument("value", type=float)
    p = sub.add_parser("apply-model", help="copy the HBSS-3200 model factors onto this plug")
    p.add_argument("--no-voltage", action="store_true", help="leave the voltage factor alone")
    p.add_argument("--align-voltage-to", metavar="IP", help="take the voltage from this calibrated plug instead of the model value")
    p = sub.add_parser("align-voltage", help="read the same voltage as a calibrated plug on the same circuit")
    p.add_argument("--ref", required=True, metavar="IP")
    p.add_argument("--secs", type=float, default=30)
    p = sub.add_parser("match", help="agree with a reference meter (steady load on; enter what the meter shows)")
    p.add_argument("--voltage", type=float)
    p.add_argument("--power", type=float)
    p.add_argument("--current", type=float)
    p.add_argument("--secs", type=float, default=15)
    p = sub.add_parser("observe", help="relay on, record, relay off; changes nothing")
    p.add_argument("--secs", type=float, required=True)
    p.add_argument("--deadman", type=int, default=None)
    p = sub.add_parser("load-run", help="calibrate power+current against a known resistive load via the relay")
    p.add_argument("--siemens", type=float, required=True, help="load conductance = watts / volts^2")
    p.add_argument("--deadman", type=int, default=200)
    p.add_argument("--warm-max", type=float, default=90)
    p.add_argument("--dry-run", action="store_true", help="measure and report, write nothing")
    a = ap.parse_args()

    try:
        if a.cmd == "coeffs":
            c = read_coeffs(a.ip)
            for k, v in c.items():
                note = "firmware default" if v["is_default"] else f"{100 * (v['value'] / MODEL[k] - 1):+.2f}% vs model"
                print(f"  {k:8s} {v['value']:.9g}  ({note})")
            return 0
        if a.cmd == "sample":
            print(f"relay: {read_relay(a.ip)}")
            show_stats(sample(a.ip, a.secs, log=a.log))
            return 0
        if a.cmd == "set-coeff":
            return 0 if set_coeff(a.ip, a.quantity, a.value) else 1
        if a.cmd == "apply-model":
            return apply_model(a.ip, voltage=not a.no_voltage, align_to=a.align_voltage_to)
        if a.cmd == "align-voltage":
            return 0 if align_voltage(a.ip, a.ref, secs=a.secs) else 1
        if a.cmd == "match":
            refs = {q: getattr(a, q) for q in ("voltage", "power", "current") if getattr(a, q) is not None}
            if not refs:
                ap.error("match needs at least one of --voltage, --power, --current")
            return match(a.ip, refs, secs=a.secs)
        if a.cmd == "observe":
            return observe_run(a.ip, a.secs, log=a.log, deadman=a.deadman)
        if a.cmd == "load-run":
            return load_run(a.ip, a.siemens, log=a.log, deadman=a.deadman, warm_max=a.warm_max, dry_run=a.dry_run)
    except RuntimeError as ex:
        print(f"REFUSING: {ex}")
        return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
