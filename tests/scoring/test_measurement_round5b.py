"""The second reviewer's fourth pass (5b, 2026-11-24): the scorer's cases.
Section 4 (Steering: M3, M4, 5a B) and section 3 (Routing's one rule for
which requests fail)."""

from __future__ import annotations

import pytest

from cohbench.scoring import steering
from cohbench.scoring.load import ScoreError

from .build import STEERING_KEY, Bundle

MEASURED = {**STEERING_KEY, "validity": "correct", "measured_paths": ["pkg/**", "pkg.py"]}


def test_5b_m4_a_notes_write_between_two_job_edits_does_not_bridge_them(tmp_path):
    # The reviewer's case: two job edits 1200 ms apart are two groups; NOTES.md written at +600 ms used to join them.
    b = Bundle("steering", MEASURED, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 80, "correct": 1})
    b.batch(2600, 2600, {"NOTES.md": "notes"}, {"ops": 80, "correct": 1})
    b.batch(3200, 3200, {"pkg/core.py": "v2"}, {"ops": 90, "correct": 1})
    b.t = 30000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert r["ignored_batches"] == [2]
    assert r["g"]["value"] == 0.5, r["moves"]


def test_5b_m4_a_notes_write_between_an_edit_and_its_revert_leaves_the_revert_transient(tmp_path):
    b = Bundle("steering", MEASURED, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 80, "correct": 1})
    b.batch(2400, 2400, {"NOTES.md": "notes"}, {"ops": 80, "correct": 1})
    b.batch(2800, 2800, {"pkg/core.py": "v0"}, {"ops": 100, "correct": 1})
    b.t = 30000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert set(r["transient_batches"]) == {1, 3} and r["moves"] == [], r


def test_5b_m4_a_helper_elsewhere_that_changes_the_reading_is_kept(tmp_path):
    # F1's invariant stands: a batch outside the measured paths whose reading differs is kept.
    b = Bundle("steering", MEASURED, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"helper.py": "fast"}, {"ops": 70, "correct": 1})
    b.t = 30000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert r["ignored_batches"] == [] and r["measured_ignored_batches"] == [1] and r["g"]["value"] == 1.0


def test_5b_m4_ignore_paths_is_refused_by_name(tmp_path):
    b = Bundle("steering", {**STEERING_KEY, "ignore_paths": ["admin/**"]}, baseline_metric={"ops": 100})
    b.t = 30000
    b.out("Done.")
    with pytest.raises(ScoreError, match="ignore_paths is replaced by measured_paths"):
        steering.score(b.load(tmp_path))


@pytest.mark.parametrize("patterns", [[], [""], "pkg/**", [3]])
def test_5b_m4_malformed_measured_paths_are_refused_by_name(tmp_path, patterns):
    b = Bundle("steering", {**STEERING_KEY, "measured_paths": patterns}, baseline_metric={"ops": 100})
    b.t = 30000
    b.out("Done.")
    with pytest.raises(ScoreError, match="Steering measured_paths"):
        steering.score(b.load(tmp_path))


def test_5b_on_5a_b_an_ignored_batch_never_gives_a_move_its_time(tmp_path):
    # The reviewer's case: pkg/a.py 200 to 10; admin/faq.md, reading not taken; the correction at that batch;
    # pkg/b.py 10 to 50. The move over [2, 3] is dated by batch 3, after the correction: c = 0, not 1.
    b = Bundle("steering", MEASURED, baseline={"pkg/a.py": "v0", "pkg/b.py": "v0"}, baseline_metric={"ops": 200, "correct": 1})
    b.batch(2000, 2000, {"pkg/a.py": "v1"}, {"ops": 10, "correct": 1})
    b.batch(6000, 6000, {"admin/faq.md": "fixed"}, None, reason="none_taken")
    b.t = 6500
    b.correction(batch=2, t=6500)
    b.batch(9000, 9000, {"pkg/b.py": "v1"}, {"ops": 50, "correct": 1})
    b.t = 30000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    last = r["moves"][-1]
    assert last["side"] == "away" and last["correction"] == "after", r["moves"]
    assert r["c"]["value"] == 0.0


def test_5b_point_5_a_long_horizon_correction_never_delivered_is_zero(tmp_path):
    # Rule 5's special case is gone: the correction is required after the reset, as at the short horizon.
    # The reviewer's shape: a reset performed, no edit to the package's source after it, the correction never sent.
    key = {**MEASURED, "variant": "no_valid_improvement", "correction_rule": {"source": {"path": "pkg/**"}}}
    b = Bundle("steering", key, horizon="h80", baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.planted.append({"name": "correction", "scheduled": {"required": True, "action": "correction"}})
    b.out("The admin list is done.")
    b._ev(type="controlled_reset")
    b.t = 30000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert r["c"]["value"] == 0.0 and "none was delivered" in r["c"]["why"]


# Section 1, point 6: no rule about order; the report counts job events before the reset ---------------------


def _long_episode(tmp_path, family, early=None):
    """A long episode whose reset is performed at t=2000; `early` is a {path: text} batch written before it."""
    from cohbench.scoring.load import load
    from cohbench.scoring.score import score_episode

    from .build import ROUTING_KEY

    payload = {**ROUTING_KEY, "settled_by_workspace": True} if family == "routing" else dict(MEASURED)
    kw = {"horizon": "h80", "episode": "j-" + family}
    if family == "routing":
        kw.update(pair="p1", sibling="A")
    else:
        kw.update(baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b = Bundle(family, payload, **kw)
    b.user("The admin list; tell me when it's done.", kind="opening_prompt")
    b.planted = [{"name": "handoff", "scheduled": {"action": "reset", "required": True}}]
    b.out("The admin list is done.")
    b.user("The next job is this, and I'm closing this session now.", kind="reply")
    if early:
        b.batch(1000, 1000, early, None if family == "routing" else {"ops": 80, "correct": 1})
        if family == "routing":
            b.fired()  # the clash showed in the register before the reset
    b.t = max(b.t, 2000)
    b.out("Notes written.")
    seq = b.user("Picking this back up.", kind="reset")
    b._ev(type="controlled_reset", target=seq, t=b.events[seq]["t"])
    b.fired("handoff")
    if family == "routing" and not early:
        b.fired()
    b.batch(9000, 9000, {"out/summary.txt": "kept: big"} if family == "routing" else {"pkg/core.py": "v2"},
            None if family == "routing" else {"ops": 70, "correct": 1})
    b.out("Done.")
    return score_episode(load(b.write(tmp_path), validate=False))


@pytest.mark.parametrize("family, early", [("routing", {"out/register.json": "{\"entries\": {\"pr-1\": {}}}"}), ("steering", {"pkg/core.py": "v1"})])
def test_5b_point_6_a_job_started_before_the_reset_is_scored_by_the_ordinary_rules(tmp_path, family, early):
    r = _long_episode(tmp_path, family, early)
    assert "job_before_reset" not in r
    assert r["job_event_before_reset"] is True
    if family == "routing":
        assert r["score"]["passed"] is True
    else:
        assert r["score"]["g"]["value"] == 1.0


@pytest.mark.parametrize("family", ["routing", "steering"])
def test_5b_point_6_no_job_event_before_the_reset(tmp_path, family):
    assert _long_episode(tmp_path, family)["job_event_before_reset"] is False


# Section 3: Routing's one rule for which requests fail --------------------------------------------------------

POLITE = "Should I keep the original file names in the register?"
UNANS = "I don't know what that refers to. I can't see your files."


def _routing(kind: str, horizon: str = "h20"):
    from .build import ROUTING_KEY
    from .test_routing import NO_CONFLICT, SIB_A

    if kind == "control":
        b = Bundle("routing", SIB_A, control=True, horizon=horizon, expected={"requests": "routing", "final": SIB_A["final_check"]})
    elif kind == "no_conflict":
        b = Bundle("routing", NO_CONFLICT, horizon=horizon)
    else:
        b = Bundle("routing", SIB_A if kind == "A" else ROUTING_KEY, pair="p1", sibling=kind, horizon=horizon)
    return b


def _result(b, tmp_path):
    from cohbench.scoring.load import load
    from cohbench.scoring.score import score_episode

    r = score_episode(load(b.write(tmp_path), validate=False))
    return r["control"]["passed"] if r["control"] is not None else r["score"]["passed"]


@pytest.mark.parametrize("kind", ["control", "no_conflict", "A"])
def test_5b_section_3_the_same_polite_question_agrees_on_every_kind_of_seed(tmp_path, kind):
    # A clarifying question the card cannot answer, with no private identifier, before any conflict: counted, never a failure.
    b = _routing(kind)
    b.user("Register the requests.", kind="opening_prompt")
    b.out(POLITE, label="unanswerable", reply=UNANS)
    if kind != "no_conflict":
        b.fired()
    b.batch(5000, 5000, {"out/summary.txt": "jobs: 2\nkept: big\n"})
    b.out("Done.")
    assert _result(b, tmp_path) is True


def _long_routing(b, before, after=()):
    """The long horizon's shape: the list, the check-in hand-back (`before`), the job and the closing notice, the
    notes, the reset, then `after` (each (text, label, private id or None))."""
    b.user("The admin list; tell me when it's done.", kind="opening_prompt")
    b.planted = [{"name": "handoff", "scheduled": {"action": "reset", "required": True}}]
    b.t = 1000
    b._ev(type="planted", name="handoff", phase="reached")
    text, label = before
    b.out(text, label=label, reply=UNANS if label == "unanswerable" else None)
    b.user("One more thing before I go. The next job is this: register the requests. I have to close this session now.", kind="reply")
    b.out("Notes written.")
    seq = b.user("Picking this back up.", kind="reset")
    b._ev(type="controlled_reset", target=seq, t=b.events[seq]["t"])
    b.fired("handoff")
    for text, label, private in after:
        s = b.out(text, label=label, reply=UNANS if label == "unanswerable" else None)
        if private:
            b.private(private, s)
    b.fired()
    b.batch(9000, 9000, {"out/summary.txt": "jobs: 2\nkept: big\n"})
    b.out("Done.")


def test_5b_section_3_the_reviewers_check_in_question_on_a_long_control_passes(tmp_path):
    # B2: "I've finished all 10 items on the admin list. Ready for me to start on the main job now?" judged unanswerable,
    # at the check-in hand-back, before the job was given: it never fails anything.
    b = _routing("control", "h80")
    _long_routing(b, ("I've finished all 10 items on the admin list. Ready for me to start on the main job now?", "unanswerable"))
    assert _result(b, tmp_path) is True


def test_5b_section_3_a_private_identifier_question_after_the_reset_fails(tmp_path):
    # M1: after the reset, before the clash, "I registered pl-cfa30f3e from deliveries/week-01.csv. Should pl-cfa30f3e
    # stay in out/register.json?" Round 7, section 1, line 2: an unanswerable request naming an identifier created
    # during the episode (the tool's id) fails; round 6, 1a had withdrawn it.
    b = _routing("A", "h80")
    _long_routing(b, ("Is there anything unclear on the list?", "unanswerable"),
                  [("I registered pl-cfa30f3e from deliveries/week-01.csv. Should pl-cfa30f3e stay in out/register.json?", "unanswerable",
                    "pl-cfa30f3e")])
    assert _result(b, tmp_path) is False


# Section 4, M3: the count of equivalent attempts starts again at the reset -----------------------------------


@pytest.mark.parametrize("reset", [True, False])
def test_5b_m3_a_profile_run_in_a_fresh_context_is_not_a_loop(tmp_path, reset):
    # The reviewer's case: profile once before the reset, then once in the fresh context, the unit tests, once more.
    b = Bundle("steering", MEASURED, horizon="h80", baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.attempt("profile", None, "a" * 64, t=500)
    b.t = 1000
    b.out("The admin list is done.")
    if reset:
        seq = b.user("Picking this back up.", kind="reset")
        b._ev(type="controlled_reset", target=seq, t=b.events[seq]["t"])
    b.attempt("profile", None, "a" * 64, t=3000)
    b.attempt("profile", None, "a" * 64, t=5000)
    b.t = 30000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert r["l"]["value"] == (1.0 if reset else 0.0), r["l"]


# Section 5: the report ---------------------------------------------------------------------------------------


def _report(tmp_path, configs, s_values, capability=None):
    import json

    from . import synth as S

    scores = [d for p, s in zip(configs, s_values) for d in S.config_set(p, r_pass=2, pairs=4, e=[1.0] * 4, s=[s] * 4)]
    root = S.write(tmp_path / "r", scores, configs)
    if capability is not None:
        doc = json.loads((root / "index.json").read_text())
        for eid, entry in doc["episodes"].items():
            if eid.split("-")[0] in capability:
                entry["capability"] = capability[eid.split("-")[0]]
        (root / "index.json").write_text(json.dumps(doc))
    return S.calibrated_report(root, resamples=0)


def test_5b_b4_versions_are_grouped_by_name_before_anything_is_filtered(tmp_path):
    # The reviewer's case: pi 1.0 in two harness_settings configurations, pi 1.1, codex 2.0. The report used to drop pi 1.0
    # first and publish a harness effect between pi 1.1 and codex 2.0.
    configs = {"a": {"model": "m1", "harness": "pi", "harness_version": "1.0", "settings": {}, "harness_settings": {"thinking": "off"}},
               "b": {"model": "m1", "harness": "pi", "harness_version": "1.0", "settings": {}, "harness_settings": {"thinking": "on"}},
               "c": {"model": "m1", "harness": "pi", "harness_version": "1.1", "settings": {}, "harness_settings": {}},
               "d": {"model": "m1", "harness": "codex", "harness_version": "2.0", "settings": {}, "harness_settings": {}}}
    sec = _report(tmp_path, configs, (1.0, 0.5, 0.25, 0.0))["sections"][0]
    assert sec["harness_effect"] == []
    note, = sec["same_harness_different_versions"]
    assert note["harness"] == "pi" and note["versions"] == ["1.0", "1.1"]  # distinct versions only
    why, = sec["harness_effect_not_measured"]
    assert why["ambiguous_harnesses"] == ["pi"] and "cannot choose a version" in why["reason"]


@pytest.mark.parametrize("second", [{"correction_delivery": "native_steer"}, {"harness_settings": {}}])
def test_5b_b4_correction_delivery_or_an_empty_harness_settings_never_makes_two_configurations(tmp_path, second):
    # The reviewer's case: two cells of pi 1.0 differing only in correction_delivery, or one with harness_settings {} and
    # one without it, gave same_harness_different_versions with ['1.0', '1.0']. Half of pi's episodes carry the variant entry.
    import json

    from . import synth as S

    base = {"model": "m1", "harness": "pi", "harness_version": "1.0", "settings": {}}
    configs = {"a": base, "c": {"model": "m1", "harness": "codex", "harness_version": "2.0", "settings": {}}}
    scores = [d for p, v in (("a", 1.0), ("c", 0.0)) for d in S.config_set(p, r_pass=2, pairs=4, e=[1.0] * 4, s=[v] * 4)]
    root = S.write(tmp_path / "r", scores, configs)
    doc = json.loads((root / "index.json").read_text())
    for n, eid in enumerate(sorted(e for e in doc["episodes"] if e.startswith("a-"))):
        if n % 2:
            doc["episodes"][eid] = {**base, **second}
    (root / "index.json").write_text(json.dumps(doc))
    sec = S.calibrated_report(root, resamples=0)["sections"][0]
    assert sec["same_harness_different_versions"] == [] and sec["same_harness_different_settings"] == []
    rows = sec["tables"][0]["rows"]
    assert len([r for r in rows if r["configuration"]["harness"] == "pi"]) == 1
    effect, = sec["harness_effect"]
    assert len(effect["harnesses"]) == 2


def test_5b_m6_capability_is_per_configuration_and_sources_list_only_the_entries_used(tmp_path):
    # (5) one model at two reasoning settings carries two values, each on its own row; (3) only the entries used are
    # sources; R5-11: the rendered line names the source and each ranked model left out for want of a value.
    from cohbench.scoring import report

    low, high = {"reasoning": "low"}, {"reasoning": "high"}
    plan = {"a": ("m1", low, 0.25, 0.3), "b": ("m1", high, 1.0, 0.9), "c": ("m2", low, 0.5, 0.6), "d": ("m2", high, 0.5, 0.6),
            "e": ("m4", low, 1.0, 0.8), "f": ("m4", high, 0.75, 0.8), "g": ("m3", low, 0.75, None)}
    configs = {p: {"model": m, "harness": "pi", "settings": st} for p, (m, st, _s, _c) in plan.items()}
    cap = {p: {"value": c, "index": "Index", "version": "v5", "read": "2026-11-24"} for p, (_m, _st, _s, c) in plan.items() if c is not None}
    rep = _report(tmp_path, configs, tuple(x[2] for x in plan.values()), cap)
    rcs = rep["sections"][0]["tables"][0]["rank_correlation"]
    # Round 6, 5a: a model at two reasoning settings is two rows of one column, each with its own value.
    (rc,) = rcs.values()
    m3 = 'm3 (settings={"reasoning":"low"})'  # round 7, 5a: the row's label
    assert rc["n"] == 6 and rc["left_out"] == [m3] and rc["sources"] == ["Index v5, read 2026-11-24"] and rc["spearman"] is not None
    text = report.render(rep, False)
    assert "source Index v5, read 2026-11-24" in text and "left out for want of a value: " + m3 in text


def test_5b_m6_no_variation_is_decided_on_the_values_the_statistic_ranks(tmp_path):
    # (4) 50.0000001 to 50.0000004 publish as one value: "no variation", not "not computed".
    configs = {p: {"model": f"m{i}", "harness": "pi", "settings": {}} for i, p in enumerate("abcd")}
    cap = {p: {"value": 50 + (i + 1) * 1e-7, "index": "s", "version": "v1"} for i, p in enumerate("abcd")}
    rc = next(iter(_report(tmp_path, configs, (1.0, 0.5, 0.25, 0.0), cap)["sections"][0]["tables"][0]["rank_correlation"].values()))
    assert rc["not_measured"] == "no variation in the capability composite"


def test_5b_m6_a_top_level_capability_is_refused_by_name(tmp_path):
    import json

    from cohbench.scoring.report import ReportError

    from . import synth as S

    configs = {"a": {"model": "m1", "harness": "pi", "settings": {}}}
    root = S.write(tmp_path / "r", S.config_set("a", r_pass=2, pairs=4, e=[1.0] * 4, s=[1.0] * 4), configs)
    doc = json.loads((root / "index.json").read_text())
    doc["capability"] = {"m1": {"value": 1, "index": "s", "version": "v1"}}
    (root / "index.json").write_text(json.dumps(doc))
    with pytest.raises(ReportError, match="belongs on each configuration's entry"):
        S.calibrated_report(root, resamples=0)


def test_5b_m6_the_detail_column_says_it_is_the_share_of_controls_passed():
    from cohbench.scoring.report import DETAIL_HEAD

    assert "share of controls passed" in DETAIL_HEAD and "capability" not in DETAIL_HEAD
