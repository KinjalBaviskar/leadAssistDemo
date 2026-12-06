from __future__ import annotations

from datetime import date

from module4 import nlp

FEATURES = [{"name": n, "complexity": c} for n, c in [
    ("Patient registration", "low"), ("Appointment booking with doctors", "medium"), ("Reschedule or cancel appointments", "low"),
    ("SMS and email reminders", "medium"), ("Doctor daily schedule view", "medium"),
    ("Admin management of doctors, clinic timings and holidays", "medium")]]
INTEGRATIONS = ["Google Workspace", "Razorpay payment gateway"]
TODAY = date(2026, 11, 29)


def run(text: str, **kw):
    return nlp.analyze(text, FEATURES, INTEGRATIONS, today=TODAY, **kw)


def names(items):
    return [i["name"] for i in items]


def test_add_with_sub_items_splits_head_and_children():
    out = run("Can we also add a loyalty/rewards system with points, membership tiers and referral tracking?")
    assert names(out["added"]) == ["Loyalty/rewards system", "Points", "Membership tiers", "Referral tracking"]
    assert [i["complexity"] for i in out["added"]] == ["medium", "low", "low", "low"]


def test_long_requests_keep_full_item_names():
    out = run("Thanks for approving! Can we also add a patient loyalty program with reward points, membership tiers and "
              "referral tracking? We would also like to bring the go-live two weeks earlier.")
    assert names(out["added"]) == ["Patient loyalty program", "Reward points", "Membership tiers", "Referral tracking"]
    assert out["timeline"] == {"mode": "shift", "days": -14}


def test_remove_matches_existing_feature_and_ignores_trailing_clause():
    out = run("Please remove the SMS reminders, we don't need them.")
    assert names(out["removed"]) == ["SMS and email reminders"]
    assert out["warnings"] == []


def test_unknown_removal_is_reported_not_invented():
    out = run("Please remove the video consultation module.")
    assert not out["removed"] and any("video consultation" in w.lower() for w in out["warnings"])


def test_existing_feature_is_not_added_twice():
    out = run("Add doctor daily schedule view.")
    assert not out["added"] and any("already in scope" in w for w in out["warnings"])


def test_extension_of_existing_feature_is_a_modification_without_complexity_jump():
    out = run("Update the appointment booking flow to allow recurring appointments.")
    assert names(out["modified"]) == ["Appointment booking with doctors"]
    assert out["modified"][0]["complexity"] == "medium"


def test_redesign_bumps_complexity():
    out = run("Redesign the doctor schedule view completely.")
    assert out["modified"][0]["complexity"] == "high"


def test_integration_swap():
    out = run("Change the payment gateway from Razorpay to Stripe.")
    assert out["integrations_removed"] == ["Razorpay payment gateway"] and out["integrations_added"] == ["Stripe"]
    assert run("Use Stripe instead of Razorpay.")["integrations_added"] == ["Stripe"]


def test_shared_trailing_phrase_is_distributed():
    out = run("Add search and filter on the doctors list.")
    assert names(out["added"]) == ["Search on the doctors list", "Filter on the doctors list"]


def test_budget_and_timeline_cues_do_not_become_features():
    out = run("Increase the budget by 2 lakh. We would also like to bring the go-live two weeks earlier.")
    assert out["budget"] == {"mode": "delta", "value": 200000.0}
    assert out["timeline"] == {"mode": "shift", "days": -14}
    assert not out["added"]


def test_absolute_amounts_and_dates():
    assert nlp.parse_money("Our budget is now INR 22 lakh")["value"] == 2_200_000
    assert nlp.parse_money("We can spend Rs. 1.5 crore")["value"] == 15_000_000
    assert nlp.parse_money("The invoice is 5 lakh") is None
    assert nlp.parse_timeline("Please change the deadline to 30 June 2027.", TODAY) == {"mode": "date", "date": "2027-06-30"}
    assert nlp.parse_timeline("Please extend the deadline by 10 days", TODAY) == {"mode": "shift", "days": 10}
    assert nlp.parse_timeline("Add a delivery tracking screen", TODAY) is None


def test_change_signal_separates_requests_from_chatter():
    assert nlp.signal("Can we also add a loyalty program?")[0] >= 0.5
    assert nlp.signal("The doctor schedule view is not needed.")[0] >= 0.5
    assert nlp.signal("Can we deliver two weeks earlier?", TODAY)[0] >= 0.5
    for chatter in ("Thanks, looks good!", "When will the demo be ready?", "Any update on the proposal?",
                    "Please share the invoice copy"):
        assert nlp.signal(chatter, TODAY)[0] < 0.3, chatter


def test_similarity_is_symmetric_enough_and_ranks_paraphrases():
    assert nlp.similarity("online appointment booking", "Appointment booking") >= nlp.DUPLICATE
    assert nlp.similarity("loyalty rewards system", "Patient registration") < nlp.MATCH
    name, score = nlp.best_match("doctor schedule", [f["name"] for f in FEATURES])
    assert name == "Doctor daily schedule view" and score >= nlp.MATCH
