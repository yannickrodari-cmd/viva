"""
Minimal HTTP server (stdlib only) bridging the Viva Brew onboarding HTML to the
nutritional engine.

    GET  /           -> serves viva-brew-onboarding.html
    POST /recommend  -> normalises onboarding JSON -> runs engine -> returns JSON

Usage:
    python server.py
    # then open http://localhost:5000 in your browser
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from nutritional_engine_filtered import compute_recommendation, apply_coffee_filter

_HTML     = Path(__file__).parent / "viva-brew-onboarding.html"
_BEV_DB   = Path(__file__).parent / "beverages_database.json"
_PORT     = 5000
_DB_SKIP  = {"database_version", "database_last_modified_date", "database_last_modification_description"}
_SIZE_ORD = {"XS": 0, "S": 1, "M": 2, "L": 3}


def _parse_beverages() -> list:
    """Return every beverage entry with all attributes parsed for the step-by-step UI."""
    try:
        with open(_BEV_DB, "r", encoding="utf-8") as f:
            db = json.load(f)
    except Exception:
        return []
    result: list = []
    for key, uuid in db.items():
        if key in _DB_SKIP:
            continue
        parts = key.split("-")
        if len(parts) < 7:
            continue
        drink_type = parts[0]
        size       = parts[1]          # always index 1 (keys have exactly 7 parts)
        origin     = parts[2]          # e.g. "Colombia" or ""
        milk       = parts[3]          # "Dairy", "Oat" or ""
        flavor_raw = parts[4]          # "caramel", "hazelnut", "vanilla", "flavortypeno" or ""
        extra_code = parts[5]          # "extrashotespressoyes", "extrashotespressono" or ""
        temp       = parts[6]          # "warm" or "cold"
        flavor     = "none" if flavor_raw in ("", "flavortypeno") else flavor_raw
        extra_shot = (extra_code == "extrashotespressoyes")
        result.append({
            "type":       drink_type,
            "size":       size,
            "origin":     origin,
            "milk":       milk,
            "flavor":     flavor,
            "extra_shot": extra_shot,
            "temp":       temp,
            "uuid":       uuid,
        })
    return result


_BEVERAGES = _parse_beverages()

# ── Goal mapping ───────────────────────────────────────────────────────────────

_GOAL_MAP: dict[str, str] = {
    "sleep:quality":      "sleep_goal",
    "stress_management":  "stress_goal",
    "mental_performance": "mental_goal",
    "sport_performance":  "sport_goal",
    "weight_management":  "weight_goal",
}

# ── Moment / benefit mapping ───────────────────────────────────────────────────

_MOMENT_MAP: dict[str, str] = {
    "morning":   "morning",
    "afternoon": "afternoon",
    "evening":   "evening",
    "weekend":   "weekends",
}

# ── Dietary mapping ────────────────────────────────────────────────────────────

_DIET_MAP: dict[str, str] = {
    "halal":    "halal",
    "kosher":   "kosher",
    "vegan":    "vegan",
    "low carb": "low_carb",
}
_SENSITIVITY_MAP: dict[str, str] = {
    "lactose": "lactose",
    "nuts":    "nuts",
    "soy":     "soy",
}
_HEALTH_MAP: dict[str, str] = {
    "pregnant":             "pregnant",
    "lactating":            "lactating",
    "diabetes":             "diabetes",
    "caffeine sensitivity": "caffeine_sensitivity",
}

# ── Activity keyword tables ────────────────────────────────────────────────────

_WEEKDAY_KW: list[tuple[str, str]] = [
    ("office",         "office_work"),
    ("desk",           "office_work"),
    ("commut",         "office_work"),
    ("remote",         "remote_work"),
    ("work from home", "remote_work"),
    ("wfh",            "remote_work"),
    ("physical",       "physical_work"),
    ("manual",         "physical_work"),
    ("meeting",        "meetings"),
    ("outside",        "outside_work"),
    ("outdoor",        "outside_work"),
    ("field",          "outside_work"),
    ("study",          "studying"),
    ("student",        "studying"),
    ("home care",      "home_care"),
    ("childcare",      "home_care"),
]

_LIFESTYLE_KW: list[tuple[str, str]] = [
    ("gym",        "athlete"),
    ("sport",      "athlete"),
    ("athlete",    "athlete"),
    ("running",    "endurance_sport"),
    ("cycling",    "endurance_sport"),
    ("swimming",   "endurance_sport"),
    ("endurance",  "endurance_sport"),
    ("marathon",   "endurance_sport"),
    ("weight",     "strength_sport"),
    ("strength",   "strength_sport"),
    ("lifting",    "strength_sport"),
    ("yoga",       "self_care"),
    ("meditation", "self_care"),
    ("read",       "reading"),
    ("book",       "reading"),
    ("creative",   "creative_activity"),
    ("art",        "creative_activity"),
    ("music",      "creative_activity"),
    ("garden",     "gardening"),
    ("hik",        "hiking"),
    ("walk",       "casual_walk"),
    ("active",     "active"),
    ("indulg",     "indulgence"),
    ("home",       "housework"),
]


def _kw_flags(text: str, kw_list: list[tuple[str, str]]) -> dict[str, bool]:
    t = (text or "").lower()
    return {flag: True for kw, flag in kw_list if kw in t}


# ── Normalisation ──────────────────────────────────────────────────────────────

def normalize(onboarding: dict) -> dict:
    """Convert onboarding JSON (v3) to engine format."""
    goals_raw    = onboarding.get("goals", [])
    benefits_raw = onboarding.get("benefits", {})
    dietary_raw  = onboarding.get("dietary", {})
    bio          = onboarding.get("biometrics", {})
    activity_raw = onboarding.get("activity", {})
    user_raw     = onboarding.get("user", {})

    # Goals
    user_goals: dict[str, bool] = {v: False for v in _GOAL_MAP.values()}
    for k, v in _GOAL_MAP.items():
        if k in goals_raw:
            user_goals[v] = True

    # Benefits  (one entry per moment that has at least one need selected)
    user_benefits = []
    for i, (moment_key, engine_moment) in enumerate(_MOMENT_MAP.items(), 1):
        needs = benefits_raw.get(moment_key, [])
        if needs:
            user_benefits.append({
                "benefit_id":   i,
                "moment":       [engine_moment],
                "energy_boost": "active_energetic" in needs,
                "mental_focus": "mental_focus"      in needs,
                "good_mood":    "mood_vibes"         in needs,
                "relaxation":   "relaxation"         in needs,
            })

    # Dietary  (flatten all three lists, lowercase, lookup in maps)
    all_dietary = {x.lower() for x in (
        dietary_raw.get("diets", [])
        + dietary_raw.get("sensitivities", [])
        + dietary_raw.get("health", [])
    )}
    user_dietary: dict = {
        **{v: (k in all_dietary) for k, v in _DIET_MAP.items()},
        **{v: (k in all_dietary) for k, v in _SENSITIVITY_MAP.items()},
        **{v: (k in all_dietary) for k, v in _HEALTH_MAP.items()},
    }

    # Activity  (keyword parse from free text)
    user_activity = {
        "week_day_activity": _kw_flags(activity_raw.get("weekday",   ""), _WEEKDAY_KW),
        "lifestyle":         _kw_flags(activity_raw.get("lifestyle", ""), _LIFESTYLE_KW),
    }

    # User / wearable / integrations
    wearable_connected = bool(user_raw.get("wearable_connected", False))
    user_profile = {
        "name":   user_raw.get("name", ""),
        "email":  user_raw.get("email", ""),
        "age":    bio.get("age"),
        "gender": bio.get("gender"),
    }

    return {
        "user":              user_profile,
        "user_goals":        user_goals,
        "user_activity":     user_activity,
        "user_dietary":      user_dietary,
        "user_integrations": {"wearable_connected": wearable_connected},
        "user_benefits":     user_benefits,
        "daily_checkin":     {},
        "wearable_data":     {},
    }


# ── HTTP handler ───────────────────────────────────────────────────────────────

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # silence default access log
        pass

    def _send(self, code: int, content_type: str, body: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, "text/html; charset=utf-8", _HTML.read_bytes())
        elif self.path == "/beverages":
            self._send(200, "application/json", json.dumps(_BEVERAGES).encode())
        else:
            self._send(404, "text/plain", b"Not Found")

    def do_POST(self):
        if self.path == "/recommend":
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length)
            try:
                onboarding   = json.loads(raw)
                beverage_id  = onboarding.pop("beverage_id", None)
                # Save raw onboarding JSON to profiles folder for local use
                try:
                    profiles_dir = Path(__file__).parent / "profiles"
                    profiles_dir.mkdir(parents=True, exist_ok=True)
                    fname = "viva-brew-profile-" + __import__('datetime').datetime.now().strftime('%Y%m%d-%H%M%S') + ".json"
                    with open(profiles_dir / fname, 'w', encoding='utf-8') as pf:
                        json.dump(onboarding, pf, indent=2, ensure_ascii=False)
                except Exception:
                    pass

                engine_data = normalize(onboarding)
                result      = compute_recommendation(engine_data)
                if beverage_id:
                    result = apply_coffee_filter(result, beverage_id)
                self._send(200, "application/json", json.dumps(result).encode())
            except Exception as exc:
                self._send(500, "application/json",
                           json.dumps({"error": str(exc)}).encode())

        elif self.path == "/checkin":
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length)
            try:
                body        = json.loads(raw)
                profile     = body.get("profile", {})
                checkin     = body.get("checkin", {})
                beverage_id = body.get("beverage_id", None)

                engine_data = normalize(profile)
                engine_data["daily_checkin"] = {
                    "fatigued": bool(checkin.get("fatigued", False)),
                    "stressed":  bool(checkin.get("stressed",  False)),
                    "not_well":  bool(checkin.get("not_well",  False)),
                }
                sleep_h = checkin.get("sleep_hours")
                if sleep_h is not None:
                    engine_data["wearable_data"] = {
                        "sleep_duration": float(sleep_h),
                        "stress_lvl":     int(checkin.get("stress_level", 5)),
                        "steps":          7000,
                    }
                    engine_data["user_integrations"]["wearable_connected"] = True

                result = compute_recommendation(engine_data)
                if beverage_id:
                    result = apply_coffee_filter(result, beverage_id)
                self._send(200, "application/json", json.dumps(result).encode())
            except Exception as exc:
                self._send(500, "application/json",
                           json.dumps({"error": str(exc)}).encode())

        else:
            self._send(404, "text/plain", b"Not Found")


if __name__ == "__main__":
    print(f"Viva Brew server  ->  http://localhost:{_PORT}")
    HTTPServer(("", _PORT), Handler).serve_forever()
