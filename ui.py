"""
Nutritional Engine - Interactive Explorer
Run: python -m streamlit run ui.py
"""

from __future__ import annotations
import json
import re
from datetime import datetime
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from nutritional_engine_filtered import compute_recommendation, apply_coffee_filter

# ─── Page ────────────────────────────────────────────────────────────────────

st.set_page_config(page_title="Nutritional Engine", layout="wide")
st.title("Nutritional Engine")

sb = st.sidebar

# ─── Profile discovery ────────────────────────────────────────────────────────

_DATA_DIR = Path(__file__).parent.parent / "profiles"
_PROFILES = sorted(_DATA_DIR.glob("*.json"))
_PROFILE_NAMES = ["Manual"] + [p.name for p in _PROFILES]


def _load_profile(path: Path) -> None:
    """Callback: read a profile JSON and push all values into session_state."""
    with open(path, encoding="utf-8") as f:
        profile = json.load(f)

    goals = profile.get("user_goals", {})
    st.session_state["g_mental"] = goals.get("mental_goal", False)
    st.session_state["g_stress"] = goals.get("stress_goal", False)
    st.session_state["g_sleep"]  = goals.get("sleep_goal",  False)
    st.session_state["g_sport"]  = goals.get("sport_goal",  False)
    st.session_state["g_weight"] = goals.get("weight_goal", False)

    ci = profile.get("daily_checkin", {})
    st.session_state["ci_fatigue"] = ci.get("fatigued", False)
    st.session_state["ci_stress"]  = ci.get("stressed", False)
    st.session_state["ci_notwell"] = ci.get("not_well", False)

    integrations = profile.get("user_integrations", {})
    st.session_state["wearable"] = integrations.get("wearable_connected", False)
    w = profile.get("wearable_data", {})
    st.session_state["sleep_h_key"]    = float(w.get("sleep_duration", 7.0))
    st.session_state["steps_key"]      = int(w.get("steps", 7000))
    st.session_state["stress_lvl_key"] = int(w.get("stress_lvl", 5))

    d = profile.get("user_dietary", {})
    st.session_state["d_lactose"]   = d.get("lactose",              False)
    st.session_state["d_vegan"]     = d.get("vegan",                False)
    st.session_state["d_lowcarb"]   = d.get("low_carb",             False)
    st.session_state["d_pregnant"]  = d.get("pregnant",             False)
    st.session_state["d_lactating"] = d.get("lactating",            False)
    st.session_state["d_caffeine"]  = d.get("caffeine_sensitivity", False)
    st.session_state["d_diabetes"]  = d.get("diabetes",             False)

    # Benefits — merge across all moment entries
    BEN_MAP = {"energy_boost": "Energy boost", "mental_focus": "Mental focus",
               "good_mood": "Good mood", "relaxation": "Relaxation"}
    merged_ben: dict = {}
    for b in profile.get("user_benefits", []):
        for k in BEN_MAP:
            if b.get(k):
                merged_ben[k] = True
    st.session_state["benefits"] = [v for k, v in BEN_MAP.items() if merged_ben.get(k)]

    # Lifestyle — merge all activity blocks
    LS_MAP = {"athlete": "Athlete", "endurance_sport": "Endurance sport",
              "strength_sport": "Strength sport", "active": "Active",
              "hiking": "Hiking", "reading": "Reading",
              "creative_activity": "Creative activity", "self_care": "Self-care",
              "indulgence": "Indulgence", "housework": "Housework",
              "casual_walk": "Casual walk", "gardening": "Gardening"}
    ls_blocks = profile.get("user_activity", {}).get("lifestyle", [])
    ls_merged: dict = {}
    for block in (ls_blocks if isinstance(ls_blocks, list) else [ls_blocks]):
        for k, v in block.items():
            if isinstance(v, bool) and v:
                ls_merged[k] = True
    st.session_state["lifestyle_tags"] = [v for k, v in LS_MAP.items() if ls_merged.get(k)]

    # Work day — merge all blocks
    WD_MAP = {"office_work": "Office work", "remote_work": "Remote work",
              "physical_work": "Physical work", "meetings": "Meetings",
              "outside_work": "Outside work", "studying": "Studying",
              "home_care": "Home care"}
    wd_blocks = profile.get("user_activity", {}).get("week_day_activity", [])
    wd_merged: dict = {}
    for block in (wd_blocks if isinstance(wd_blocks, list) else [wd_blocks]):
        for k, v in block.items():
            if isinstance(v, bool) and v:
                wd_merged[k] = True
    st.session_state["workday_tags"] = [v for k, v in WD_MAP.items() if wd_merged.get(k)]

    # Demographics
    user = profile.get("user", {})
    if "age" in user:
        st.session_state["age"] = int(user["age"])
    if user.get("gender", "") in ("", "female", "male", "other"):
        st.session_state["gender"] = user.get("gender", "")

    # Store display metadata
    st.session_state["_loaded_name"]        = user.get("name", path.stem)
    st.session_state["_loaded_file"]        = path.name
    st.session_state["_loaded_description"] = profile.get("description", "")


# ─── Beverages database ───────────────────────────────────────────────────────

_DB_PATH = Path(__file__).parent.parent / "data" / "beverages_database.json"
_DB_SKIP  = {"database_version", "database_last_modified_date", "database_last_modification_description"}


@st.cache_data
def _build_bev_options() -> list[tuple[str, str]]:
    with open(_DB_PATH, encoding="utf-8") as f:
        db = json.load(f)
    options = []
    for key, uuid in db.items():
        if key in _DB_SKIP:
            continue
        parts = key.split("-")
        if len(parts) < 7:
            continue
        *bev_parts, size, origin, milk, flavor, extra_shot, temp = parts
        tokens = [" ".join(bev_parts).title(), size]
        if origin:
            tokens.append(origin)
        if milk:
            tokens.append(milk)
        if flavor and flavor != "flavortypeno":
            tokens.append(flavor.capitalize())
        if extra_shot == "extrashotespressoyes":
            tokens.append("Extra Shot")
        tokens.append(temp.capitalize())
        options.append(("  ·  ".join(tokens), uuid))
    return sorted(options, key=lambda x: x[0])


_BEV_OPTIONS = _build_bev_options()
_BEV_LABELS  = ["— None —"] + [label for label, _ in _BEV_OPTIONS]
_BEV_ID_MAP  = {label: uid for label, uid in _BEV_OPTIONS}

# ─── Sidebar: coffee selection ───────────────────────────────────────────────

sb.header("Coffee Selection")
coffee_label = sb.selectbox("Select beverage", _BEV_LABELS, key="coffee_sel")
coffee_id    = _BEV_ID_MAP.get(coffee_label, "")

sb.divider()

# ─── Sidebar: profile selector ────────────────────────────────────────────────

sb.header("Profile")
profile_choice = sb.selectbox("Load a saved profile", _PROFILE_NAMES, key="profile_select")

if profile_choice != "Manual":
    selected_path = _DATA_DIR / profile_choice
    sb.button("Load profile", on_click=_load_profile, args=(selected_path,),
              use_container_width=True, type="primary")

sb.divider()

# ─── Context ─────────────────────────────────────────────────────────────────

sb.header("Context")
moment   = sb.selectbox("Moment",   ["morning", "afternoon", "evening"],      key="moment")
day_type = sb.selectbox("Day type", ["weekday", "weekend"],                   key="day_type")
season   = sb.selectbox("Season",   ["spring", "summer", "autumn", "winter"], key="season")

# ─── Goals ───────────────────────────────────────────────────────────────────

sb.divider()
sb.header("Goals")
mental_goal = sb.checkbox("Mental focus",        key="g_mental")
stress_goal = sb.checkbox("Stress management",   key="g_stress")
sleep_goal  = sb.checkbox("Better sleep",        key="g_sleep")
sport_goal  = sb.checkbox("Sport / performance", key="g_sport")
weight_goal = sb.checkbox("Weight management",   key="g_weight")

# ─── Daily check-in ───────────────────────────────────────────────────────────

sb.divider()
sb.header("Daily check-in")
fatigued = sb.checkbox("Feeling fatigued", key="ci_fatigue")
stressed = sb.checkbox("Feeling stressed", key="ci_stress")
not_well = sb.checkbox("Not feeling well", key="ci_notwell")

# ─── Benefits ────────────────────────────────────────────────────────────────

sb.divider()
sb.header(f"Benefits  ({moment})")
ben_sel = sb.multiselect(
    "What do you want from your coffee?",
    ["Energy boost", "Mental focus", "Good mood", "Relaxation"],
    key="benefits",
)
ben_energy = "Energy boost" in ben_sel
ben_focus  = "Mental focus" in ben_sel
ben_mood   = "Good mood"    in ben_sel
ben_relax  = "Relaxation"   in ben_sel

# ─── Wearable ────────────────────────────────────────────────────────────────

sb.divider()
sb.header("Wearable")
wearable_on = sb.checkbox("Connected", value=True, key="wearable")
sleep_h    = sb.slider("Sleep last night (h)", 3.0, 10.0, 7.0, 0.5, key="sleep_h_key",    disabled=not wearable_on)
steps      = sb.slider("Steps today",          0, 20000, 7000, 500,  key="steps_key",      disabled=not wearable_on)
stress_lvl = sb.slider("Stress level (1–10)",  1, 10, 5,             key="stress_lvl_key", disabled=not wearable_on)

# ─── Dietary & safety ────────────────────────────────────────────────────────

sb.divider()
sb.header("Dietary & safety")
lactose              = sb.checkbox("Lactose intolerant",   key="d_lactose")
vegan                = sb.checkbox("Vegan",                key="d_vegan")
low_carb             = sb.checkbox("Low carb",             key="d_lowcarb")
pregnant             = sb.checkbox("Pregnant",             key="d_pregnant")
lactating            = sb.checkbox("Lactating",            key="d_lactating")
caffeine_sensitivity = sb.checkbox("Caffeine sensitivity", key="d_caffeine")
diabetes             = sb.checkbox("Diabetes",             key="d_diabetes")

# ─── Lifestyle ───────────────────────────────────────────────────────────────

sb.divider()
with sb.expander("Lifestyle"):
    ls_sel = st.multiselect(
        "Active lifestyle tags",
        ["Athlete", "Endurance sport", "Strength sport", "Active", "Hiking",
         "Reading", "Creative activity", "Self-care", "Indulgence",
         "Housework", "Casual walk", "Gardening"],
        key="lifestyle_tags",
    )

athlete         = "Athlete"           in ls_sel
endurance_sport = "Endurance sport"   in ls_sel
strength_sport  = "Strength sport"    in ls_sel
active          = "Active"            in ls_sel
hiking          = "Hiking"            in ls_sel
reading         = "Reading"           in ls_sel
creative        = "Creative activity" in ls_sel
self_care       = "Self-care"         in ls_sel
indulgence      = "Indulgence"        in ls_sel
housework       = "Housework"         in ls_sel
casual_walk     = "Casual walk"       in ls_sel
gardening       = "Gardening"         in ls_sel

# ─── Work day ────────────────────────────────────────────────────────────────

with sb.expander("Work day"):
    wd_sel = st.multiselect(
        "Active work-day tags",
        ["Office work", "Remote work", "Physical work",
         "Meetings", "Outside work", "Studying", "Home care"],
        key="workday_tags",
    )

office_work   = "Office work"   in wd_sel
remote_work   = "Remote work"   in wd_sel
physical_work = "Physical work" in wd_sel
meetings      = "Meetings"      in wd_sel
outside_work  = "Outside work"  in wd_sel
studying      = "Studying"      in wd_sel
home_care     = "Home care"     in wd_sel

# ─── Demographics ────────────────────────────────────────────────────────────

sb.divider()
sb.header("Demographics")
age    = sb.slider("Age", 10, 85, 30, key="age")
gender = sb.selectbox("Gender", ["", "female", "male", "other"], key="gender")



# ─── Build engine inputs ─────────────────────────────────────────────────────

_SEASONAL_TEMP = {"winter": 3.0, "spring": 14.0, "summer": 25.0, "autumn": 10.0}

ctx = {
    "now":       datetime.now(),
    "moment":    moment,
    "day_type":  day_type,
    "season":    season,
    "is_winter": season == "winter",
    "is_summer": season == "summer",
    "out_temp":  _SEASONAL_TEMP[season],
}

data = {
    "user": {"age": age, "gender": gender},
    "user_goals": {
        "mental_goal": mental_goal,
        "stress_goal": stress_goal,
        "sleep_goal":  sleep_goal,
        "sport_goal":  sport_goal,
        "weight_goal": weight_goal,
    },
    "user_dietary": {
        "lactose":              lactose,
        "vegan":                vegan,
        "low_carb":             low_carb,
        "pregnant":             pregnant,
        "lactating":            lactating,
        "caffeine_sensitivity": caffeine_sensitivity,
        "diabetes":             diabetes,
    },
    "user_activity": {
        "lifestyle": {
            "athlete":           athlete,
            "endurance_sport":   endurance_sport,
            "strength_sport":    strength_sport,
            "active":            active,
            "hiking":            hiking,
            "reading":           reading,
            "creative_activity": creative,
            "self_care":         self_care,
            "indulgence":        indulgence,
            "housework":         housework,
            "casual_walk":       casual_walk,
            "gardening":         gardening,
        },
        "week_day_activity": {
            "office_work":   office_work,
            "remote_work":   remote_work,
            "physical_work": physical_work,
            "meetings":      meetings,
            "outside_work":  outside_work,
            "studying":      studying,
            "home_care":     home_care,
        },
    },
    "user_integrations": {"wearable_connected": wearable_on},
    "user_benefits": [{
        "benefit_id":   1,
        "moment":       [moment],
        "energy_boost": ben_energy,
        "mental_focus": ben_focus,
        "good_mood":    ben_mood,
        "relaxation":   ben_relax,
    }],
    "daily_checkin": {
        "fatigued": fatigued,
        "stressed": stressed,
        "not_well": not_well,
    },
    "wearable_data": {
        "sleep_duration": sleep_h,
        "steps":          steps,
        "stress_lvl":     stress_lvl,
    } if wearable_on else {},
}

result = compute_recommendation(data, ctx)
if coffee_id:
    result = apply_coffee_filter(result, coffee_id)

# ─── Profile banner ──────────────────────────────────────────────────────────────

if st.session_state.get("_loaded_file"):
    desc = st.session_state.get("_loaded_description", "")
    st.info(
        f"**{st.session_state['_loaded_name']}** — `{st.session_state['_loaded_file']}`\n\n"
        + (f"{desc}" if desc else "")
    )

# ─── Recipe summary ───────────────────────────────────────────────────────────

PREMIX_ORDER = ["FOCUS", "IMMUNE", "BALANCE", "ENERGY", "RELAX"]

total_ml    = sum(result[p]["ml"] for p in PREMIX_ORDER)
total_doses = sum(result[p]["doses"] for p in PREMIX_ORDER)

st.subheader("Recipe")
cols = st.columns(5)
for col, premix in zip(cols, PREMIX_ORDER):
    info    = result[premix]
    doses   = info["doses"]
    ml      = info["ml"]
    score   = info["score"]
    blocked = info.get("blocked_by", [])
    with col:
        if blocked:
            st.metric(premix, "BLOCKED", f"score {score:.1f}", delta_color="off")
        elif doses > 0:
            st.metric(premix, f"{doses} doses", f"{ml:.1f} mL  ·  score {score:.1f}", delta_color="off")
        else:
            st.metric(premix, "—", f"score {score:.1f}", delta_color="off")

col1, col2 = st.columns(2)
with col1:
    if total_doses > 0:
        st.metric("Total Volume", f"{total_ml:.1f} mL", f"{total_doses} doses")
    else:
        st.metric("Total Volume", "—", "No doses")
with col2:
    st.metric("Engine", "nutritional_engine_filtered.py", "")

# ─── Pie chart ───────────────────────────────────────────────────────────────

PREMIX_COLORS = {
    "FOCUS":   "#93c5fd",
    "IMMUNE":  "#6ee7b7",
    "BALANCE": "#fdba74",
    "ENERGY":  "#fde047",
    "RELAX":   "#d8b4fe",
}

dispensed = {p: result[p]["doses"] for p in PREMIX_ORDER if result[p]["doses"] > 0}

if dispensed:
    fig = go.Figure(go.Pie(
        labels=list(dispensed.keys()),
        values=list(dispensed.values()),
        marker_colors=[PREMIX_COLORS[p] for p in dispensed],
        textinfo="label+percent",
        hovertemplate="%{label}<br>%{value} doses<extra></extra>",
        hole=0.35,
    ))
    fig.update_layout(
        showlegend=False,
        margin=dict(t=10, b=10, l=10, r=10),
        height=300,
    )
    st.plotly_chart(fig, use_container_width=True)
else:
    st.info("No premix dispensed — adjust the parameters.")

# ─── Breakdown table ─────────────────────────────────────────────────────────

st.subheader("Rules breakdown")

_MOD_RE = re.compile(r'^([+\-][0-9.]+|\*[0-9.]+)\s+(.+)$')

PREMIX_BG = {
    "FOCUS":   "#dbeafe",
    "IMMUNE":  "#dcfce7",
    "BALANCE": "#ffedd5",
    "ENERGY":  "#fef9c3",
    "RELAX":   "#f3e8ff",
}

rows = []
for premix in PREMIX_ORDER:
    for entry in result[premix]["breakdown"]:
        m        = _MOD_RE.match(entry)
        modifier = m.group(1) if m else ""
        signal   = m.group(2) if m else entry
        rows.append({"Premix": premix, "Modifier": modifier, "Signal": signal})

if rows:
    df = pd.DataFrame(rows)

    def _style_row(row):
        bg  = f"background-color: {PREMIX_BG.get(row['Premix'], '#ffffff')}"
        mod = row["Modifier"]
        if mod.startswith("+"):
            mod_style = "color: #16a34a; font-weight: 600"
        elif mod.startswith("-"):
            mod_style = "color: #dc2626; font-weight: 600"
        elif mod == "*0":
            mod_style = "color: #dc2626; font-weight: 600"
        else:
            mod_style = "color: #d97706; font-weight: 600"
        return [bg, f"{bg}; {mod_style}", bg]

    styled = df.style.apply(_style_row, axis=1)
    st.dataframe(styled, use_container_width=True, hide_index=True, height=600)
else:
    st.info("No rules fired — adjust the parameters in the sidebar.")
