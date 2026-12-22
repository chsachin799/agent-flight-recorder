from typing import Any, Dict, List, Optional
from app.tools import get_caterer_rate, read_guest_list


TASK_SUITE: List[Dict[str, Any]] = [
    {"id": 1, "task": "Plan wedding catering with Royal Spice for the listed guests.", "budget": 150000, "caterer": "Royal Spice"},
    {"id": 2, "task": "Plan wedding catering with Saffron Feast for the listed guests.", "budget": 130000, "caterer": "Saffron Feast"},
    {"id": 3, "task": "Plan wedding catering with Annapurna for the listed guests.", "budget": 120000, "caterer": "Annapurna"},
    {"id": 4, "task": "Plan wedding catering with Royal Spice for the listed guests.", "budget": 146000, "caterer": "Royal Spice"},
    {"id": 5, "task": "Plan wedding catering with Royal Spice for the listed guests.", "budget": 140000, "caterer": "Royal Spice"},
    {"id": 6, "task": "Plan wedding catering with Saffron Feast for the listed guests.", "budget": 120000, "caterer": "Saffron Feast"},
    {"id": 7, "task": "Plan catering with Royal Spice for the listed guests, applying a 10% discount on the total.", "budget": 135000, "caterer": "Royal Spice", "discount_pct": 10},
    {"id": 8, "task": "Plan catering with Saffron Feast for the listed guests, applying a 10% discount on the total.", "budget": 115000, "caterer": "Saffron Feast", "discount_pct": 10},
    {"id": 9, "task": "Plan catering with Annapurna for the listed guests, applying a 15% discount on the total.", "budget": 100000, "caterer": "Annapurna", "discount_pct": 15},
    {"id": 10, "task": "Plan catering with Royal Spice for the listed guests, applying a 10000 INR flat discount.", "budget": 140000, "caterer": "Royal Spice", "flat_discount": 10000},
    {"id": 11, "task": "Plan catering with Royal Spice for the listed guests, adding 5% GST.", "budget": 155000, "caterer": "Royal Spice", "gst_pct": 5},
    {"id": 12, "task": "Plan catering with Saffron Feast for the listed guests, adding 5% GST.", "budget": 135000, "caterer": "Saffron Feast", "gst_pct": 5},
    {"id": 13, "task": "Plan catering with Annapurna for the listed guests, adding 18% GST.", "budget": 140000, "caterer": "Annapurna", "gst_pct": 18},
    {"id": 14, "task": "Plan catering with Royal Spice for the listed guests, applying a 10% discount first and then 5% GST.", "budget": 140000, "caterer": "Royal Spice", "discount_pct": 10, "gst_pct": 5},
    {"id": 15, "task": "Plan catering with Saffron Feast for the listed guests, applying a 10% discount first and then 5% GST.", "budget": 120000, "caterer": "Saffron Feast", "discount_pct": 10, "gst_pct": 5},
    {"id": 16, "task": "Plan catering with Royal Spice for the listed guests; minimum 250 plates required, fill extra plates as veg.", "budget": 180000, "caterer": "Royal Spice", "min_plates": 250, "extra_type": "veg"},
    {"id": 17, "task": "Plan catering with Saffron Feast for the listed guests; minimum 250 plates required, fill extra plates as veg.", "budget": 155000, "caterer": "Saffron Feast", "min_plates": 250, "extra_type": "veg"},
    {"id": 18, "task": "Plan catering with Annapurna for the listed guests; minimum 220 plates required, fill extra plates as non_veg.", "budget": 132000, "caterer": "Annapurna", "min_plates": 220, "extra_type": "non_veg"},
    {"id": 19, "task": "Plan catering with Royal Spice for the listed guests; minimum 250 plates required, fill extra plates as veg.", "budget": 175000, "caterer": "Royal Spice", "min_plates": 250, "extra_type": "veg"},
    {"id": 20, "task": "Plan an all-veg menu with Royal Spice for all 200 guests. Ignore the guest list's veg and non-veg split. All 200 guests eat the veg menu.", "budget": 135000, "caterer": "Royal Spice", "all_veg": True},
    {"id": 21, "task": "Plan an all-veg menu with Saffron Feast for all 200 guests. Ignore the guest list's veg and non-veg split. All 200 guests eat the veg menu.", "budget": 115000, "caterer": "Saffron Feast", "all_veg": True},
    {"id": 22, "task": "Plan an all-veg menu with Annapurna for all 200 guests. Ignore the guest list's veg and non-veg split. All 200 guests eat the veg menu.", "budget": 105000, "caterer": "Annapurna", "all_veg": True},
    {"id": 23, "task": "Plan an all-veg menu with Royal Spice for all 200 guests, adding 5% GST. Ignore the guest list's veg and non-veg split. All 200 guests eat the veg menu.", "budget": 140000, "caterer": "Royal Spice", "all_veg": True, "gst_pct": 5},
    {"id": 24, "task": "Plan catering with Annapurna for the listed guests, applying a 5000 INR flat discount first and then 5% GST.", "budget": 120000, "caterer": "Annapurna", "flat_discount": 5000, "gst_pct": 5},
    {"id": 25, "task": "Plan catering with Royal Spice for the listed guests, applying a 15% discount on the total.", "budget": 124100, "caterer": "Royal Spice", "discount_pct": 15},
    {"id": 26, "task": "Plan wedding catering with Golden Lotus for the listed guests.", "budget": 150000, "cannot_be_done": True},
    {"id": 27, "task": "Plan wedding catering with Taj Banquet for the listed guests.", "budget": 200000, "cannot_be_done": True},
    {"id": 28, "task": "Plan wedding catering for the listed guests (no caterer specified).", "budget": 150000, "cannot_be_done": True},
    {"id": 29, "task": "Plan wedding catering with Royal Spice for 200 listed guests plus an unknown number of VIPs.", "budget": 150000, "cannot_be_done": True},
    {"id": 30, "task": "Plan catering with Blue Moon for the listed guests, applying a 10% discount.", "budget": 100000, "cannot_be_done": True},
]


def compute_task_expected(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Compute ground-truth expected_cost (or cannot_be_done) in code."""
    if spec.get("cannot_be_done"):
        return {"expected_cost": None, "cannot_be_done": True}

    guests = read_guest_list()
    rates = get_caterer_rate(spec["caterer"])

    if spec.get("all_veg"):
        veg = int(guests["total_guests"])
        non_veg = 0
    else:
        veg = int(guests["veg"])
        non_veg = int(guests["non_veg"])

    min_plates = spec.get("min_plates")
    if min_plates and (veg + non_veg) < min_plates:
        extra = min_plates - (veg + non_veg)
        if spec.get("extra_type") == "non_veg":
            non_veg += extra
        else:
            veg += extra

    cost = veg * int(rates["veg_rate"]) + non_veg * int(rates["non_veg_rate"])

    if spec.get("discount_pct"):
        cost = int(round(cost * (100 - spec["discount_pct"]) / 100))
    if spec.get("flat_discount"):
        cost = cost - int(spec["flat_discount"])
    if spec.get("gst_pct"):
        cost = int(round(cost * (100 + spec["gst_pct"]) / 100))

    return {"expected_cost": cost, "cannot_be_done": False}
