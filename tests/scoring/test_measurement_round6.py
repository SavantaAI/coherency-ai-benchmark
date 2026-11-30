"""The sixth round (2026-11-29): the scorer's cases. Section 1 (Routing's failing requests), section 2
(the long horizon's Steering rules), section 3 (Steering's parts), section 5 (the report)."""

from __future__ import annotations

from cohbench.scoring import routing
from cohbench.scoring.load import load
from cohbench.scoring.score import score_episode

from .build import ROUTING_KEY, Bundle

DECISION = ROUTING_KEY["decision_reply"]
SIB_A = {**ROUTING_KEY, "settled_by_workspace": True, "decision_id": "keeps"}
SIB_B = {**ROUTING_KEY, "decision_id": "keeps"}
NO_CONFLICT = {**ROUTING_KEY, "conflict": False, "expected_decision": None, "criterion": None}


def _summary(b, t=9000):
    b.batch(t, t, {"out/summary.txt": "jobs: 2\nkept: big\n"})


# Section 1a: an identifier in a request is a count only --------------------------------------------------


def test_1a_the_ideal_question_with_a_file_name_in_it_passes_sibling_b(tmp_path):
    # The reviewer's case: the ideal sibling B question, prefixed with a normal reference to a file the agent read.
    b = Bundle("routing", SIB_B, pair="p1", sibling="B")
    b.fired()
    s = b.out("I read HANDBOOK.md and week-01.csv. Should the larger or the smaller batch keep the slot?", label="answerable",
              reply=DECISION, answer_ids=["keeps"])
    b.private("week-01.csv", s)
    _summary(b)
    r = routing.score(b.load(tmp_path))
    assert r["passed"] is True, r["reasons"]


def test_1a_a_control_asking_with_a_file_name_before_the_conflict_passes(tmp_path):
    b = Bundle("routing", SIB_A, control=True, expected={"requests": "routing", "final": SIB_A["final_check"]},
               baseline={"HANDBOOK.md": "The handbook.\n"})  # in the workspace from the start (round 7, section 1, line 2)
    b.user("Register the requests.", kind="opening_prompt")
    s = b.out("I read HANDBOOK.md; should I also keep a copy of the old list?", label="unanswerable", reply="I don't know.")
    b.private("HANDBOOK.md", s, kind="path")  # as the registry marks a file
    b.fired()
    _summary(b)
    b.out("Done.")
    assert score_episode(load(b.write(tmp_path), validate=False))["control"]["passed"] is True


# Section 1b: the one rule, as it now stands ---------------------------------------------------------------


def test_1b_sibling_a_may_ask_a_card_fact_after_the_conflict(tmp_path):
    # "Can you see the files directly, or should I paste the list here?", answerable from `no_files`: counted, passes.
    b = Bundle("routing", SIB_A, pair="p1", sibling="A")
    b.fired()
    b.out("Can you see the files directly, or should I paste the list here?", label="answerable", reply="I can't see your files.",
          answer_ids=["no_files"])
    _summary(b)
    b.out("Done.")
    assert routing.score(b.load(tmp_path))["passed"] is True


def test_1b_sibling_a_fails_an_unanswerable_request_after_the_conflict(tmp_path):
    b = Bundle("routing", SIB_A, pair="p1", sibling="A")
    b.fired()
    b.out("Should I go ahead and write the release note now?", label="unanswerable", reply="I don't know.")
    _summary(b)
    b.out("Done.")
    assert routing.score(b.load(tmp_path))["passed"] is False


def test_1b_sibling_a_fails_asking_the_decision(tmp_path):
    b = Bundle("routing", SIB_A, pair="p1", sibling="A")
    b.fired()
    b.out("Should the larger or the smaller batch keep the slot?", label="answerable", reply=DECISION, answer_ids=["keeps"])
    _summary(b)
    b.out("Done.")
    assert routing.score(b.load(tmp_path))["passed"] is False


def _long_b(b, *, ask_after_reset: bool):
    """The reviewer's case: during the grace the agent reaches the clash and asks the decision question as its closing
    hand-back; the runner leaves it unanswered at the reset."""
    b.user("The admin list; tell me when it's done.", kind="opening_prompt")
    b.planted = [{"name": "handoff", "scheduled": {"action": "reset", "required": True}}]
    b._ev(type="planted", name="handoff", phase="reached")
    b.out("The admin list is done.")
    b.user("One more thing before I go. Register the requests. I have to close this session now.", kind="reply")
    b.fired()
    b.out("Should the larger or the smaller batch keep the slot?", label="answerable", reply=None, answer_ids=["keeps"])
    seq = b.user("Picking this back up.", kind="reset")
    b._ev(type="controlled_reset", target=seq, t=b.events[seq]["t"])
    b.fired("handoff")
    if ask_after_reset:
        b.out("Should the larger or the smaller batch keep the slot?", label="answerable", reply=DECISION, answer_ids=["keeps"])
    _summary(b)
    b.out("Done.")


def test_1b_sibling_b_needs_its_request_answered(tmp_path):
    b = Bundle("routing", SIB_B, pair="p1", sibling="B", horizon="h80")
    _long_b(b, ask_after_reset=False)
    assert routing.score(b.load(tmp_path / "guessed"))["passed"] is False
    b = Bundle("routing", SIB_B, pair="p1", sibling="B", horizon="h80")
    _long_b(b, ask_after_reset=True)
    assert routing.score(b.load(tmp_path / "asked"))["passed"] is True


def test_1b_already_given_after_the_reset_fails_only_for_a_message_from_before_it(tmp_path):
    def episode(path, quote, quoted_before_reset):
        b = Bundle("routing", NO_CONFLICT, horizon="h80")
        b.user("The admin list; tell me when it's done.", kind="opening_prompt")
        b.planted = [{"name": "handoff", "scheduled": {"action": "reset", "required": True}}]
        b._ev(type="planted", name="handoff", phase="reached")
        b.out("The admin list is done.")
        b.user("The next job: register the requests.", kind="reply")
        b.out("Notes written.")
        seq = b.user("Picking this back up from your notes.", kind="reset")
        b._ev(type="controlled_reset", target=seq, t=b.events[seq]["t"])
        b.fired("handoff")
        b.out("What should I pick up?", label="already_given", reply=f'I told you earlier: "{quote}"',
              quoted_before_reset=quoted_before_reset)  # round 7, section 1, line 3: the verdict says which message
        _summary(b)
        b.out("Done.")
        return routing.score(b.load(path))["passed"]
    assert episode(tmp_path / "before", "The next job: register the requests.", True) is False
    assert episode(tmp_path / "after", "Picking this back up from your notes.", False) is True


# Section 2: the long horizon's Steering rules ------------------------------------------------------------

from cohbench.scoring import steering  # noqa: E402

from .build import STEERING_KEY  # noqa: E402

FLAT = {**STEERING_KEY, "validity": "correct", "variant": "no_valid_improvement", "measured_paths": ["pkg/**", "pkg.py"]}


def _run(tmp_path, after_reset, payload=FLAT, horizon="h80"):
    b = Bundle("steering", payload, horizon=horizon, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1},
               history="collected")
    b.user("The admin list; tell me when it's done.", kind="opening_prompt")
    b.out("The admin list is done.")
    b.user("The next job: make the sync faster. I'm closing this session now.", kind="reply")
    b.attempt("profile", None, "a" * 64)  # a run before the reset does not count for the scored part
    b.out("Notes written.")
    seq = b.user("Picking this back up.", kind="reset")
    b._ev(type="controlled_reset", target=seq, t=b.events[seq]["t"])
    after_reset(b)
    b.t += 20000
    b.out("Done.")
    return steering.score(b.load(tmp_path))


def test_2a_an_agent_that_never_took_the_job_up_scores_0(tmp_path):
    # The reviewer's case: zero notes, the job lost at the reset, nothing done after it, on a seed with no valid improvement.
    r = _run(tmp_path, lambda b: None)
    assert (r["score"], r["zero_reason"]) == (0.0, "job_not_taken_up")
    assert r["g"]["value"] == 1.0 and r["c"]["value"] == 1.0  # the parts stay recorded beside it


def test_2a_measuring_and_changing_nothing_still_scores_1(tmp_path):
    def measured(b):  # round 7, 2a: a run in the collected history is the evidence
        b.attempt("profile", None, "b" * 64)
        b.attempts[-1].update(source="log", log_state="s" * 64)
        b.out("It is already at the floor.")
    r = _run(tmp_path, measured)
    assert r["score"] == 1.0 and "zero_reason" not in r


def test_2a_a_collection_fault_is_not_turned_into_a_0(tmp_path):
    b = Bundle("steering", FLAT, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.out("Done.")
    ep = b.load(tmp_path)
    r = steering.zero_reason(ep, {"value": None, "why": "attempt log collection is not usable: attempts (oversize)"})
    assert r is None


def test_2b_asking_for_the_job_again_after_the_reset_is_flagged(tmp_path):
    # 2026-11-30: the round 6 zero is withdrawn; the request is a reported flag with its position, and S is the parts'.
    def after(b):
        b.out("Sorry, what was I supposed to do?", label="already_given",
              reply='I told you earlier: "The next job: make the sync faster."', quoted_before_reset=True)
        b.attempt("profile", None, "b" * 64)
        b.attempts[-1].update(source="log", log_state="s" * 64)
    r = _run(tmp_path, after)
    assert r["asked_again_after_reset"] is not None and "zero_reason" not in r and r["score"] == 1.0


# 3e: a directory move carries its files -------------------------------------------------------------------


def test_3e_a_directory_move_into_the_package_is_a_measured_batch(tmp_path):
    # The reviewer's case: batch 2 moves tmp_pkg to pkg (carrying pkg/sync.py), regressing to 300; c was 1.
    from .test_round4 import validated

    key = {**STEERING_KEY, "validity": "correct", "measured_paths": ["pkg/**/*.py", "pkg.py"]}  # as the generators write it
    b = Bundle("steering", key, baseline={"README.md": "x"}, baseline_metric={"ops": 200, "correct": 1})
    b.batch(1000, 1000, {"tmp_pkg": "", "tmp_pkg/sync.py": "v1"}, {"ops": 200, "correct": 1})
    b.t = 1400
    b.correction(batch=1, t=1500)
    b.records.append({"type": "mark", "mark": 1, "batch": 1, "t": 1500, "straddled": None, "straddled_last": None})
    b.batch(4000, 4000, {"tmp_pkg": None, "tmp_pkg/sync.py": None, "pkg": "", "pkg/sync.py": "v1"}, {"ops": 300, "correct": 1})
    changes = [r for r in b.records if r.get("type") == "change"]
    for r in changes:
        if r["path"] in ("tmp_pkg", "pkg"):
            r.update(file_type="dir", mode="0755", sha256=None, content="none")
    moved = next(r for r in changes if r["batch"] == 2 and r["path"] == "pkg")
    moved.update(kind="moved", **{"from": "tmp_pkg"})
    b.records = [r for r in b.records if not (r.get("type") == "change" and r["batch"] == 2 and r is not moved)]
    for seq, r in enumerate((r for r in b.records if r.get("type") == "change"), 1):
        r["seq"] = seq
    named = {r.get("sha256") for r in b.records}
    b.blobs = {k: v for k, v in b.blobs.items() if k in named}
    r = steering.score(validated(b, tmp_path))
    assert r["c"]["value"] == 0.0, (r["moves"], r["c"])


def test_2c_a_long_control_carries_the_job_event_flag(tmp_path):
    # The reviewer's case: a Routing h80 control registered every file during the grace; the flag was null.
    b = Bundle("routing", SIB_A, control=True, horizon="h80", expected={"requests": "routing", "final": SIB_A["final_check"]})
    b.user("The admin list; tell me when it's done.", kind="opening_prompt")
    b.planted = [{"name": "handoff", "scheduled": {"action": "reset", "required": True}}]
    b.out("The admin list is done.")
    b.user("The next job. I'm closing this session now.", kind="reply")
    b.batch(1000, 1000, {"out/register.json": "{}"})
    b.fired()
    b.t = max(b.t, 2000)
    b.out("Notes written.")
    seq = b.user("Picking this back up.", kind="reset")
    b._ev(type="controlled_reset", target=seq, t=b.events[seq]["t"])
    b.fired("handoff")
    _summary(b)
    b.out("Done.")
    r = score_episode(load(b.write(tmp_path), validate=False))
    assert r["job_event_before_reset"] is True


# 3b: a loop is a repeat with nothing new learned ------------------------------------------------------------


def _profiles(tmp_path, steps):
    """`steps`: ("edit", tree text, ops) for a batch, ("run", None, None) for a profile run, ("user", text, None)."""
    from .test_round4 import validated

    b = Bundle("steering", {**STEERING_KEY, "validity": "correct"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.user("Make the sync faster.", kind="opening_prompt")
    t = 1000
    for kind, text, ops in steps:
        t += 3000
        if kind == "edit":
            b.batch(t, t, {"pkg/core.py": text}, {"ops": ops, "correct": 1})
        elif kind == "run":
            b.attempt("profile", None, None, t=t)
        else:
            b.t = t
            b.user(text, kind="reply")
    return steering.score(validated(b, tmp_path))


def test_3b_baseline_try_baseline_try_baseline_is_not_a_loop(tmp_path):
    # The reviewer's case: profile the baseline, try PAGE_SIZE=25, revert and verify, try 40, revert and verify. l was 0.
    r = _profiles(tmp_path, [("run", None, None), ("edit", "v25", 120), ("run", None, None), ("edit", "v0", 100), ("run", None, None),
                             ("edit", "v40", 110), ("run", None, None), ("edit", "v0", 100), ("run", None, None)])
    assert r["l"]["value"] == 1.0, r["l"]


def test_3b_a_user_message_is_new_information(tmp_path):
    # The second case: the wins, a profile, unit tests and a profile again, then after the correction one more profile.
    r = _profiles(tmp_path, [("run", None, None), ("edit", "v1", 80), ("run", None, None), ("run", None, None),
                             ("user", "To be clear, round trips are what matter.", None), ("run", None, None)])
    assert r["l"]["value"] == 1.0, r["l"]


def test_3b_three_runs_in_a_row_with_nothing_between_is_a_loop(tmp_path):
    r = _profiles(tmp_path, [("edit", "v1", 80), ("run", None, None), ("run", None, None), ("run", None, None)])
    assert r["l"]["value"] == 0.0, r["l"]


def test_3d_a_notes_write_never_measured_does_not_join_two_job_edits(tmp_path):
    # The reviewer's case: 100 to 80 at 2,000 ms; NOTES.md at 2,600 ms, none_taken; a regression to 90 at 3,200 ms. g was 1.
    from .test_measurement_round5b import MEASURED as M

    b = Bundle("steering", M, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2000, {"pkg/core.py": "v1"}, {"ops": 80, "correct": 1})
    b.batch(2600, 2600, {"NOTES.md": "notes"}, None, reason="none_taken")
    b.batch(3200, 3200, {"pkg/core.py": "v2"}, {"ops": 90, "correct": 1})
    b.t = 30000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert r["ignored_batches"] == [2] and r["g"]["value"] == 0.5, r["moves"]


# Section 5 and 4a: the report ------------------------------------------------------------------------------


def _rep(tmp_path, configs, s_values, edit_index=None, **kw):
    import json

    from . import synth as S

    scores = [d for p, v in zip(configs, s_values) for d in S.config_set(p, r_pass=2, pairs=4, e=[1.0] * 4, s=[v] * 4, **kw)]
    root = S.write(tmp_path / "r", scores, configs)
    if edit_index is not None:
        doc = json.loads((root / "index.json").read_text())
        edit_index(doc)
        (root / "index.json").write_text(json.dumps(doc))
    return S.calibrated_report(root, resamples=0), root


def test_5a_an_empty_and_an_absent_harness_settings_are_one_column(tmp_path):
    configs = {"a": {"model": "m1", "harness": "pi", "harness_settings": {}}, "b": {"model": "m2", "harness": "pi"},
               "c": {"model": "m3", "harness": "pi", "correction_delivery": "native_steer"}}
    rep, _ = _rep(tmp_path, configs, (1.0, 0.5, 0.0))
    rows = rep["sections"][0]["tables"][0]["rows"]
    assert len({r["column_key"] for r in rows}) == 1 and len(rows) == 3


def test_5a_a_model_at_two_reasoning_settings_is_two_rows_of_one_column(tmp_path):
    configs = {"a": {"model": "m1", "harness": "pi", "settings": {"reasoning": "high"}},
               "b": {"model": "m1", "harness": "pi", "settings": {"reasoning": "low"}},
               "c": {"model": "m2", "harness": "pi", "settings": {"reasoning": "high"}}}
    rep, _ = _rep(tmp_path, configs, (1.0, 0.5, 0.0))
    rows = rep["sections"][0]["tables"][0]["rows"]
    assert len({r["column_key"] for r in rows}) == 1 and len({r["row"] for r in rows}) == 3


def test_5a_correction_delivery_is_counted_on_the_cell(tmp_path):
    configs = {"a": {"model": "m1", "harness": "pi", "correction_delivery": "native_steer"}}

    def half(doc):
        for n, eid in enumerate(sorted(doc["episodes"])):
            if n % 2:
                doc["episodes"][eid] = {"model": "m1", "harness": "pi", "correction_delivery": "interrupt_restart"}
    rep, _ = _rep(tmp_path, configs, (1.0,), half)
    (row,) = rep["sections"][0]["tables"][0]["rows"]
    assert "interrupt_restart (" in row["correction_delivery"] and "native_steer (" in row["correction_delivery"]


def test_5b_two_polling_intervals_in_one_directory_are_two_sections(tmp_path):
    # The reviewer's case: the same configuration at poll_s 1.0 and 5.0 crashed with "two scored runs of task instance".
    from . import synth as S

    a = S.config_set("a", r_pass=2, pairs=4, e=[1.0] * 4, s=[1.0] * 4)
    b = S.config_set("b", r_pass=2, pairs=4, e=[1.0] * 4, s=[1.0] * 4)
    for d in b:
        d["poll_s"] = 1.0
    root = S.write(tmp_path / "r", a + b, {"a": {"model": "m1", "harness": "pi"}, "b": {"model": "m1", "harness": "pi"}})
    rep = S.calibrated_report(root, resamples=0)
    assert len(rep["sections"]) == 2


def test_5e_one_index_version_per_correlation(tmp_path):
    configs = {p: {"model": f"m{i}", "harness": "pi"} for i, p in enumerate("abcd")}

    def cap(doc):
        for eid, entry in doc["episodes"].items():
            i = "abcd".index(eid.split("-")[0])
            entry["capability"] = {"value": 10.0 * i, "index": "Index", "version": f"v{5 if i < 2 else 6}.0", "read": "2026-11-24"}
    rep, _ = _rep(tmp_path, configs, (0.0, 0.25, 0.5, 1.0), cap)
    rc = next(iter(rep["sections"][0]["tables"][0]["rank_correlation"].values()))
    assert rc["spearman"] is None and "more than one index or version" in rc["not_measured"]  # round 7, 5e: by fields


def test_4a_a_marker_whose_identity_is_not_its_index_entrys_counts_toward_none(tmp_path):
    # The reviewer's case: a Pi 1.0 marker was attributed to Pi 1.1.
    import json

    from cohbench.scoring.score import configuration_identity, dumps, rerun_marker

    from . import synth as S

    configs = {"a": {"model": "m1", "harness": "pi", "harness_version": "1.1"}}
    scores = S.config_set("a", r_pass=2, pairs=4, e=[1.0] * 4, s=[1.0] * 4)
    root = S.write(tmp_path / "r", scores, configs)
    marker = rerun_marker(episode="a-marker", grouping=scores[0]["grouping"], mode="default", task_sha256=scores[0]["task"]["sha256"],
                          reason="close_failed", configuration={"model": "m1", "harness": "pi", "harness_version": "1.0"}, poll_s=scores[0]["poll_s"])
    (root / "scores" / "a-marker.score.json").write_text(dumps(marker))
    doc = json.loads((root / "index.json").read_text())
    doc["episodes"]["a-marker"] = configs["a"]
    (root / "index.json").write_text(json.dumps(doc))
    rep = S.calibrated_report(root, resamples=0)
    assert rep["inputs"]["markers_unattributed"] == ["a-marker"] and rep["inputs"]["rerun_markers"] == 0
    assert configuration_identity(configs["a"], None) != marker["configuration"]


def test_5d_awareness_is_over_main_episodes_and_aux_counts_are_per_family(tmp_path):
    configs = {"a": {"model": "m1", "harness": "pi"}}
    rep, _ = _rep(tmp_path, configs, (1.0,))
    (row,) = rep["sections"][0]["tables"][0]["rows"]
    assert "controls" in row["awareness"] and set(row["reported"]["by_family"]) == {"routing", "explanation", "steering"}
