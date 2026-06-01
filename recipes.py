"""
Premix catalogue — single source of truth for recipes and dispensing constraints.

Ingredient concentrations are expressed per litre of premix solution (g/L or mg/L).
Actual dispensed amount = concentration × (dose_ml / 1000)

None concentration means the value is not yet specified by the formulation team.
"""

from __future__ import annotations

CATALOGUE: dict[str, dict] = {
    "FOCUS": {
        "description": "Concentration & deep work",
        "claim":       "L-Theanine and Niacin",
        "min_dose_ml": 0.5,
        "max_dose_ml": 5.0,
        "step_ml":     0.5,
        "ingredients": [
            {
                "name":          "L-Theanine (tea extract)",
                "concentration": 25.0,
                "unit":          "g/L",
                "notes":         "Promotes calm alertness without drowsiness; synergistic with caffeine",
            },
            {
                "name":          "Niacin (Vitamin B3)",
                "concentration": 0.80,
                "unit":          "g/L",
            },
        ],
    },

    "IMMUNE": {
        "description": "Against colds & stay at your best",
        "claim":       "B12, Vitamin D and Zinc",
        "min_dose_ml": 0.5,
        "max_dose_ml": 5.0,
        "step_ml":     0.5,
        "ingredients": [
            {
                "name":          "Vitamin B12 (Cyanocobalamin)",
                "concentration": 0.125,
                "unit":          "mg/L",
            },
            {
                "name":          "Vitamin D3 (Cholecalciferol)",
                "concentration": 0.250,
                "unit":          "mg/L",
            },
            {
                "name":          "Zinc (Zinc Gluconate)",
                "concentration": 0.35,
                "unit":          "g/L",
            },
        ],
    },

    "BALANCE": {
        "description": "Gut health & inner balance",
        "claim":       "Fibres and Calcium",
        "min_dose_ml": 3.0,
        "max_dose_ml": 30.0,
        "step_ml":     3.0,
        "ingredients": [
            {
                "name":          "Fibres (Inulin / Chicory Root)",
                "concentration": 210.0,
                "unit":          "g/L",
            },
            {
                "name":          "Calcium (Calcium Citrate)",
                "concentration": 8.0,
                "unit":          "g/L",
            },
            {
                "name":          "Protein",
                "concentration": None,
                "unit":          None,
            },
        ],
    },

    "ENERGY": {
        "description": "Physical energy and reduce fatigue",
        "claim":       "Caffeine Boost and Vitamin B6",
        "min_dose_ml": 0.5,
        "max_dose_ml": 5.0,
        "step_ml":     0.5,
        "ingredients": [
            {
                "name":          "Caffeine (Natural Green Coffee Extract)",
                "concentration": 6.0,
                "unit":          "g/L",
            },
            {
                "name":          "Vitamin B6 (Pyridoxine HCl)",
                "concentration": 70.0,
                "unit":          "mg/L",
            },
        ],
    },

    "RELAX": {
        "description": "Indulgence and stress relief",
        "claim":       "Magnesium and Adaptogens",
        "min_dose_ml": 0.5,
        "max_dose_ml": 5.0,
        "step_ml":     0.5,
        "ingredients": [
            {
                "name":          "Magnesium (Magnesium Bisglycinate)",
                "concentration": None,
                "unit":          None,
            },
            {
                "name":          "Ashwagandha Root Extract (KSM-66)",
                "concentration": None,
                "unit":          None,
                "notes":         " studied adaptogen; supports HPA-axis regulation; concentration TBD",
            },
        ],
    },
}


# ─── Utility ─────────────────────────────────────────────────────────────────

def _format_amount(value: float, source_unit: str) -> str:
    """Convert a raw dispensed value to a human-readable string with smart unit scaling."""
    if source_unit == "g/L":
        # value is in grams
        if value >= 1.0:
            return f"{value:.3f} g"
        elif value >= 0.001:
            return f"{value * 1000:.2f} mg"
        else:
            return f"{value * 1_000_000:.2f} ug"
    elif source_unit == "mg/L":
        # value is in milligrams
        if value >= 1.0:
            return f"{value:.3f} mg"
        elif value >= 0.001:
            return f"{value * 1000:.2f} ug"
        else:
            return f"{value * 1_000_000:.2f} ng"
    return f"{value:.4f}"


def dispensed_amounts(premix: str, dose_ml: float) -> list[dict]:
    """
    Return per-ingredient dispensed amounts for a given premix and dose in mL.

    Each dict has keys: name, amount (human-readable string), notes.
    """
    recipe = CATALOGUE[premix]
    results = []
    for ing in recipe["ingredients"]:
        if ing["concentration"] is None:
            amount_str = "TBD"
        else:
            raw = ing["concentration"] * (dose_ml / 1000.0)
            amount_str = _format_amount(raw, ing["unit"])
        results.append({
            "name":   ing["name"],
            "amount": amount_str,
            "notes":  ing["notes"],
        })
    return results


if __name__ == "__main__":
    for name, recipe in CATALOGUE.items():
        step = recipe["step_ml"]
        print(f"\n{'='*60}")
        print(f"  {name}  -{recipe['description']}")
        print(f"  {recipe['claim']}")
        print(f"  Range: {recipe['min_dose_ml']}–{recipe['max_dose_ml']} mL  |  Step: {step} mL")
        print(f"  Ingredients (per {step} mL dose):")
        for row in dispensed_amounts(name, step):
            print(f"    - {row['name']}: {row['amount']}")
            print(f"      {row['notes']}")
    print(f"\n{'='*60}")
