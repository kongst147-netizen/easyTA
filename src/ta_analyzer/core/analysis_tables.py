"""Rectangular data for spreadsheet paste. Use physical axes, never plot coordinates."""
from itertools import zip_longest
import io
import math
import numpy as np

from . import power


def cell(value):
    if value is None:
        return ""
    if isinstance(value, (float, np.floating)):
        return format(value, ".16g") if math.isfinite(value) else ""
    if isinstance(value, (bool, np.bool_)):
        return str(int(value))
    text = str(value).replace("\t", " ").replace("\n", " ").replace("\r", " ")
    # Dataset names may come from imported files. Keep them literal in spreadsheets.
    if isinstance(value, str) and text.lstrip().startswith(("=", "+", "-", "@")):
        return "'"+text
    return text


def tsv(table, selected=None):
    """Return no text for an empty selection so an old clipboard stays intact."""
    if table is None:
        return ""
    headers, rows = table
    buf = io.StringIO()
    buf.write("\t".join(map(cell, headers))+"\n")
    count = 0
    for i, row in enumerate(rows):
        if selected is not None and i not in selected:
            continue
        buf.write("\t".join(map(cell, row))+"\n")
        count += 1
    return buf.getvalue() if count else ""


def matrix(wl, times, values, label, scale=1.):
    return ([label+" (nm / ps)", *times],
            ([w, *(row*scale)] for w, row in zip(wl, values)))


def power_table(record, grouped=False):
    unit = "mOD_nm" if record["settings"]["method"] == "area" else "mOD"
    fields = ["power_uW", "n", "mean", "sd", "fit", "residual", "pulse_nJ",
              "fluence_uJ_cm2", "photons_cm2", "sigma_cm2", "mean_N", "p0", "p1", "p2", "p_ge2"]
    if not grouped:
        fields[1:1] = ["repeat", "name", "shift_ps", "include", "used", "count", "raw", "signal"]
        fields += ["actual_nm", "actual_ps", "issue"]
    signals = {"raw", "signal", "mean", "sd", "fit", "residual"}
    headers = [key+"_"+unit if key in signals else key for key in fields]

    def rows():
        seen = set()
        for row in record["rows"]:
            p = row["power_uW"]
            if grouped:
                if not row["used"] or p in seen:
                    continue
                seen.add(p)
            values = []
            for key in fields:
                value = record.get(key) if key == "sigma_cm2" else row.get(key)
                if value is not None and key in signals:
                    value *= 1000
                elif isinstance(value, list):
                    value = " – ".join(dict.fromkeys(map(cell, value)))
                values.append(value)
            yield values
    return headers, rows()


def power_curves(record, traces, kind):
    """Each file keeps its own sampling, even across unequal trace lengths."""
    headers, columns = [], []
    settings = record["settings"]
    for row in record["rows"]:
        data = traces.get(row["node"])
        if not row["visible"] or data is None:
            continue
        p = row["power_uW"]
        label = f"{cell(p)} µW #{row.get('repeat', 1)} {row['name']}"
        unit = "mOD"
        if kind == "spectrum":
            axis, x, y = "wavelength_nm", data["wavelengths"], data["spectrum"]*1000
        else:
            axis, x, y = "delay_ps", data["times"], data["trace"]*1000
            if kind == "normalized":
                mode = settings["norm"]
                ref = float(settings["ref"]) if mode == "time" else None
                y = power.normalize(data["trace"], x, mode, ref, p)
                if y is None:
                    continue
                if mode == "power":
                    y = y*1000
                    unit = "mOD/uW"
                else:
                    unit = "normalized"
        headers.extend([axis, f"{label} ({unit})"])
        columns.extend([x, y])
    return headers, zip_longest(*columns)


def power_fit_curve(fit, log):
    p = np.asarray(fit["powers_uW"])
    x = (np.geomspace(p[p > 0].min(), p.max(), 240) if log
         else np.linspace(p.min(), p.max(), 240))
    return x, power.predict(x, fit)*1000


def power_fit(record, curve=False):
    fit = record["fit"]
    if not fit:
        return None
    unit = record["signal_unit"]
    if curve:
        return ["power_uW", "fit_m"+unit], zip(*power_fit_curve(fit, record["settings"]["log"]))
    return (["model", "signal_unit", "parameter", "value", "SE", "RMS", "sigma_cm2"],
            ([fit["model"], unit, name, value, error, fit["rms"], record["sigma_cm2"]]
             for name, value, error in zip(fit["labels"], fit["params"], fit["se"])))


def mx_table(result):
    f = result["summary"]
    headers = ["power_uW", "points", "RMS_mOD"]
    if "spectra" in result:
        headers += [f"P{i+1}_initial" for i in range(len(f["taus"]))]+["P_above_max"]
    else:
        headers += ["scale", "amplitude_mOD", "tau_XX_ps", "SE_ps", "tail_points", "tail_RMS_mOD"]

    def rows():
        for row in f["rows"]:
            vals = [row["power_uW"], row["n"], 1000*row["rms"]]
            if "initial" in row:
                vals += row["initial"]+[row["tail"]]
            else:
                vals += [row["scale"], row["amplitude"]*1000, row["tau_ps"],
                         row["se_ps"], row["tail_count"], row["tail_rms"]*1000]
            yield vals
    return headers, rows()


def mx_parameters(result, opts):
    f = result["summary"]
    rows = []
    if "taus" in f:
        for i, (tau, se) in enumerate(zip(f["taus"], f["errors"]), 1):
            rows.append(["tau_"+"X"*i, tau, se, "ps"])
        rows.append(["sigma", f["sigma_cm2"], f["sigma_se"], "cm²"])
    else:
        rows.append(["apparent_tau_XX", f["tau_xx"], f["se_xx"], "ps"])
    if f["auger"]:
        a = f["auger"]
        rows.extend([["estimated_tau_Auger", a["tau_ps"], None, "ps"],
                     ["k_Auger", a["rate_ps"], None, "1/ps"],
                     ["QY_XX", a["qy"], None, "1"],
                     ["k_other", opts.get("other_rate", 0.), None, "1/ps"]])
    return (["mode", "parameter", "value", "SE", "unit", "weak"],
            ([opts["mode"], *row, f["weak"]] for row in rows))


def mx_curves(result, index=None, wave=None):
    cascade = "spectra" in result
    headers = ["power_uW", "delay_ps"]
    headers += ["wavelength_nm"] if cascade else ["target_mOD", "scaled_reference_mOD"]
    headers += ["signal_mOD", "fit_mOD", "residual_mOD"]

    def rows():
        for i, p in enumerate(result["powers"]):
            if index is not None and index != i:
                continue
            for w, wl in enumerate(result.get("wl", [None])):
                if cascade and wave is not None and wave != w:
                    continue
                key = (i, slice(None), w) if cascade else i
                columns = [result[k][key]*1000 for k in ("signal", "model", "residual")]
                if not cascade:
                    columns[:0] = [result[k][i]*1000 for k in ("raw", "scaled")]
                for t, *values in zip(result["times"], *columns):
                    yield [p, t, wl, *values] if cascade else [p, t, *values]
    return headers, rows()


def mx_states(result, opts, spectra=False):
    if "spectra" not in result:
        return None
    states = ["X"*(j+1) for j in range(len(result["spectra"]))]
    if spectra:
        return (["wavelength_nm"]+[s+"_mOD" for s in states],
                zip(result["wl"], *[v*1000 for v in result["spectra"]]))
    prefix = "IRF_P_" if opts["fwhm"] else "P_"
    return (["power_uW", "delay_ps"]+[prefix+s for s in states],
            ([p, t, *values] for p, pop in zip(result["powers"], result["populations"])
             for t, values in zip(result["times"], pop)))


def spin_parameters(series, fit, band):
    if not series and not fit:
        return None
    results = series["results"] if series else [fit]
    count = len(next(f for f in results if f)["taus"])
    headers = ["from_nm", "to_nm", "points", "RMS"]
    for i in range(1, count+1):
        headers += [f"tau{i}_ps", f"SE{i}_ps", f"A{i}"]
    headers += ["offset", "weak", "status"]
    rows = []
    for j, f in enumerate(results):
        values = [series["wavelengths"][j]]*2 if series else list(band)
        if f:
            values += [f["n"], np.sqrt(np.nanmean(f["residual"]**2))]
            for triple in zip(f["taus"], f["errors"], f["amplitudes"]):
                values.extend(triple)
            values += [f["offset"], f["weak"], "ok"]
        else:
            values += [None]*(len(headers)-3)+["failed"]
        rows.append(values)
    if series:
        rows.extend([[wl, wl]+[None]*(len(headers)-3)+["excluded"] for wl in series["excluded"]])
    return headers, rows


def spin_curves(trace, fit, series=None, *, unit="mOD"):
    scale = 1000 if unit == "mOD" else 1
    headers = ["delay_ps"]+[name+"_"+unit for name in ("X", "Y", "difference", "sigma_difference")]
    if trace["mode"] != "normal":
        label = trace["label"]
        headers += [label, "sigma_"+label]
        if fit or series:
            headers += ["fit_"+label, "residual_"+label]
    if series:
        headers.insert(0, "wavelength_nm")

    def rows():
        items = (zip(series["wavelengths"], series["traces"], series["results"])
                 if series else [(None, trace, fit)])
        for wl, tr, f in items:
            diff = tr["difference"]
            sigma = np.where(np.isfinite(diff), tr["sigma_diff"], np.nan)
            cols = [tr["times"], tr["x"]*scale, tr["y"]*scale, diff*scale, sigma*scale]
            if wl is not None:
                cols.insert(0, np.full(len(diff), wl))
            if tr["mode"] != "normal":
                cols.extend([tr["value"], tr["error"]])
                if f:
                    cols.extend([f["fitted"], f["residual"]])
                elif series:
                    cols.extend([np.full(len(diff), np.nan)]*2)
            yield from zip(*cols)
    return headers, rows()
