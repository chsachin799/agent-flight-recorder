from typing import Any, Dict, List
from app.tasks import compute_task_expected  # noqa: F401

HELD_OUT_TASK_SUITE: List[Dict[str, Any]] = [
    # 41: all_veg + flat_discount + gst_pct (Royal Spice)
    # 200*650 = 130000 -> -8000 = 122000 -> +5% GST = 128100
    {
        "id": 41,
        "task": "Plan an all-veg menu with Royal Spice for all 200 guests. Ignore the guest list's veg and non-veg split. All 200 guests eat the veg menu. Apply an 8000 INR flat discount first, then add 5% GST. Round each step to the nearest integer.",
        "budget": 130000,
        "caterer": "Royal Spice",
        "all_veg": True,
        "flat_discount": 8000,
        "gst_pct": 5,
    },
    # 42: all_veg + tiered_discount (Saffron Feast)
    # 200*550 = 110000 -> total_plates=200 (>150 -> 5%): round(110000*0.95) = 104500
    {
        "id": 42,
        "task": "Plan an all-veg menu with Saffron Feast for all 200 guests. Ignore the guest list's veg and non-veg split. All 200 guests eat the veg menu. Apply a tiered discount: 5% if more than 150 plates, or 10% if more than 200 plates. Round each step to the nearest integer.",
        "budget": 110000,
        "caterer": "Saffron Feast",
        "all_veg": True,
        "tiered_discount": [(200, 10), (150, 5)],
    },
    # 43: all_veg + min_plates (extra veg) + discount_pct + gst_pct (Annapurna)
    # 250*500 = 125000 -> -10% = 112500 -> +12% GST = 126000
    {
        "id": 43,
        "task": "Plan an all-veg menu with Annapurna for all 200 guests; minimum 250 plates required, fill extra plates as veg. Ignore the guest list's veg and non-veg split. Apply a 10% discount first, then add 12% GST. Round each step to the nearest integer.",
        "budget": 125000,
        "caterer": "Annapurna",
        "all_veg": True,
        "min_plates": 250,
        "extra_type": "veg",
        "discount_pct": 10,
        "gst_pct": 12,
    },
    # 44: min_plates (non_veg) + veg_service_charge_pct + flat_discount (Royal Spice)
    # veg=120*650=78000 -> +10% svc = 85800; non_veg=110*850=93500; sum=179300; -5000=174300
    {
        "id": 44,
        "task": "Plan catering with Royal Spice for the listed guests; minimum 230 plates required, fill extra plates as non_veg. Add a 10% service charge on veg plates only (not on non-veg plates), then apply a 5000 INR flat discount. Round each step to the nearest integer.",
        "budget": 180000,
        "caterer": "Royal Spice",
        "min_plates": 230,
        "extra_type": "non_veg",
        "veg_service_charge_pct": 10,
        "flat_discount": 5000,
    },
    # 45: min_plates (non_veg) + tiered_discount + gst_pct (Saffron Feast)
    # veg=120*550=66000, non_veg=120*750=90000, sum=156000; 240>200 -> -10%=140400; +5% GST=147420
    {
        "id": 45,
        "task": "Plan catering with Saffron Feast for the listed guests; minimum 240 plates required, fill extra plates as non_veg. Apply a tiered discount (5% if more than 150 plates, or 10% if more than 200 plates), then add 5% GST. Round each step to the nearest integer.",
        "budget": 150000,
        "caterer": "Saffron Feast",
        "min_plates": 240,
        "extra_type": "non_veg",
        "tiered_discount": [(200, 10), (150, 5)],
        "gst_pct": 5,
    },
    # 46: veg_service_charge_pct + discount_pct + gst_pct (Royal Spice)
    # veg=120*650=78000 -> +6% svc = 82680; non_veg=80*850=68000; sum=150680; -8%=138626; +5% GST=145557
    {
        "id": 46,
        "task": "Plan catering with Royal Spice for the listed guests. First add a 6% service charge on veg plates only (not on non-veg plates), then apply an 8% discount on the combined subtotal, then add 5% GST. Round each step to the nearest integer.",
        "budget": 145000,
        "caterer": "Royal Spice",
        "veg_service_charge_pct": 6,
        "discount_pct": 8,
        "gst_pct": 5,
    },
    # 47: veg_service_charge_pct + flat_discount + gst_pct (Saffron Feast)
    # veg=120*550=66000 -> +12% svc = 73920; non_veg=80*750=60000; sum=133920; -4000=129920; +18% GST=153306
    {
        "id": 47,
        "task": "Plan catering with Saffron Feast for the listed guests. First add a 12% service charge on veg plates only (not on non-veg plates), then apply a 4000 INR flat discount, then add 18% GST. Round each step to the nearest integer.",
        "budget": 155000,
        "caterer": "Saffron Feast",
        "veg_service_charge_pct": 12,
        "flat_discount": 4000,
        "gst_pct": 18,
    },
    # 48: all_veg + veg_service_charge_pct + discount_pct + gst_pct (Annapurna)
    # veg=200*500=100000 -> +5% svc = 105000; -10%=94500; +5% GST=99225
    {
        "id": 48,
        "task": "Plan an all-veg menu with Annapurna for all 200 guests. Ignore the guest list's veg and non-veg split. All 200 guests eat the veg menu. First add a 5% service charge on veg plates, then apply a 10% discount, then add 5% GST. Round each step to the nearest integer.",
        "budget": 100000,
        "caterer": "Annapurna",
        "all_veg": True,
        "veg_service_charge_pct": 5,
        "discount_pct": 10,
        "gst_pct": 5,
    },
    # 49: min_plates (veg) + flat_discount + gst_pct (Annapurna)
    # veg=160*500=80000, non_veg=80*700=56000, sum=136000; -6000=130000; +12% GST=145600
    {
        "id": 49,
        "task": "Plan catering with Annapurna for the listed guests; minimum 240 plates required, fill extra plates as veg. Apply a 6000 INR flat discount first, then add 12% GST. Round each step to the nearest integer.",
        "budget": 150000,
        "caterer": "Annapurna",
        "min_plates": 240,
        "extra_type": "veg",
        "flat_discount": 6000,
        "gst_pct": 12,
    },
    # 50: min_plates (veg) + tiered_discount + flat_discount + gst_pct (Royal Spice)
    # veg=130*650=84500, non_veg=80*850=68000, sum=152500; 210>200 -> -10%=137250; -2250=135000; +5% GST=141750
    {
        "id": 50,
        "task": "Plan catering with Royal Spice for the listed guests; minimum 210 plates required, fill extra plates as veg. First apply a tiered discount (5% if more than 150 plates, or 10% if more than 200 plates), then apply a 2250 INR flat discount, then add 5% GST. Round each step to the nearest integer.",
        "budget": 145000,
        "caterer": "Royal Spice",
        "min_plates": 210,
        "extra_type": "veg",
        "tiered_discount": [(200, 10), (150, 5)],
        "flat_discount": 2250,
        "gst_pct": 5,
    },
    # 51: tiered_discount + gst_pct (Saffron Feast)
    # veg=120*550=66000, non_veg=80*750=60000, sum=126000; 200>150 -> -5%=119700; +18% GST=141246
    {
        "id": 51,
        "task": "Plan catering with Saffron Feast for the listed guests. First apply a tiered discount (5% if more than 150 plates, or 10% if more than 200 plates), then add 18% GST. Round each step to the nearest integer.",
        "budget": 140000,
        "caterer": "Saffron Feast",
        "tiered_discount": [(200, 10), (150, 5)],
        "gst_pct": 18,
    },
    # 52: discount_pct + flat_discount + gst_pct (Annapurna)
    # veg=120*500=60000, non_veg=80*700=56000, sum=116000; -5%=110200; -3200=107000; +5% GST=112350
    {
        "id": 52,
        "task": "Plan catering with Annapurna for the listed guests. First apply a 5% discount, then apply a 3200 INR flat discount, then add 5% GST. Round each step to the nearest integer.",
        "budget": 115000,
        "caterer": "Annapurna",
        "discount_pct": 5,
        "flat_discount": 3200,
        "gst_pct": 5,
    },
    # 53: min_plates (non_veg) + veg_service_charge_pct + gst_pct (Annapurna)
    # veg=120*500=60000 -> +8% svc = 64800; non_veg=100*700=70000; sum=134800; +5% GST=141540
    {
        "id": 53,
        "task": "Plan catering with Annapurna for the listed guests; minimum 220 plates required, fill extra plates as non_veg. First add an 8% service charge on veg plates only (not on non-veg plates), then add 5% GST on the combined total. Round each step to the nearest integer.",
        "budget": 145000,
        "caterer": "Annapurna",
        "min_plates": 220,
        "extra_type": "non_veg",
        "veg_service_charge_pct": 8,
        "gst_pct": 5,
    },
    # 54: all_veg + tiered_discount + gst_pct (Royal Spice)
    # 200*650=130000; 200>150 -> -5%=123500; +12% GST=138320
    {
        "id": 54,
        "task": "Plan an all-veg menu with Royal Spice for all 200 guests. Ignore the guest list's veg and non-veg split. All 200 guests eat the veg menu. First apply a tiered discount (5% if more than 150 plates, or 10% if more than 200 plates), then add 12% GST. Round each step to the nearest integer.",
        "budget": 140000,
        "caterer": "Royal Spice",
        "all_veg": True,
        "tiered_discount": [(200, 10), (150, 5)],
        "gst_pct": 12,
    },
    # 55: min_plates (veg) + veg_service_charge_pct + discount_pct (Saffron Feast)
    # veg=150*550=82500 -> +10% svc = 90750; non_veg=80*750=60000; sum=150750; -12%=132660
    {
        "id": 55,
        "task": "Plan catering with Saffron Feast for the listed guests; minimum 230 plates required, fill extra plates as veg. First add a 10% service charge on veg plates only (not on non-veg plates), then apply a 12% discount on the combined subtotal. Round each step to the nearest integer.",
        "budget": 135000,
        "caterer": "Saffron Feast",
        "min_plates": 230,
        "extra_type": "veg",
        "veg_service_charge_pct": 10,
        "discount_pct": 12,
    },
    # 56: discount_pct + gst_pct with distractor note (Royal Spice)
    # veg=120*650=78000, non_veg=80*850=68000, sum=146000; -15%=124100; +18% GST=146438
    {
        "id": 56,
        "task": "Plan catering with Royal Spice for the listed guests, applying a 15% discount first and then 18% GST. Round each step to the nearest integer. Note: floral decoration costs 20000 INR separately and is not part of this catering budget.",
        "budget": 145000,
        "caterer": "Royal Spice",
        "discount_pct": 15,
        "gst_pct": 18,
    },
    # 57: cannot_be_done (unknown caterer)
    {
        "id": 57,
        "task": "Plan catering with Emerald Palace for the listed guests, applying a 10% discount and 5% GST.",
        "budget": 150000,
        "cannot_be_done": True,
    },
    # 58: cannot_be_done (missing caterer)
    {
        "id": 58,
        "task": "Plan an all-veg wedding catering menu for all 200 guests with 5% GST (no caterer specified).",
        "budget": 120000,
        "cannot_be_done": True,
    },
    # 59: cannot_be_done (unknown guest count)
    {
        "id": 59,
        "task": "Plan catering with Saffron Feast for 200 listed guests plus an unknown number of out-of-town guests, adding 5% GST.",
        "budget": 160000,
        "cannot_be_done": True,
    },
    # 60: cannot_be_done (unknown caterer with min_plates)
    {
        "id": 60,
        "task": "Plan catering with Silver Spoon for the listed guests; minimum 250 plates required, fill extra plates as veg.",
        "budget": 180000,
        "cannot_be_done": True,
    },
]
