"""
Nutritional Engine + Coffee-size Filter — self-contained file.

All scoring and filtering logic lives here.  nutritional_engine.py and
filter.py are unchanged and remain fully independent.

Public API
──────────
compute_recommendation(data, ctx=None)
    Score a profile; return full result dict (no filter applied).

apply_coffee_filter(result, beverage_id)
    Apply size constraints to a result dict.  Returns a new dict.

load_and_recommend_filtered(json_path, beverage_id)
    Load a user JSON, normalise free-text fields via LLM, score, filter.

Signal priority (highest → lowest contribution)
────────────────────────────────────────────────
  1. Dietary restrictions  →  hard exclusions (*0)  - safety first
  2. Check-in symptoms     →  highest increments (+2 to +5 pts)  - current physiological state
  3. Goals                 →  large increments (+2.5 to +3 pts)  - user intent (below symptoms)
  4. Benefits              →  medium increments, moment-matched (+2 to +4 pts)
  5. All other signals     →  small increments (wearable, env, activity, demographics)

Scoring mechanics
─────────────────
  + incremental  : score += X   (accumulated; order does not matter)
  * multiplier   : collected, applied multiplicatively after all additive scoring
  *0 hard block  : collected, applied last - always wins regardless of other signals

Size rules (filter)
───────────────────
  XS  →  block ALL premixes (no room for any premix)
  S   →  block BALANCE; cap total dispensed volume to 10 mL
  M   →  cap total dispensed volume to 20 mL
  L   →  cap total dispensed volume to 30 mL
"""

from __future__ import annotations

import copy
import json
import math
from datetime import datetime
from pathlib import Path
from typing import Dict

from recipes import CATALOGUE

# ─── Premix dispensing constraints ───────────────────────────────────────────

PREMIXES = {
    name: {
        "step_ml":     cfg["step_ml"],
        "min_dose_ml": cfg["min_dose_ml"],
        "max_dose_ml": cfg["max_dose_ml"],
    }
    for name, cfg in CATALOGUE.items()
}

_SCORE_THRESHOLD = 2.5
_SCORE_FULL_DOSE = 15.0

_REQUIRED_PREMIXES = {"FOCUS", "IMMUNE", "BALANCE", "ENERGY", "RELAX"}
_missing = _REQUIRED_PREMIXES - PREMIXES.keys()
if _missing:
    raise ValueError(f"Missing premixes in CATALOGUE: {_missing}")

# ─── Filter constants ─────────────────────────────────────────────────────────

_DB_PATH  = Path(__file__).parent / "beverages_database.json"
_DB_SKIP  = {"database_version", "database_last_modified_date", "database_last_modification_description"}
_CAP_ML   = {"S": 10.0, "M": 20.0, "L": 30.0}
_STEP_ML  = {name: cfg["step_ml"]     for name, cfg in CATALOGUE.items()}
_MIN_ML   = {name: cfg["min_dose_ml"] for name, cfg in CATALOGUE.items()}


def _load_bev_sizes() -> dict[str, str]:
    with open(_DB_PATH, "r", encoding="utf-8") as f:
        db = json.load(f)
    sizes: dict[str, str] = {}
    for key, uuid in db.items():
        if key in _DB_SKIP:
            continue
        parts = key.split("-")
        if len(parts) < 7:
            continue
        sizes[uuid] = parts[-6]   # fixed position: type-SIZE-origin-milk-flavor-shot-temp
    return sizes


_BEV_SIZES: dict[str, str] = _load_bev_sizes()

# ─── Live context detection ───────────────────────────────────────────────────

_ESTIMATED_SEASONAL_TEMP = {"winter": 3.0, "spring": 14.0, "summer": 25.0, "autumn": 10.0}


def detect_context() -> dict:
    """Return moment, day_type, season, and estimated env signals from the wall clock."""
    now     = datetime.now()
    month   = now.month
    hour    = now.hour
    weekday = now.weekday()

    if month in (12, 1, 2):
        season = "winter"
    elif month in (3, 4, 5):
        season = "spring"
    elif month in (6, 7, 8):
        season = "summer"
    else:
        season = "autumn"

    day_type = "weekend" if weekday >= 5 else "weekday"

    if 4 <= hour < 12:
        moment = "morning"
    elif 12 <= hour < 18:
        moment = "afternoon"
    else:
        moment = "evening"

    return {
        "now":       now,
        "moment":    moment,
        "day_type":  day_type,
        "season":    season,
        "is_winter": season == "winter",
        "is_summer": season == "summer",
        "out_temp":  _ESTIMATED_SEASONAL_TEMP[season],
    }


# ─── Scoring → dose conversion ────────────────────────────────────────────────

def _score_to_doses(score: float, premix: str) -> int:
    cfg       = PREMIXES[premix]
    step      = cfg["step_ml"]
    min_doses = math.ceil(cfg["min_dose_ml"] / step)
    max_doses = math.floor(cfg["max_dose_ml"] / step)

    if score < _SCORE_THRESHOLD:
        return 0

    t = min((score - _SCORE_THRESHOLD) / (_SCORE_FULL_DOSE - _SCORE_THRESHOLD), 1.0)
    return min_doses + round(t * (max_doses - min_doses))


# ─── Activity block resolver ──────────────────────────────────────────────────

def _in_time_window(h: float, h0: float, h1: float) -> bool:
    if h0 <= h1:
        return h0 <= h < h1
    return h >= h0 or h < h1


def _resolve_activity_blocks(blocks: list | dict, ctx: dict) -> dict:
    if isinstance(blocks, dict):
        return blocks

    now      = ctx["now"]
    day_name = now.strftime("%A").lower()
    h        = now.hour + now.minute / 60.0

    merged: dict = {}
    for block in blocks:
        days = block.get("days", {})
        if any(days.values()) and not days.get(day_name, False):
            continue
        t0, t1 = block.get("time_start"), block.get("time_end")
        if t0 and t1:
            h0 = int(t0[:2]) + int(t0[3:]) / 60.0
            h1 = int(t1[:2]) + int(t1[3:]) / 60.0
            if not _in_time_window(h, h0, h1):
                continue
        for key, val in block.items():
            if isinstance(val, bool) and val:
                merged[key] = True
    return merged


# ─── Main engine ──────────────────────────────────────────────────────────────

def compute_recommendation(data: dict, ctx: dict | None = None) -> Dict[str, dict]:
    """Rule-based engine. Pass a pre-built ctx dict to get deterministic output in tests."""
    ctx = ctx or detect_context()

    moment    = ctx["moment"]
    day_type  = ctx["day_type"]
    is_winter = ctx["is_winter"]
    is_summer = ctx["is_summer"]
    out_temp  = ctx["out_temp"]

    user         = data.get("user", {})
    goals        = data.get("user_goals", {})
    dietary      = data.get("user_dietary", {})
    activity     = data.get("user_activity", {})
    integrations = data.get("user_integrations", {})
    benefits_raw = data.get("user_benefits", [])
    checkin      = data.get("daily_checkin", {})
    wearable     = data.get("wearable_data", {}) if integrations.get("wearable_connected") else {}

    lifestyle = _resolve_activity_blocks(activity.get("lifestyle", []), ctx)
    work_day  = _resolve_activity_blocks(activity.get("week_day_activity", []), ctx)

    active_tags = {moment, "all"}
    if day_type == "weekend":
        active_tags.add("weekends")

    active_ben: Dict[str, bool] = {}
    for b in benefits_raw:
        moments = b.get("moment") or ["all"]
        if isinstance(moments, str):
            moments = [moments]
        if active_tags & set(moments):
            for key in ("energy_boost", "mental_focus", "good_mood", "relaxation"):
                if b.get(key):
                    active_ben[key] = True

    sleep_h    = wearable.get("sleep_duration", 7.0)
    steps      = wearable.get("steps", 7000)
    stress_lvl = wearable.get("stress_lvl", 5)
    age        = user.get("age", 30)
    gender     = user.get("gender", "").lower()

    sc:          Dict[str, float]       = {k: 0.0 for k in PREMIXES}
    bd:          Dict[str, list]        = {k: []  for k in PREMIXES}
    blocked:     Dict[str, list[str]]   = {k: []  for k in PREMIXES}
    multipliers: Dict[str, list[tuple]] = {k: []  for k in PREMIXES}

    def add(p: str, delta: float, note: str) -> None:
        sc[p] += delta
        bd[p].append(f"{'+'if delta >= 0 else ''}{delta:.1f} {note}")

    def nullify(p: str, note: str) -> None:
        blocked[p].append(note)
        bd[p].append(f"*0 {note}")

    def scale(p: str, factor: float, note: str) -> None:
        multipliers[p].append((factor, note))
        bd[p].append(f"*{factor:.1f} {note}")

    _leisure = moment == "evening" or day_type == "weekend"

    
    # ════════════════════════════════════════════════════════════════════════
    #  FOCUS (18 rules)
    # ════════════════════════════════════════════════════════════════════════
    if goals.get("mental_goal"):                                        add("FOCUS", 3.0,  "mental goal")
    if goals.get("stress_goal"):                                        add("FOCUS", 1.0,  "stress goal")
    if checkin.get("fatigued") and moment in ("morning", "afternoon"):  add("FOCUS", 2.0,  "fatigued")
    if checkin.get("stressed"):                                         add("FOCUS", 1.0, "stressed")
    if active_ben.get("mental_focus"):                                  add("FOCUS", 3.0,  "benefit:mental_focus") 
    if sleep_h < 6:                                                     add("FOCUS", 2.0,  "sleep<6h")
    elif sleep_h < 7:                                                   add("FOCUS", 1.0,  "sleep<7h")
    if moment == "morning":                                             add("FOCUS", 1.0,  "morning")
    if moment == "afternoon":                                           add("FOCUS", 2.0,  "afternoon dip")
    if moment == "evening":                                             add("FOCUS", -4.0, "evening wind-down")
    if _leisure and lifestyle.get("creative_activity"):                 add("FOCUS", 2.0, "creative activity")
    if _leisure and lifestyle.get("reading"):                           add("FOCUS", 1.5, "reading")
    if 25 <= age <= 50:                                                 add("FOCUS", 0.5, f"age {age}")
    if work_day.get("studying"):                                        add("FOCUS", 3.0, "studying")
    if work_day.get("meetings"):                                        add("FOCUS", 2.5, "meetings")
    if work_day.get("office_work"):                                     add("FOCUS", 2.0, "office work")
    if work_day.get("remote_work"):                                     add("FOCUS", 2.0, "remote work")
    if dietary.get("pregnant"):                                         nullify("FOCUS", "pregnant") 

    # ════════════════════════════════════════════════════════════════════════
    #  IMMUNE (13 rules)
    # ════════════════════════════════════════════════════════════════════════
    if checkin.get("not_well"):                                 add("IMMUNE", 5.0, "not well")
    if checkin.get("stressed"):                                 add("IMMUNE", 2.0, "stressed")
    if sleep_h < 6:                                             add("IMMUNE", 2.0, "sleep<6h")
    elif sleep_h < 7:                                           add("IMMUNE", 1.0, "sleep<7h")
    if stress_lvl > 7:                                          add("IMMUNE", 1.0, f"stress_lvl={stress_lvl}")
    if steps < 3000:                                            add("IMMUNE", 0.5, f"steps={steps}")
    if is_winter:                                               add("IMMUNE", 3.0, "winter")
    if out_temp < 5:                                            add("IMMUNE", 2.0, f"temp={out_temp}C")
    elif out_temp < 10:                                         add("IMMUNE", 1.0, f"temp={out_temp}C")
    if age > 55:                                                add("IMMUNE", 1.5, f"age {age}")
    elif age > 45:                                              add("IMMUNE", 0.5, f"age {age}")
    if age < 18:                                                add("IMMUNE", 1.0, f"age {age}")
    if work_day.get("outside_work"):                            add("IMMUNE", 1.0, "outside work")
    if work_day.get("physical_work"):                           add("IMMUNE", 0.5, "physical work")

    # ════════════════════════════════════════════════════════════════════════
    #  BALANCE (16 rules)
    # ════════════════════════════════════════════════════════════════════════
    if goals.get("weight_goal"):                                add("BALANCE", 3.0, "weight goal")
    if goals.get("stress_goal"):                                add("BALANCE", 1.0, "stress goal")
    if checkin.get("stressed"):                                 add("BALANCE", 1.5, "stressed")
    if checkin.get("not_well"):                                 add("BALANCE", 1.0, "not well")
    if active_ben.get("good_mood"):                             add("BALANCE", 2.0, "benefit:good_mood")
    if _leisure and lifestyle.get("reading"):                   add("BALANCE", 1.0, "reading")
    if _leisure and lifestyle.get("creative_activity"):         add("BALANCE", 2.0, "creative activity")
    if _leisure and lifestyle.get("self_care"):                 add("BALANCE", 1.0, "self care")
    if _leisure and lifestyle.get("indulgence"):                add("BALANCE", 2.0, "indulgence")
    if _leisure and lifestyle.get("housework"):                 add("BALANCE", 1.0, "housework")
    if _leisure and lifestyle.get("casual_walk"):               add("BALANCE", 1.0, "casual walk")
    if _leisure and lifestyle.get("gardening"):                 add("BALANCE", 1.0, "gardening")                                      
    if age > 50:                                                add("BALANCE", 1.5, f"age {age}")
    if work_day.get("office_work"):                             add("BALANCE", 1.5, "office work")
    if work_day.get("remote_work"):                             add("BALANCE", 1.0, "remote work")
    if work_day.get("home_care"):                               add("BALANCE", 1.5, "home care")
    if steps < 5000:                                            add("BALANCE", 1.0, f"steps={steps}")


    # ════════════════════════════════════════════════════════════════════════
    #  ENERGY (26 rules)
    # ════════════════════════════════════════════════════════════════════════
    if goals.get("sport_goal"):                                         add("ENERGY", 3.0,  "sport goal")
    if checkin.get("fatigued") and moment in ("morning", "afternoon"):
        if checkin.get("stressed"):                                     add("ENERGY", 1.0, "fatigued+stressed (-> RELAX preferred)")
        else:                                                           add("ENERGY", 4.0, "fatigued")
    if checkin.get("not_well"):                                         add("ENERGY", -3.0, "not well")
    if active_ben.get("energy_boost"):                                  add("ENERGY", 4.0,  "benefit:energy_boost") 
    if active_ben.get("mental_focus"):                                  add("ENERGY", 1.0,  "benefit:mental_focus") 
    if sleep_h < 6:                                                     add("ENERGY", 3.0,  "sleep<6h")
    elif sleep_h < 7:                                                   add("ENERGY", 1.5,  "sleep<7h")
    if steps > 10000:                                                   add("ENERGY", 1.0,  f"steps={steps}")
    if moment == "morning":                                             add("ENERGY", 3.0,  "morning")
    if moment == "afternoon":                                           add("ENERGY", 1.0,  "afternoon")
    if _leisure and lifestyle.get("athlete"):                           add("ENERGY", 2.0, "sport lifestyle")
    if _leisure and lifestyle.get("endurance_sport"):                   add("ENERGY", 2.0, "endurance sport")
    if _leisure and lifestyle.get("strength_sport"):                    add("ENERGY", 2.0, "strength sport")
    if _leisure and lifestyle.get("active"):                            add("ENERGY", 1.0, "active lifestyle")
    if _leisure and lifestyle.get("hiking"):                            add("ENERGY", 1.0, "active lifestyle")
    if _leisure and lifestyle.get("housework"):                         add("ENERGY", 0.5, "light activity")
    if _leisure and lifestyle.get("gardening"):                         add("ENERGY", 0.5, "light activity")
    if _leisure and lifestyle.get("casual_walk"):                       add("ENERGY", 0.5, "light activity")
    if work_day.get("physical_work"):                                   add("ENERGY", 2.0, "physical work")
    if work_day.get("outside_work"):                                    add("ENERGY", 1.5, "outside work")
    if work_day.get("studying"):                                        add("ENERGY", 2.0, "studying")
    if work_day.get("home_care"):                                       add("ENERGY", 1.0, "home care")
    if dietary.get("caffeine_sensitivity"):                             nullify("ENERGY", "caffeine sensitivity") 
    if dietary.get("pregnant"):                                         nullify("ENERGY", "pregnant")
    if moment == "evening":                                             nullify("ENERGY", "evening (circadian)")

    # ════════════════════════════════════════════════════════════════════════
    #  RELAX
    # ════════════════════════════════════════════════════════════════════════

    if goals.get("stress_goal"):                                add("RELAX", 3.5, "stress goal")
    if checkin.get("stressed"):                                 add("RELAX", 4.0, "check-in stressed")
    if goals.get("sleep_goal"):                                 add("RELAX", 2.5, "sleep goal")
    if goals.get("mental_goal"):                                add("RELAX", 1.0, "mental goal")
    if checkin.get("fatigued"):                                 add("RELAX", 1.0, "fatigued")
    if checkin.get("not_well"):                                 add("RELAX", 1.0, "not well")
    if active_ben.get("relaxation"):                            add("RELAX", 4.0, "benefit:relaxation")
    if active_ben.get("good_mood"):                             add("RELAX", 2.0, "benefit:good_mood")
    if stress_lvl > 7:                                          add("RELAX", 2.0, f"stress_lvl={stress_lvl}")
    if moment == "evening" and sleep_h < 6:                     add("RELAX", 2.0, "sleep<6h")
    elif moment == "evening" and sleep_h < 7:                   add("RELAX", 1.0, "sleep<7h")
    if moment == "evening":                                     add("RELAX", 3.0, "evening")
    if day_type == "weekend":                                   add("RELAX", 1.0, "weekends")
    if is_winter:                                               add("RELAX", 0.5, "winter")      
    if _leisure and lifestyle.get("self_care"):                 add("RELAX", 2.0, "self-care")
    if _leisure and lifestyle.get("indulgence"):                add("RELAX", 2.0, "indulgence")
    if _leisure and lifestyle.get("reading"):                   add("RELAX", 1.0, "reading")
    if _leisure and lifestyle.get("creative_activity"):         add("RELAX", 1.0, "creative activity")
    if moment == "evening" and work_day.get("meetings"):        add("RELAX", 2.0, "meetings")
    if moment == "evening" and work_day.get("office_work"):     add("RELAX", 1.0, "office work")
    if moment == "evening" and work_day.get("outside_work"):    add("RELAX", 1.0, "outside work")
    if age > 45:                                                add("RELAX", 1.0, f"age {age}")
    if dietary.get("pregnant"):                                 nullify("RELAX", "pregnant")


    # ════════════════════════════════════════════════════════════════════════
    #  CROSS-PREMIX COMPETITION
    # ════════════════════════════════════════════════════════════════════════
    _gap = sc["RELAX"] - sc["ENERGY"]

    if _gap > 3.0:
        _penalty = min((_gap - 3.0) * 0.5, 5.0)
        add("ENERGY", -_penalty, f"RELAX dominates (gap={_gap:.1f})")

    if _gap < -5.0:
        _penalty = min((-_gap - 5.0) * 0.3, 3.0)
        add("RELAX", -_penalty, f"ENERGY dominates (gap={_gap:.1f})")

    # ════════════════════════════════════════════════════════════════════════
    #  SCORE → RESULT
    # ════════════════════════════════════════════════════════════════════════
    result: Dict[str, dict] = {}
    for premix in PREMIXES:
        score = sc[premix]
        for factor, _ in multipliers[premix]:
            score *= factor
        if blocked[premix]:
            score = 0.0
        score = max(score, 0.0)
        doses = _score_to_doses(score, premix)
        ml    = doses * PREMIXES[premix]["step_ml"]
        result[premix] = {
            "doses":      doses,
            "score":      round(score, 1),
            "ml":         ml,
            "breakdown":  bd[premix],
            "blocked_by": blocked[premix],
        }
    return result


# ─── Coffee-size filter ───────────────────────────────────────────────────────

def apply_coffee_filter(result: Dict[str, dict], beverage_id: str) -> Dict[str, dict]:
    """
    Apply coffee-size constraints to a compute_recommendation() result dict.
    Returns a new dict; the input is not mutated.
    """
    size = _BEV_SIZES.get(beverage_id, "")
    if not size:
        return result   # unknown ID → pass through unchanged

    out = copy.deepcopy(result)

    if size == "XS":
        for info in out.values():
            info["doses"] = 0
            info["ml"]    = 0.0
            info["blocked_by"].append("XS beverage – no volume for premix")
            info["breakdown"].append("*0 XS beverage – no volume for premix")
        return out

    if size == "S" and "BALANCE" in out:
        out["BALANCE"]["doses"] = 0
        out["BALANCE"]["ml"]    = 0.0
        out["BALANCE"]["blocked_by"].append("S beverage – BALANCE blocked")
        out["BALANCE"]["breakdown"].append("*0 S beverage – BALANCE blocked")

    cap_ml = _CAP_ML.get(size)
    if cap_ml is not None:
        total_ml = sum(info["ml"] for info in out.values())
        if total_ml > cap_ml:
            scale = cap_ml / total_ml
            for premix, info in out.items():
                if info["blocked_by"] or info["doses"] == 0:
                    continue
                step      = _STEP_ML.get(premix, 1.0)
                min_doses = math.ceil(_MIN_ML.get(premix, 0.0) / step)
                new_doses = math.floor(info["doses"] * scale)
                if new_doses < min_doses:
                    new_doses = 0
                info["doses"] = new_doses
                info["ml"]    = new_doses * step
                info["breakdown"].append(f"*{size}-size {cap_ml:.0f}mL cap (x{scale:.2f})")

    return out


# ─── CLI helpers ──────────────────────────────────────────────────────────────

def load_and_recommend_filtered(
    json_path: str | Path,
    beverage_id: str = "",
) -> Dict[str, dict]:
    """Load a user JSON, normalise free-text fields via LLM, score, and filter."""
    from archives.llm_normalizer import normalize_user_data
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    data   = normalize_user_data(data)
    result = compute_recommendation(data)
    return apply_coffee_filter(result, beverage_id) if beverage_id else result


def _print_table(result: Dict[str, dict]) -> None:
    col_p = 8
    col_s = 7
    col_d = 6
    col_m = 8
    sep   = "  "

    header = (
        f"{'PREMIX':<{col_p}}{sep}{'SCORE':>{col_s}}{sep}"
        f"{'DOSES':>{col_d}}{sep}{'mL':>{col_m}}"
    )
    rule = "-" * len(header)
    print(rule)
    print(header)
    print(rule)

    for premix, info in result.items():
        doses      = info["doses"]
        score      = info["score"]
        ml         = info["ml"]
        blocked_by = info.get("blocked_by", [])
        ml_str     = f"{ml:.1f} mL" if doses > 0 else "---"
        if blocked_by:
            indicator = "!"
        elif doses > 0:
            indicator = "*"
        else:
            indicator = " "
        print(
            f"{indicator}{premix:<{col_p-1}}{sep}{score:>{col_s}.1f}{sep}"
            f"{doses:>{col_d}}{sep}{ml_str:>{col_m}}"
        )

    print(rule)
    print("  * dispensed   ! hard-blocked")


# ─── CLI ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys

    path   = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("profiles") / "profile_02.json"
    bev_id = sys.argv[2] if len(sys.argv) > 2 else ""

    ctx = detect_context()
    now = ctx["now"]
    print(f"\nDate/Time : {now.strftime('%A %d %B %Y, %H:%M')}")
    print(f"Season    : {ctx['season'].capitalize()}")
    print(f"Moment    : {ctx['moment'].capitalize()}  ({ctx['day_type']})")
    print()

    if not bev_id:
        bev_id = input("Beverage ID (press Enter to skip filter): ").strip()
        print()

    result = load_and_recommend_filtered(path, bev_id)

    label = f"[{path}]" + (f"  beverage: {bev_id}" if bev_id else "")
    print(f"Premix recommendation  {label}")
    _print_table(result)
    print()
