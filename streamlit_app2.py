import streamlit as st
import pandas as pd
from pathlib import Path
import re
from urllib.parse import quote, unquote
from datetime import date, datetime
import altair as alt  # for the 100m chart

st.set_page_config(page_title="Athlete Performance Filters", layout="wide")

st.markdown(
    """
    <style>
    /* -------- st.dataframe (AG Grid) -------- */
    [data-testid="stDataFrame"] .st-ag-theme .ag-cell,
    [data-testid="stDataFrame"] .st-ag-theme .ag-header-cell,
    [data-testid="stDataFrame"] .st-ag-theme .ag-header-group-cell {
        display: flex;
        align-items: center;
        justify-content: center;   /* horizontal center */
        text-align: center !important;
    }

    /* -------- st.table (static HTML table) -------- */
    [data-testid="stTable"] table th,
    [data-testid="stTable"] table td {
        text-align: center !important;
    }

    /* Keep top-left nav buttons visually tight */
    .top-left-actions .element-container {
        margin-bottom: 0.25rem;
    }
    </style>
    """,
    unsafe_allow_html=True
)

# Fixed "today" for reproducibility (America/New_York; Aug 15, 2025)
TODAY = pd.Timestamp("2025-08-15").date()

# --- Load data ---
DEFAULT_FILES = ["test_top877.csv", "top_sprinters_race_results.csv"]
ALT_DIR = Path("/mnt/data")
dfs = []
race_df = None
top_df = None

def _read_csv_anywhere(fname: str) -> pd.DataFrame | None:
    p_local = Path(fname)
    p_alt = ALT_DIR / fname
    if p_local.exists():
        return pd.read_csv(p_local)
    if p_alt.exists():
        return pd.read_csv(p_alt)
    return None

for fname in DEFAULT_FILES:
    tmp = _read_csv_anywhere(fname)
    if tmp is not None:
        tmp.columns = tmp.columns.str.strip()
        dfs.append(tmp)
        name_lower = fname.lower()
        if name_lower == "top_sprinters_race_results.csv":
            race_df = tmp.copy()
        elif name_lower == "test_top877.csv":
            top_df = tmp.copy()

if not dfs:
    uploaded = st.file_uploader("Upload CSV(s)", type="csv", accept_multiple_files=True)
    if uploaded:
        for f in uploaded:
            tmp = pd.read_csv(f)
            tmp.columns = tmp.columns.str.strip()
            dfs.append(tmp)
            name_lower = getattr(f, "name", "").lower()
            if name_lower == "top_sprinters_race_results.csv":
                race_df = tmp.copy()
            elif name_lower == "test_top877.csv":
                top_df = tmp.copy()
    else:
        st.stop()

df = pd.concat(dfs, ignore_index=True)
df.columns = df.columns.str.strip()

# --- Prepare olympics/nation/DOB/Instagram from top_df (if available) ---
if top_df is not None:
    top_df.columns = top_df.columns.str.strip()
    for c in ["Olympics_Participation", "Nation", "DOB", "AthleteID",
              "Instagram Username", "Instagram Followers", "Instagram URL", "Athlete", "Competitor",
              "Username", "Follower Count"]:
        if c not in top_df.columns:
            top_df[c] = pd.NA

    # Allow "Competitor" as athlete name source
    if "Athlete" not in top_df.columns and "Competitor" in top_df.columns:
        top_df["Athlete"] = top_df["Competitor"]

    # Normalize Instagram fields from alternate columns if needed
    if "Username" in top_df.columns:
        if ("Instagram Username" not in top_df.columns) or top_df["Instagram Username"].isna().all() or (top_df["Instagram Username"].astype(str).str.strip() == "").all():
            top_df["Instagram Username"] = top_df["Username"]

    if "Follower Count" in top_df.columns:
        if ("Instagram Followers" not in top_df.columns) or top_df["Instagram Followers"].isna().all():
            top_df["Instagram Followers"] = top_df["Follower Count"]

    # Clean types
    top_df["Olympics_Participation"] = (
        top_df["Olympics_Participation"].astype(str).str.strip().str.title()
    )
    top_df["DOB"] = pd.to_datetime(top_df["DOB"], errors="coerce").dt.date
    top_df["Instagram Followers"] = pd.to_numeric(top_df["Instagram Followers"], errors="coerce")

    # Build Instagram URL from username (always)
    def _mk_ig_url(u):
        if pd.isna(u) or str(u).strip() == "":
            return pd.NA
        u = str(u).strip()
        return f"https://www.instagram.com/{u}/"

    top_df["Instagram URL"] = top_df["Instagram Username"].apply(_mk_ig_url)

# --- Types for full df (PB computation) ---
if "Mark" in df.columns:
    df["Mark"] = pd.to_numeric(df["Mark"], errors="coerce")
if "Year" in df.columns:
    df["Year"] = pd.to_numeric(df["Year"], errors="coerce").astype("Int64")
else:
    df["Year"] = pd.NA

# --- Normalize disciplines to 100m/200m/400m for PB computation ---
def normalize_event(x: str):
    if not isinstance(x, str):
        return None
    s = x.strip().lower()
    s = re.sub(r"[^\w\s]", " ", s)
    s = re.sub(r"\s+", " ", s)
    s = s.replace("metres", "m").replace("meters", "m")
    m = re.search(r"\b(100|200|400)\s*m\b", s)
    if m:
        return f"{m.group(1)}m"
    return None

if "Discipline" in df.columns:
    df["disc_norm"] = df["Discipline"].apply(normalize_event)
else:
    df["disc_norm"] = None

df_norm = df[df["disc_norm"].isin(["100m", "200m", "400m"])] \
            .dropna(subset=["Athlete", "Mark"], how="any").copy()

# ---- PB rows per athlete/event ----
if not df_norm.empty:
    df_norm_sorted = df_norm.sort_values(["Athlete", "disc_norm", "Mark", "Year"],
                                         ascending=[True, True, True, True])
    pb_rows = df_norm_sorted.groupby(["Athlete", "disc_norm"], as_index=False).head(1)
else:
    pb_rows = pd.DataFrame(columns=["Athlete", "disc_norm", "Mark", "Year"])

# Pivot for marks and years (PBs)
if not pb_rows.empty:
    pb_marks = pb_rows.pivot(index="Athlete", columns="disc_norm", values="Mark")
    pb_years = pb_rows.pivot(index="Athlete", columns="disc_norm", values="Year")
else:
    pb_marks = pd.DataFrame()
    pb_years = pd.DataFrame()

EVENTS = ["100m", "200m", "400m"]
existing_events = [e for e in EVENTS if e in pb_marks.columns]

# Aggregate PB table
pb_agg = pd.DataFrame(index=pb_marks.index)
for e in existing_events:
    pb_agg[e] = pb_marks[e]
    pb_agg[f"{e} Year"] = pb_years[e]
pb_agg = pb_agg.reset_index()  # "Athlete" column

# --- Build roster (keep Instagram cols here) ---
if top_df is not None and "Athlete" in top_df.columns:
    roster_cols = [
        "Athlete", "Nation", "DOB", "Olympics_Participation", "AthleteID",
        "Instagram Username", "Instagram Followers", "Instagram URL"
    ]
    for c in roster_cols:
        if c not in top_df.columns:
            top_df[c] = pd.NA
    roster = (top_df[roster_cols]
              .dropna(subset=["Athlete"])
              .drop_duplicates(subset=["Athlete"]))
else:
    roster = pb_agg[["Athlete"]].copy()
    roster["Nation"] = pd.NA
    roster["DOB"] = pd.NaT
    roster["Olympics_Participation"] = pd.NA
    roster["AthleteID"] = pd.NA
    roster["Instagram Username"] = pd.NA
    roster["Instagram Followers"] = pd.NA
    roster["Instagram URL"] = pd.NA

# Fill missing AthleteID from df if available
if {"Athlete", "AthleteID"}.issubset(df.columns):
    id_map = (df[["Athlete", "AthleteID"]]
              .dropna(subset=["Athlete"])
              .drop_duplicates(subset=["Athlete"]))
    roster = roster.merge(id_map, on="Athlete", how="left", suffixes=("", "_fromdf"))
    if "AthleteID_fromdf" in roster.columns:
        roster["AthleteID"] = roster["AthleteID"].fillna(roster["AthleteID_fromdf"])
        roster.drop(columns=["AthleteID_fromdf"], inplace=True)

# Compute Age
def compute_age(d):
    if pd.isna(d):
        return pd.NA
    try:
        return int((pd.Timestamp(TODAY) - pd.Timestamp(d)).days // 365.25)
    except Exception:
        return pd.NA

roster["Age"] = pd.to_datetime(roster["DOB"], errors="coerce").dt.date.apply(compute_age).astype("Int64")

# Merge PBs into roster
combined = roster.merge(pb_agg, on="Athlete", how="left")

# --- Representatives CSV (optional) ---
reps_df = None
for _p in [Path("representatives_23_24_25.csv"), Path("/mnt/data/representatives_23_24_25.csv")]:
    if _p.exists():
        reps_df = pd.read_csv(_p)
        break

if reps_df is None:
    st.sidebar.markdown("### Representatives CSV")
    _upload_reps = st.sidebar.file_uploader(
        "Upload representatives CSV (optional)", type="csv", key="reps_csv"
    )
    if _upload_reps is not None:
        reps_df = pd.read_csv(_upload_reps)

# Merge representatives
REP_COLS_ORDER = [
    "Representative Name",
    "Representative Email",
    "Representative Phone",
    "Representative Mobile",
    "Representative Website",
    "Representative Country",
    "Representative Country Code",
]

if reps_df is not None and "Athlete" in reps_df.columns:
    reps_df.columns = reps_df.columns.str.strip()
    if "Athlete ID" in reps_df.columns and "AthleteID" not in reps_df.columns:
        reps_df = reps_df.rename(columns={"Athlete ID": "AthleteID"})

    keep = ["Athlete", "AthleteID"] + [c for c in REP_COLS_ORDER if c in reps_df.columns]
    reps_df = reps_df[[c for c in keep if c in reps_df.columns]].copy()
    reps_df["Athlete"] = reps_df["Athlete"].astype(str).str.strip()

    dedup_keys = [c for c in ["Athlete", "AthleteID"] if c in reps_df.columns]
    reps_dedup = reps_df.drop_duplicates(subset=dedup_keys if dedup_keys else ["Athlete"])

    if {"Athlete", "AthleteID"}.issubset(reps_dedup.columns):
        combined = combined.merge(
            reps_dedup,
            on=["Athlete", "AthleteID"],
            how="left",
            suffixes=("", "_repdup")
        )
    else:
        combined = combined.merge(
            reps_dedup,
            on=["Athlete"],
            how="left",
            suffixes=("", "_repdup")
        )

    # Fill missing by name if the (Athlete, AthleteID) merge left empty
    missing_mask = pd.Series(False, index=combined.index)
    if any(c in combined.columns for c in REP_COLS_ORDER):
        base_col = next((c for c in REP_COLS_ORDER if c in combined.columns), None)
        if base_col is not None:
            missing_mask = combined[base_col].isna()

    reps_by_name = reps_dedup.drop(columns=["AthleteID"], errors="ignore")
    if not reps_by_name.empty and missing_mask.any():
        fallback = combined.loc[missing_mask, ["Athlete"]].merge(
            reps_by_name, on="Athlete", how="left", suffixes=("", "_byname")
        )
        for col in REP_COLS_ORDER:
            if col in combined.columns and f"{col}_byname" in fallback.columns:
                combined.loc[missing_mask, col] = combined.loc[missing_mask, col].fillna(
                    fallback[f"{col}_byname"].values
                )

    drop_extras = [c for c in combined.columns if c.endswith("_repdup") or c.endswith("_byname")]
    if drop_extras:
        combined.drop(columns=drop_extras, inplace=True)

# --- World Records CSV (optional) ---
wr_df = None
for _p in [Path("world_records.csv"), Path("/mnt/data/world_records.csv")]:
    if _p.exists():
        wr_df = pd.read_csv(_p)
        break

if wr_df is not None:
    wr_df.columns = wr_df.columns.str.strip()
    rename_map = {
        "discipline": "Discipline",
        "athlete": "Athlete",
        "athleteid": "AthleteID",
        "world record time": "World Record Time",
        "competition": "Competition",
        "venue": "Venue",
        "wind": "Wind",
        "date": "Date",
        "year": "Year",
        "place": "Place",
        "event": "Event",
    }
    wr_df = wr_df.rename(columns={k: v for k, v in rename_map.items() if k in wr_df.columns})

    if "Year" not in wr_df.columns and "Date" in wr_df.columns:
        wr_df["Date"] = pd.to_datetime(wr_df["Date"], errors="coerce")
        wr_df["Year"] = wr_df["Date"].dt.year
    if "Year" in wr_df.columns:
        wr_df["Year"] = pd.to_numeric(wr_df["Year"], errors="coerce").astype("Int64")
else:
    st.sidebar.info("`world_records.csv` not found. WR sections will be hidden.")

# ---------------------------
# URL / Navigation helpers (ONLY st.query_params)
# ---------------------------
def back_to_list(*remove_keys: str):
    curr = dict(st.query_params)
    for k in remove_keys:
        curr.pop(k, None)
    st.query_params.clear()
    if curr:
        st.query_params.update(curr)
    st.rerun()

# ---------------------------
# Read query params (ONLY st.query_params)
# ---------------------------
qp = st.query_params
athlete_param = qp.get("athlete", None)
rep_param = qp.get("rep", None)

# ---------------------------
# REPRESENTATIVE PROFILE VIEW
# ---------------------------
if rep_param:
    with st.container():
        cols_nav = st.columns([1, 8, 1])
        with cols_nav[0]:
            with st.container():
                st.markdown('<div class="top-left-actions">', unsafe_allow_html=True)
                if st.button("← Back to list", key="back_from_rep_top"):
                    back_to_list("rep")
                st.markdown("[Open full list](/)")
                st.markdown("</div>", unsafe_allow_html=True)

    rep_name = unquote(rep_param)
    st.title(rep_name)

    REP_INFO_COLS = [
        "Representative Name",
        "Representative Email",
        "Representative Phone",
        "Representative Mobile",
        "Representative Website",
        "Representative Country",
        "Representative Country Code",
    ]
    avail_cols = [c for c in REP_INFO_COLS if c in combined.columns]

    if not avail_cols:
        st.warning("No representative details available in the current dataset.")
    else:
        rep_rows = combined[
            (combined.get("Representative Name", pd.Series(dtype=str)) == rep_name)
        ].copy()

        if rep_rows.empty:
            st.warning("No representative details found for this name.")
        else:
            rep_info = rep_rows[avail_cols].drop_duplicates().head(1)
            st.subheader("Details")
            st.dataframe(rep_info, use_container_width=True, hide_index=True)

            if "Athlete" in rep_rows.columns:
                athletes_list = rep_rows[["Athlete"]].drop_duplicates().sort_values("Athlete")
                athletes_list = athletes_list.assign(
                    Athlete=athletes_list["Athlete"].apply(
                        lambda a: f'<a href="/?athlete={quote(str(a))}">{a}</a>'
                    )
                )
                st.subheader("Athletes Represented (in this list)")
                st.markdown(athletes_list.to_html(index=False, escape=False), unsafe_allow_html=True)
    st.stop()

# ---------------------------
# ATHLETE PROFILE VIEW
# ---------------------------
if athlete_param:
    athlete_name = unquote(athlete_param)

    with st.container():
        cols_nav = st.columns([1, 8, 1])
        with cols_nav[0]:
            with st.container():
                st.markdown('<div class="top-left-actions">', unsafe_allow_html=True)
                if st.button("← Back to list", key="back_from_athlete_top"):
                    back_to_list("athlete")
                st.markdown("[Open full list](/)")
                st.markdown("</div>", unsafe_allow_html=True)

    st.title(athlete_name)

    # ---- DOB + Age + Instagram box at top ----
    profile_row = combined.loc[combined["Athlete"] == athlete_name].head(1)
    dob_val = None
    age_val = None
    ig_url = None
    if not profile_row.empty:
        dob_val = profile_row["DOB"].iloc[0] if "DOB" in profile_row.columns else None
        age_val = profile_row["Age"].iloc[0] if "Age" in profile_row.columns else None
        ig_url = profile_row["Instagram URL"].iloc[0] if "Instagram URL" in profile_row.columns else None

    info_cols = st.columns(3)
    with info_cols[0]:
        st.metric("Birthday", value=str(dob_val) if pd.notna(dob_val) else "—")
    with info_cols[1]:
        st.metric("Age (today)", value=str(int(age_val)) if pd.notna(age_val) else "—")
    with info_cols[2]:
        st.markdown("**Instagram**")
        if pd.notna(ig_url) and str(ig_url).strip():
            st.link_button("Open", url=str(ig_url))
        else:
            st.link_button("Open", url="https://www.instagram.com/", disabled=True)

    # -------------- Shared helpers for profile computations --------------
    def _age_on(dob_date, ref_date):
        if pd.isna(dob_date) or ref_date is None:
            return pd.NA
        try:
            dob_dt = pd.Timestamp(dob_date).date()
            rd = pd.Timestamp(ref_date).date()
            years = rd.year - dob_dt.year - ((rd.month, rd.day) < (dob_dt.month, dob_dt.day))
            return int(years)
        except Exception:
            return pd.NA

    def _event_date_from_row(row):
        # Use Date if present; else fallback to mid-year
        y = row.get("Year", pd.NA)
        if "Date" in row and pd.notna(row["Date"]):
            return pd.Timestamp(row["Date"]).date()
        if pd.notna(y):
            try:
                return date(int(y), 7, 15)
            except Exception:
                return None
        return None

    def _pick_earliest(rows: pd.DataFrame):
        if rows.empty:
            return None
        tmp = rows.copy()
        if "Date" in tmp.columns:
            tmp["__date"] = pd.to_datetime(tmp["Date"], errors="coerce")
        else:
            tmp["__date"] = pd.NaT
        tmp = tmp.sort_values(
            by=["Year", "__date", "Mark"],
            ascending=[True, True, True],
            na_position="last"
        )
        return tmp.head(1).iloc[0]

    # Normalize discipline for the athlete's race history
    _hist_src = race_df.copy() if race_df is not None else df.copy()
    _hist_src.columns = _hist_src.columns.str.strip()
    _hist = _hist_src[_hist_src.get("Athlete", "").astype(str) == athlete_name].copy()

    if "Year" in _hist.columns:
        _hist["Year"] = pd.to_numeric(_hist["Year"], errors="coerce").astype("Int64")
    if "Mark" in _hist.columns:
        _hist["Mark"] = pd.to_numeric(_hist["Mark"], errors="coerce")
    if "Date" in _hist.columns:
        _hist["Date"] = pd.to_datetime(_hist["Date"], errors="coerce")

    _hist["disc_norm"] = _hist.get("Discipline", pd.Series(index=_hist.index, dtype=object)).apply(normalize_event)
    _dob = profile_row["DOB"].iloc[0] if (not profile_row.empty and "DOB" in profile_row.columns) else None

    # ===================== Milestones & Olympic 100m =====================
    _hund = _hist[_hist["disc_norm"] == "100m"].dropna(subset=["Mark"])

    # First Notable 100m (earliest we have)
    _first_notable_row = _pick_earliest(_hund)
    if _first_notable_row is not None:
        fn_time = _first_notable_row["Mark"]
        fn_year = int(_first_notable_row["Year"]) if pd.notna(_first_notable_row["Year"]) else pd.NA
        fn_date = _event_date_from_row(_first_notable_row)
        fn_age  = _age_on(_dob, fn_date)
    else:
        fn_time = fn_year = fn_age = pd.NA

    # First Sub 10 (<10.00s)
    _sub10 = _hund[_hund["Mark"] < 10.0]
    _first_sub10_row = _pick_earliest(_sub10)
    if _first_sub10_row is not None:
        fs_time = _first_sub10_row["Mark"]
        fs_year = int(_first_sub10_row["Year"]) if pd.notna(_first_sub10_row["Year"]) else pd.NA
        fs_date = _event_date_from_row(_first_sub10_row)
        fs_age  = _age_on(_dob, fs_date)
    else:
        fs_time = fs_year = fs_age = pd.NA

    # PBs from pb_agg
    _pb_row = pb_agg[pb_agg["Athlete"] == athlete_name] if "Athlete" in pb_agg.columns else pd.DataFrame()
    def _pb_val(ev):
        if _pb_row.empty or ev not in _pb_row.columns:
            return (pd.NA, pd.NA, pd.NA)
        t = pd.to_numeric(_pb_row[ev].iloc[0], errors="coerce")
        y = _pb_row.get(f"{ev} Year", pd.Series([pd.NA])).iloc[0]
        ref_d = date(int(y), 7, 15) if pd.notna(y) else None
        a = _age_on(_dob, ref_d)
        return (t, y, a)

    pb100_t, pb100_y, pb100_a = _pb_val("100m")
    pb200_t, pb200_y, pb200_a = _pb_val("200m")
    pb400_t, pb400_y, pb400_a = _pb_val("400m")

    # Olympics 100m best (SHORT LABELS)
    olympic_cols = [
        (2024, "2024 Paris Olympics"),
        (2021, "2021 Tokyo Olympics"),
        (2016, "2016 Rio Olympics"),
        (2012, "2012 London Olympics"),
    ]

    def _olympic_best(year):
        if _hund.empty:
            return (pd.NA, pd.NA, pd.NA)
        cand = _hund[_hund["Year"] == year].copy()
        comp_col = cand.get("Competition")
        if comp_col is not None:
            olympic_mask = comp_col.astype(str).str.contains("Olympic", case=False, na=False)
            cand_oly = cand[olympic_mask]
            if not cand_oly.empty:
                cand = cand_oly
        if cand.empty:
            return (pd.NA, year, pd.NA)
        best = cand.sort_values(["Mark", "Date"], ascending=[True, True], na_position="last").head(1).iloc[0]
        t = best["Mark"]
        d = _event_date_from_row(best)
        a = _age_on(_dob, d)
        return (t, year, a)

    cols_m = [
        "First Notable 100m",
        "First Sub 10",
        "100m PB",
        "200m PB",
        "400m PB",
    ] + [label for _, label in olympic_cols]

    data_time = []
    data_year = []
    data_age  = []

    data_time.extend([fn_time, fs_time, pb100_t, pb200_t, pb400_t])
    data_year.extend([fn_year, fs_year, pb100_y, pb200_y, pb400_y])
    data_age.extend([fn_age,  fs_age,  pb100_a, pb200_a, pb400_a])

    for yr, _label in olympic_cols:
        t, y, a = _olympic_best(yr)
        data_time.append(t)
        data_year.append(y)
        data_age.append(a)

    milestones_df = pd.DataFrame(
        {c: [data_time[i], data_year[i], data_age[i]] for i, c in enumerate(cols_m)},
        index=["Time", "Year", "Age"]
    )

    def _fmt_float(x):
        try:
            return None if pd.isna(x) else round(float(x), 2)
        except Exception:
            return x

    milestones_df.loc["Time"] = milestones_df.loc["Time"].apply(_fmt_float)
    milestones_df.loc["Year"] = pd.to_numeric(milestones_df.loc["Year"], errors="coerce").astype("Int64")
    milestones_df.loc["Age"]  = pd.to_numeric(milestones_df.loc["Age"], errors="coerce").astype("Int64")

    st.subheader("Milestones & Olympic 100m")
    st.dataframe(milestones_df, use_container_width=True, hide_index=False)
    st.caption(
        "• *First Notable 100m* = earliest recorded 100m result in your dataset. "
        "• *First Sub 10* = first 100m < 10.00s. "
        "• Olympic columns show the athlete’s **best 100m** at each Games (if present)."
    )

    # ===================== Career 100m Summary (one row) =====================
    if not _hund.empty:
        _best_row = _hund.sort_values(["Mark", "Date"], ascending=[True, True], na_position="last").head(1).iloc[0]
        best100_time = float(_best_row["Mark"])
        best100_year = int(_best_row["Year"]) if pd.notna(_best_row["Year"]) else pd.NA
        best100_date = _event_date_from_row(_best_row)
        best100_age  = _age_on(_dob, best100_date)
    else:
        best100_time = best100_year = best100_age = pd.NA

    years_left_to_35 = pd.NA
    if pd.notna(age_val):
        try:
            years_left_to_35 = max(0, 35 - int(age_val))
        except Exception:
            years_left_to_35 = pd.NA

    _sub10 = _hund[_hund["Mark"] < 10.0]
    sub10_years = int(_sub10["Year"].dropna().nunique()) if not _sub10.empty else 0
    sub10_total = int(len(_sub10)) if not _sub10.empty else 0

    pb_first_year_recorded = pd.NA
    if not _hund.empty:
        try:
            pb_first_year_recorded = int(_hund["Year"].dropna().min())
        except Exception:
            pb_first_year_recorded = pd.NA

    pb18_time = pd.NA
    if not _hund.empty and pd.notna(_dob):
        _hund_age = _hund.copy()
        _hund_age["__ev_date"] = _hund_age.apply(_event_date_from_row, axis=1)
        _hund_age["__age"] = _hund_age["__ev_date"].apply(lambda d: _age_on(_dob, d))
        _at18 = _hund_age[pd.to_numeric(_hund_age["__age"], errors="coerce") <= 18]
        if not _at18.empty:
            pb18_time = float(_at18.sort_values(["Mark", "__ev_date"], ascending=[True, True]).iloc[0]["Mark"])

    pb_now_time = float(pb100_t) if pd.notna(pb100_t) else (float(best100_time) if pd.notna(best100_time) else pd.NA)
    pb_now_year = int(pb100_y) if pd.notna(pb100_y) else (int(best100_year) if pd.notna(best100_year) else pd.NA)

    total_pct_improvement = pd.NA
    if pd.notna(fn_time) and pd.notna(pb_now_time) and fn_time > 0:
        total_pct_improvement = round(((float(fn_time) - float(pb_now_time)) / float(fn_time)) * 100, 2)

    since18_pct_improvement = pd.NA
    if pd.notna(pb18_time) and pd.notna(pb_now_time) and pb18_time > 0:
        since18_pct_improvement = round(((float(pb18_time) - float(pb_now_time)) / float(pb18_time)) * 100, 2)

    career_summary = pd.DataFrame([{
        "Best 100m Time":               round(best100_time, 2) if pd.notna(best100_time) else None,
        "Best 100m Year":               best100_year,
        "Best 100m Age":                best100_age,
        "Years Left to 35":             years_left_to_35,
        "Years with Sub-10":            sub10_years,
        "Total Sub-10 Performances":    sub10_total,
        "PB First Year Recorded":       pb_first_year_recorded,
        "PB at 18":                     round(pb18_time, 2) if pd.notna(pb18_time) else None,
        "PB Now":                       round(pb_now_time, 2) if pd.notna(pb_now_time) else None,
        "PB Now Year":                  pb_now_year,
        "Total % Improvement":          total_pct_improvement,
        "% Improvement (Since 18)":     since18_pct_improvement,
    }])

    st.subheader("Career 100m Summary")
    st.dataframe(
        career_summary,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Best 100m Time": st.column_config.NumberColumn("Best 100m Time", format="%.2f"),
            "PB at 18": st.column_config.NumberColumn("PB at 18", format="%.2f"),
            "PB Now": st.column_config.NumberColumn("PB Now", format="%.2f"),
            "Total % Improvement": st.column_config.NumberColumn("Total % Improvement", format="%.2f"),
            "% Improvement (Since 18)": st.column_config.NumberColumn("% Improvement (Since 18)", format="%.2f"),
        }
    )
    st.caption(
        "“PB at 18” is the best recorded 100m when age ≤ 18. Improvement metrics compare times (lower is better)."
    )

    # ===================== 100m Times Over Time (Yearly-best) =====================
    st.subheader("100m Times Over Time")
    if not _hund.empty and {"Year", "Mark"}.issubset(_hund.columns):
        hund_yearly = (
            _hund.dropna(subset=["Year", "Mark"])
                 .groupby("Year", as_index=False)["Mark"].min()
        )
        if hund_yearly.empty:
            st.info("No valid 100m rows to plot.")
        else:
            hund_yearly["Year"] = hund_yearly["Year"].astype(int)
            hund_yearly["EventDate"] = hund_yearly["Year"].apply(lambda y: date(int(y), 7, 15))
            hund_yearly["Age"] = hund_yearly["EventDate"].apply(lambda d: _age_on(_dob, d))

            tooltips = [
                alt.Tooltip("Year:Q"),
                alt.Tooltip("Age:Q", title="Age"),
                alt.Tooltip("Mark:Q", title="Best 100m (s)", format=".2f"),
            ]

            x_min, x_max = hund_yearly["Year"].min(), hund_yearly["Year"].max()

            base = alt.Chart(hund_yearly).encode(
                x=alt.X(
                    "Year:Q",
                    scale=alt.Scale(domain=[int(x_min), int(x_max)]),
                    axis=alt.Axis(title="Year", tickMinStep=1, format="d")
                ),
                y=alt.Y("Mark:Q", axis=alt.Axis(title="Best 100m time (s)")),
                tooltip=tooltips,
            )
            pts = base.mark_point(size=150, filled=True, color="steelblue")
            if hund_yearly["Year"].nunique() >= 2:
                trend = base.transform_regression("Year", "Mark").mark_line(size=3, color="red")
                chart = (pts + trend).properties(height=350)
            else:
                chart = pts.properties(height=350)

            st.altair_chart(chart, use_container_width=True)
            st.caption("Each point = athlete’s best 100m time in that year. Trendline shown if 2+ years are available.")
    else:
        st.info("No 100m race data available to plot for this athlete.")

    # ===================== Race history (table) =====================
    st.subheader("Race History")
    src = race_df.copy() if race_df is not None else df.copy()
    src.columns = src.columns.str.strip()

    if "Athlete" not in src.columns:
        st.error("The data source does not include an 'Athlete' column.")
        st.stop()

    hist_all = src[src["Athlete"] == athlete_name].copy()

    if "Year" in hist_all.columns:
        hist_all["Year"] = pd.to_numeric(hist_all["Year"], errors="coerce").astype("Int64")
    if "Mark" in hist_all.columns:
        hist_all["Mark"] = pd.to_numeric(hist_all["Mark"], errors="coerce")

    year_opts = []
    if "Year" in hist_all.columns:
        year_opts = sorted([int(y) for y in hist_all["Year"].dropna().unique().tolist()])
    disc_opts = []
    if "Discipline" in hist_all.columns:
        disc_opts = sorted([str(d) for d in hist_all["Discipline"].dropna().astype(str).unique().tolist()])

    with st.container():
        c1, c2, _ = st.columns([2, 2, 3])
        with c1:
            years_sel = st.multiselect("Filter by Year", options=year_opts, default=[])
        with c2:
            discs_sel = st.multiselect("Filter by Discipline", options=disc_opts, default=[])

    hist = hist_all.copy()
    if years_sel and "Year" in hist.columns:
        hist = hist[hist["Year"].isin(years_sel)]
    if discs_sel and "Discipline" in hist.columns:
        hist = hist[hist["Discipline"].astype(str).isin(discs_sel)]

    if "Year" in hist.columns and hist["Year"].notna().any():
        sort_cols = ["Year"]
        sort_asc = [False]
        if "Mark" in hist.columns:
            sort_cols.append("Mark")
            sort_asc.append(True)
        hist = hist.sort_values(sort_cols, ascending=sort_asc)
    elif "Mark" in hist.columns:
        hist = hist.sort_values(["Mark"], ascending=True)

    selected_cols = ["Discipline", "Year", "Mark", "Wind", "Place", "Competition", "Venue", "Date"]
    table_cols = [c for c in selected_cols if c in hist.columns]

    col_config = {}
    for col in table_cols:
        if pd.api.types.is_numeric_dtype(hist[col]):
            if pd.api.types.is_integer_dtype(hist[col]):
                col_config[col] = st.column_config.NumberColumn(col, width="small", step=1)
            else:
                if col == "Mark":
                    col_config[col] = st.column_config.NumberColumn(col, width="small", format="%.2f", step=0.01)
                else:
                    col_config[col] = st.column_config.NumberColumn(col, width="small")

    st.write(f"**Races found:** {len(hist)}")
    st.dataframe(hist[table_cols], use_container_width=True, hide_index=True, column_config=col_config)

    # ===================== Per-year stats + WR snippet =====================
    if {"Year", "Mark", "Discipline"}.issubset(hist_all.columns):
        st.markdown("---")
        st.subheader("Per-Year Event Stats")

        apply_filters_to_stats = st.checkbox(
            "Apply current filters (Year/Discipline) to stats",
            value=False,
            help="Uncheck to compute stats from all of this athlete’s races."
        )

        stats_source = hist.copy() if apply_filters_to_stats else hist_all.copy()

        if not stats_source.empty:
            years_sorted = []
            if "Year" in stats_source.columns:
                years_sorted = sorted([int(y) for y in stats_source["Year"].dropna().unique()], reverse=True)

            ev_list = []
            if "Discipline" in stats_source.columns:
                ev_list = sorted([str(d) for d in stats_source["Discipline"].dropna().astype(str).unique()])

            for event in ev_list:
                ev_data = stats_source[stats_source["Discipline"] == event].copy()
                if ev_data.empty or "Mark" not in ev_data.columns:
                    continue

                stats = pd.DataFrame(
                    index=["Best Time/Year", "Avg Time/Year", "Worst Time/Year", "Standard Deviation"]
                )

                for yr in years_sorted:
                    year_rows = ev_data[ev_data["Year"] == yr]
                    marks = year_rows["Mark"].dropna() if "Mark" in year_rows.columns else pd.Series(dtype=float)
                    if not marks.empty:
                        stats[yr] = [
                            marks.min(),
                            marks.mean(),
                            marks.max(),
                            marks.std(ddof=0)
                        ]
                    else:
                        stats[yr] = [pd.NA, pd.NA, pd.NA, pd.NA]

                stats = stats.astype(float, errors="ignore").round(2)

                st.markdown(f"**{event} — Best/Avg/Worst/Std Dev by Year**")
                st.dataframe(stats, use_container_width=True)

                if wr_df is not None and "Discipline" in wr_df.columns:
                    wr_match = wr_df[wr_df["Discipline"] == event].copy()
                    if not wr_match.empty:
                        wr_disp = wr_match.copy()
                        show_cols = ["Athlete", "World Record Time", "Year", "Competition", "Venue", "Wind"]
                        wr_disp = wr_disp[[c for c in show_cols if c in wr_disp.columns]].head(1)
                        st.caption("World Record")
                        st.dataframe(
                            wr_disp,
                            use_container_width=True,
                            hide_index=True,
                            column_config={
                                "Athlete": st.column_config.TextColumn("Athlete", width="medium"),
                                "World Record Time": st.column_config.NumberColumn("World Record Time", width="small", format="%.2f"),
                                "Year": st.column_config.NumberColumn("Year", width="small", step=1),
                                "Competition": st.column_config.TextColumn("Competition", width="medium"),
                                "Venue": st.column_config.TextColumn("Venue", width="small"),
                                "Wind": st.column_config.TextColumn("Wind", width="small"),
                            }
                        )
                    else:
                        st.caption("World Record: not available in world_records.csv for this event.")
                else:
                    st.caption("World Record: world_records.csv not loaded.")

    # End of athlete page
    st.stop()

# ---------------------------
# MAIN LIST VIEW
# ---------------------------

st.sidebar.header("Multi-Event PB Filters (AND)")

# Athlete search
st.sidebar.markdown("### Athlete")
athlete_query_raw = st.sidebar.text_input(
    "Search athlete", value="", placeholder="e.g., noah ly", key="athlete_search"
).strip()

# PB cutoff filters
st.sidebar.markdown("### Personal Best Cutoffs")
st.sidebar.write("Enter a cutoff (seconds) to filter; leave blank to ignore that event.")
def parse_float_or_none(s: str):
    s = s.strip()
    if s == "":
        return None
    try:
        return float(s)
    except ValueError:
        return None

cut_inputs = {
    "100m": st.sidebar.text_input("100m PB cutoff (s)", value=""),
    "200m": st.sidebar.text_input("200m PB cutoff (s)", value=""),
    "400m": st.sidebar.text_input("400m PB cutoff (s)", value=""),
}
cuts = {k: parse_float_or_none(v) for k, v in cut_inputs.items()}

# Age filters
st.sidebar.markdown("### Age")
include_no_dob = st.sidebar.checkbox("Include athletes without DOB", value=True)
age_col = pd.to_numeric(combined["Age"], errors="coerce")
age_min_available = int(age_col.min()) if age_col.notna().any() else 15
age_max_available = int(age_col.max()) if age_col.notna().any() else 50
age_range = st.sidebar.slider(
    "Age range (applies only to athletes with DOB)",
    min_value=age_min_available,
    max_value=age_max_available,
    value=(age_min_available, age_max_available),
    step=1,
    help="Calculated from DOB as of Aug 15, 2025"
)

# Instagram followers
st.sidebar.markdown("### Instagram Followers")
ig_followers_col = pd.to_numeric(combined.get("Instagram Followers", pd.Series(dtype=float)), errors="coerce")
ig_data_min = int(ig_followers_col.min()) if ig_followers_col.notna().any() else 0
ig_data_max = int(ig_followers_col.max()) if ig_followers_col.notna().any() else 0

ig_min_input = st.sidebar.number_input(
    "Min followers", min_value=0, max_value=max(ig_data_max, 0),
    value=max(0, ig_data_min), step=1
)
ig_max_input = st.sidebar.number_input(
    "Max followers", min_value=ig_min_input, max_value=max(ig_data_max, ig_min_input),
    value=max(ig_data_max, ig_min_input), step=1
)

# Olympians
st.sidebar.markdown("### Other")
only_olympians = st.sidebar.checkbox(
    "Only show Olympians",
    value=False,
    help="Filters to athletes with Olympics_Participation = 'Yes' in test_top877.csv"
)

# --- Build mask & caption ---
mask = pd.Series(True, index=combined.index)
labels = []

# Athlete name filter
if athlete_query_raw:
    terms = [t for t in re.split(r"[,\s]+", athlete_query_raw) if t]
    name_series = combined["Athlete"].astype(str)
    for t in terms:
        mask &= name_series.str.contains(re.escape(t), case=False, na=False)
    labels.append(f'Name contains "{athlete_query_raw}"')

# PB cutoffs
for ev in ["100m", "200m", "400m"]:
    val = cuts[ev]
    if val is not None and ((ev in existing_events) or (ev in combined.columns)):
        mask &= (pd.to_numeric(combined.get(ev), errors="coerce") < val)
        labels.append(f"{ev} < {val:.2f}s")

# Age filter (applies only to valid DOB)
age_low, age_high = age_range
if include_no_dob:
    age_ok = ((age_col >= age_low) & (age_col <= age_high)) | age_col.isna()
else:
    age_ok = ((age_col >= age_low) & (age_col <= age_high)) & age_col.notna()
mask &= age_ok
labels.append(f"Age {age_low}–{age_high}" + (" (+no DOB)" if include_no_dob else ""))

# Instagram followers — ACTIVE means user narrowed the dataset span
ig_filter_active = (ig_followers_col.notna().any()) and (
    ig_min_input > ig_data_min or ig_max_input < ig_data_max
)
if ig_filter_active:
    # require an actual account (Instagram URL present & non-empty)
    has_ig = combined.get("Instagram URL", pd.Series(index=combined.index, dtype=object)).astype(str).str.strip().ne("")
    in_range = (ig_followers_col >= ig_min_input) & (ig_followers_col <= ig_max_input)
    mask &= has_ig & in_range
    labels.append(f"IG followers {ig_min_input}–{ig_max_input} (accounts only)")
else:
    labels.append(f"IG followers {ig_min_input}–{ig_max_input}")

# Olympians
if only_olympians and "Olympics_Participation" in combined.columns:
    mask &= (combined["Olympics_Participation"].fillna("No") == "Yes")
    labels.append("Olympians only")

criteria_text = " AND ".join(labels) if labels else "No event filters applied"

# --- Final table (include Rep + IG columns in main table) ---
desired_events_order = ["100m", "200m", "400m"]
cols = ["Athlete", "Nation"]

# PBs
for e in desired_events_order:
    if (e in pb_agg.columns) or (e in combined.columns):
        cols.insert(2 if e == "100m" else len(cols), e)

# Instagram + Representative columns
for add_col in ["Instagram Followers", "Instagram URL", "Representative Name"]:
    if add_col in combined.columns and add_col not in cols:
        cols.append(add_col)

result = combined.loc[mask, [c for c in cols if c in combined.columns]].copy()

# Rep Profile link column only when name present
if "Representative Name" in result.columns:
    def _rep_link(name):
        if pd.isna(name) or str(name).strip() == "" or str(name).lower() == "none":
            return None   # no link if no rep name
        return f"/?rep={quote(str(name))}"
    result["Rep Profile"] = result["Representative Name"].apply(_rep_link)

# Rename PB columns for display
rename_map = {"100m": "100m PB", "200m": "200m PB", "400m": "400m PB"}
result = result.rename(columns={k: v for k, v in rename_map.items() if k in result.columns})

# Numeric formatting
for e in desired_events_order:
    disp = f"{e} PB"
    if disp in result.columns:
        result[disp] = pd.to_numeric(result[disp], errors="coerce").round(2)

if "Instagram Followers" in result.columns:
    result["Instagram Followers"] = pd.to_numeric(result["Instagram Followers"], errors="coerce").astype("Int64")

# Athlete Profile link
result.insert(1, "Profile", result["Athlete"].apply(lambda a: f"/?athlete={quote(str(a))}"))

# Column config (guard per-existing column)
col_config = {
    "Athlete": st.column_config.TextColumn("Athlete", width="medium"),
    "Profile": st.column_config.LinkColumn("Profile", display_text="View", width="small"),
    "Nation": st.column_config.TextColumn("Nation", width="small"),
}
for e in desired_events_order:
    display_name = f"{e} PB"
    if display_name in result.columns:
        col_config[display_name] = st.column_config.NumberColumn(display_name, width="small", format="%.2f", step=0.01)

# IG columns in main table
if "Instagram Followers" in result.columns:
    col_config["Instagram Followers"] = st.column_config.NumberColumn("Instagram Followers", width="small", step=1)
if "Instagram URL" in result.columns:
    col_config["Instagram URL"] = st.column_config.LinkColumn("Instagram", display_text="Open", width="small")

# Rep columns in main table
if "Representative Name" in result.columns:
    col_config["Representative Name"] = st.column_config.TextColumn("Representative Name", width="medium")
if "Rep Profile" in result.columns:
    col_config["Rep Profile"] = st.column_config.LinkColumn("Rep Profile", display_text="View", width="small")

# --- Display main table ---
st.subheader("Top 500 Athletes in the 100m Sprint in 2025")
st.caption(criteria_text)
st.write(f"**Number of athletes found:** {len(result)}")
st.dataframe(result, use_container_width=True, hide_index=True, column_config=col_config)

# ===================== MAIN PAGE: Career 100m Summary for all filtered athletes =====================
st.markdown("---")
st.subheader("Career 100m Summary (All Filtered Athletes)")

# Prep race data for 100m summaries
hist_src_all = (race_df.copy() if race_df is not None else df.copy())
hist_src_all.columns = hist_src_all.columns.str.strip()
if "Date" in hist_src_all.columns:
    hist_src_all["Date"] = pd.to_datetime(hist_src_all["Date"], errors="coerce")
if "Year" in hist_src_all.columns:
    hist_src_all["Year"] = pd.to_numeric(hist_src_all["Year"], errors="coerce").astype("Int64")
if "Mark" in hist_src_all.columns:
    hist_src_all["Mark"] = pd.to_numeric(hist_src_all["Mark"], errors="coerce")
hist_src_all["disc_norm"] = hist_src_all.get("Discipline", pd.Series(index=hist_src_all.index, dtype=object)).apply(normalize_event)

hund_all = hist_src_all[hist_src_all["disc_norm"] == "100m"].dropna(subset=["Athlete", "Mark"]).copy()

# Helper maps
dob_map = combined.set_index("Athlete")["DOB"].to_dict() if "DOB" in combined.columns else {}
age_today_map = combined.set_index("Athlete")["Age"].to_dict() if "Age" in combined.columns else {}
pb_map = {}
pb_year_map = {}
if not pb_agg.empty:
    if "100m" in pb_agg.columns:
        pb_map = pb_agg.set_index("Athlete")["100m"].to_dict()
    if "100m Year" in pb_agg.columns:
        pb_year_map = pb_agg.set_index("Athlete")["100m Year"].to_dict()

def _event_date_from_row_fast(row):
    if "Date" in row and pd.notna(row["Date"]):
        return pd.Timestamp(row["Date"]).date()
    y = row.get("Year", pd.NA)
    if pd.notna(y):
        try:
            return date(int(y), 7, 15)
        except Exception:
            return None
    return None

def _age_on_fast(dob_date, ref_date):
    if pd.isna(dob_date) or ref_date is None:
        return pd.NA
    try:
        dob_dt = pd.Timestamp(dob_date).date()
        rd = pd.Timestamp(ref_date).date()
        return int(rd.year - dob_dt.year - ((rd.month, rd.day) < (dob_dt.month, dob_dt.day)))
    except Exception:
        return pd.NA

def compute_summary_for_ath(ath):
    sub = hund_all[hund_all["Athlete"] == ath]
    dob = dob_map.get(ath, pd.NA)
    age_today = age_today_map.get(ath, pd.NA)

    if sub.empty:
        pb_now = pb_map.get(ath, pd.NA)
        pb_now_year = pb_year_map.get(ath, pd.NA)
        years_left_35 = (max(0, 35 - int(age_today)) if pd.notna(age_today) else pd.NA)
        return {
            "Athlete": ath,
            "Best 100m Time": pd.NA,
            "Best 100m Year": pd.NA,
            "Best 100m Age": pd.NA,
            "Years Left to 35": years_left_35,
            "Years with Sub-10": 0,
            "Total Sub-10 Performances": 0,
            "PB First Year Recorded": pd.NA,
            "PB at 18": pd.NA,
            "PB Now": (round(float(pb_now), 2) if pd.notna(pb_now) else pd.NA),
            "PB Now Year": (int(pb_now_year) if pd.notna(pb_now_year) else pd.NA),
            "Total % Improvement": pd.NA,
            "% Improvement (Since 18)": pd.NA,
        }

    sub_sorted = sub.sort_values(["Mark", "Date"], ascending=[True, True], na_position="last")
    best_row = sub_sorted.head(1).iloc[0]
    best_time = float(best_row["Mark"])
    best_year = int(best_row["Year"]) if pd.notna(best_row["Year"]) else pd.NA
    best_date = _event_date_from_row_fast(best_row)
    best_age = _age_on_fast(dob, best_date)

    sub10 = sub[sub["Mark"] < 10.0]
    yrs_with_sub10 = int(sub10["Year"].dropna().nunique()) if not sub10.empty else 0
    total_sub10 = int(len(sub10)) if not sub10.empty else 0

    try:
        first_year_recorded = int(sub["Year"].dropna().min())
    except Exception:
        first_year_recorded = pd.NA

    pb18 = pd.NA
    if pd.notna(dob):
        sub2 = sub.copy()
        sub2["__evdate"] = sub2.apply(_event_date_from_row_fast, axis=1)
        sub2["__age"] = sub2["__evdate"].apply(lambda d: _age_on_fast(dob, d))
        at18 = sub2[pd.to_numeric(sub2["__age"], errors="coerce") <= 18]
        if not at18.empty:
            pb18 = float(at18.sort_values(["Mark", "__evdate"], ascending=[True, True]).iloc[0]["Mark"])

    pb_now = pb_map.get(ath, pd.NA)
    pb_now_year = pb_year_map.get(ath, pd.NA)
    if pd.isna(pb_now):
        pb_now = best_time
        pb_now_year = best_year

    first_row = sub.sort_values(["Year", "Date", "Mark"], ascending=[True, True, True], na_position="last").head(1).iloc[0]
    first_time = float(first_row["Mark"]) if pd.notna(first_row["Mark"]) else pd.NA

    total_imp = pd.NA
    if pd.notna(first_time) and first_time > 0 and pd.notna(pb_now):
        total_imp = round(((float(first_time) - float(pb_now)) / float(first_time)) * 100, 2)

    since18_imp = pd.NA
    if pd.notna(pb18) and pb18 > 0 and pd.notna(pb_now):
        since18_imp = round(((float(pb18) - float(pb_now)) / float(pb18)) * 100, 2)

    years_left_35 = (max(0, 35 - int(age_today)) if pd.notna(age_today) else pd.NA)

    return {
        "Athlete": ath,
        "Best 100m Time": round(best_time, 2) if pd.notna(best_time) else pd.NA,
        "Best 100m Year": best_year,
        "Best 100m Age": best_age,
        "Years Left to 35": years_left_35,
        "Years with Sub-10": yrs_with_sub10,
        "Total Sub-10 Performances": total_sub10,
        "PB First Year Recorded": first_year_recorded,
        "PB at 18": (round(pb18, 2) if pd.notna(pb18) else pd.NA),
        "PB Now": (round(float(pb_now), 2) if pd.notna(pb_now) else pd.NA),
        "PB Now Year": (int(pb_now_year) if pd.notna(pb_now_year) else pd.NA),
        "Total % Improvement": total_imp,
        "% Improvement (Since 18)": since18_imp,
    }

filtered_athletes = result["Athlete"].tolist() if "Athlete" in result.columns else []
summary_rows = [compute_summary_for_ath(a) for a in filtered_athletes]
summary_df = pd.DataFrame(summary_rows)

if summary_df.empty:
    st.info("No athletes to summarize.")
else:
    # Column order
    summary_cols = [
        "Athlete",
        "Best 100m Time", "Best 100m Year", "Best 100m Age",
        "Years Left to 35",
        "Years with Sub-10", "Total Sub-10 Performances",
        "PB First Year Recorded",
        "PB at 18",
        "PB Now", "PB Now Year",
        "Total % Improvement", "% Improvement (Since 18)",
    ]
    summary_df = summary_df[[c for c in summary_cols if c in summary_df.columns]]

    summary_config = {
        "Athlete": st.column_config.TextColumn("Athlete", width="medium"),
        "Best 100m Time": st.column_config.NumberColumn("Best 100m Time", format="%.2f", width="small"),
        "PB at 18": st.column_config.NumberColumn("PB at 18", format="%.2f", width="small"),
        "PB Now": st.column_config.NumberColumn("PB Now", format="%.2f", width="small"),
        "Total % Improvement": st.column_config.NumberColumn("Total % Improvement", format="%.2f", width="small"),
        "% Improvement (Since 18)": st.column_config.NumberColumn("% Improvement (Since 18)", format="%.2f", width="small"),
    }

    st.dataframe(summary_df, use_container_width=True, hide_index=True, column_config=summary_config)

# ---- World Records (optional) ----
if wr_df is not None:
    st.markdown("---")
    st.subheader("World Records (Women)")

    wr_show_cols = ["Discipline", "Athlete", "World Record Time", "Competition", "Year"]
    wr_display = wr_df[[c for c in wr_show_cols if c in wr_df.columns]].copy()

    wr_config = {
        "Discipline": st.column_config.TextColumn("Discipline", width="medium"),
        "Athlete": st.column_config.TextColumn("Athlete", width="medium"),
        "World Record Time": st.column_config.NumberColumn("World Record Time", width="small", format="%.2f"),
        "Competition": st.column_config.TextColumn("Competition", width="medium"),
        "Year": st.column_config.NumberColumn("Year", width="small", step=1),
    }

    st.dataframe(
        wr_display,
        use_container_width=True,
        hide_index=True,
        column_config=wr_config
    )
else:
    st.info("Add a `world_records.csv` file to show World Records here and on athlete pages.")
