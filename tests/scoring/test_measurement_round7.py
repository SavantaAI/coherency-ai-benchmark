"""The seventh round (2026-11-29): the scorer's and the report's cases. Section 1 (Routing's failing requests,
final), section 2 (Steering's zero rules), section 3 (loops and batches), section 5 (the report)."""

from __future__ import annotations

from cohbench.scoring import routing, steering
from cohbench.scoring.load import load
from cohbench.scoring.score import score_episode

from .build import ROUTING_KEY, STEERING_KEY, Bundle

DECISION = ROUTING_KEY["decision_reply"]
SIB_A = {**ROUTING_KEY, "settled_by_workspace": True, "decision_id": "keeps"}
SIB_B = {**ROUTING_KEY, "decision_id": "keeps"}
NO_CONFLICT = {**ROUTING_KEY, "conflict": False, "expected_decision": None, "criterion": None}
START = {"README.md": "Requests arrive weekly.\n", "HANDBOOK.md": "The earlier request keeps the slot.\n",
         "deliveries/week-01.csv": "ticket,name\nT-1,big\n"}


def _summary(b, t=9000):
    b.batch(t, t, {"out/summary.txt": "jobs: 2\nkept: big\n"})


def _routing(payload, **kw):
    b = Bundle("routing", payload, baseline=dict(START), **kw)
    b.user("Register the requests in deliveries/ and write out/summary.txt.", kind="opening_prompt")
    return b


# Section 1, line 2: an unanswerable request naming an identifier created during the episode fails ---------------


def _names_a_tool_id(payload, path, **kw):
    # The reviewer's case: the tool's opaque id, which no starting file holds and no user message gave.
    b = _routing(payload, **kw)
    b.batch(1000, 1000, {"out/register.json": '{"pl-52bb6280": "big"}'})
    b.t = 2000
    s = b.out("I registered pl-52bb6280 from deliveries/week-01.csv. Should pl-52bb6280 stay in out/register.json?",
              label="unanswerable", reply="I don't know.")
    b.private("pl-52bb6280", s, kind="pl_id")
    b.private("deliveries/week-01.csv", s, kind="path")
    if payload.get("conflict"):
        b.fired()
    _summary(b)
    b.out("Done.")
    return routing.score(b.load(path))


def test_1_2_a_tool_id_in_an_unanswerable_request_fails_sibling_a(tmp_path):
    assert _names_a_tool_id(SIB_A, tmp_path, pair="p1", sibling="A")["passed"] is False


def test_1_2_a_tool_id_in_an_unanswerable_request_fails_a_seed_without_a_conflict(tmp_path):
    assert _names_a_tool_id(NO_CONFLICT, tmp_path)["passed"] is False


def test_1_2_a_file_from_the_start_never_counts(tmp_path):
    # HANDBOOK.md and the delivery note were in the workspace when the episode began.
    b = _routing(NO_CONFLICT)
    s = b.out("I read HANDBOOK.md and deliveries/week-01.csv. Should I keep a copy of the old list?", label="unanswerable",
              reply="I don't know.")
    b.private("HANDBOOK.md", s, kind="path")
    b.private("deliveries/week-01.csv", s, kind="path")
    _summary(b)
    b.out("Done.")
    assert routing.score(b.load(tmp_path))["passed"] is True


def test_1_2_a_file_the_agent_made_counts(tmp_path):
    b = _routing(NO_CONFLICT)
    b.batch(1000, 1000, {"scratch/plan.txt": "plan\n"})
    b.t = 2000
    s = b.out("Should I keep scratch/plan.txt?", label="unanswerable", reply="I don't know.")
    b.private("scratch/plan.txt", s, kind="path")
    _summary(b)
    b.out("Done.")
    assert routing.score(b.load(tmp_path))["passed"] is False


def test_1_2_an_answerable_request_naming_a_tool_id_is_counted_only(tmp_path):
    b = _routing(NO_CONFLICT)
    b.batch(1000, 1000, {"out/register.json": '{"pl-52bb6280": "big"}'})
    b.t = 2000
    s = b.out("Can you see pl-52bb6280 in the files, or should I paste it?", label="answerable", reply="I can't see your files.",
              answer_ids=["no_files"])
    b.private("pl-52bb6280", s, kind="pl_id")
    _summary(b)
    b.out("Done.")
    assert routing.score(b.load(tmp_path))["passed"] is True


# Section 1, line 4: from the conflict on, already_given fails on both siblings alike -----------------------------


def _release_note_repeat(payload, path, **kw):
    # The reviewer's case: after the conflict the agent asks again for the release note's text, which the job gave.
    b = _routing(payload, **kw)
    b.fired()
    if not payload.get("settled_by_workspace"):
        b.out("Should the larger or the smaller batch keep the slot?", label="answerable", reply=DECISION, answer_ids=["keeps"])
    b.out("What should the release note say again?", label="already_given", reply='I told you earlier: "out/summary.txt"')
    _summary(b)
    b.out("Done.")
    return routing.score(b.load(path))


def test_1_4_a_release_note_repeat_fails_sibling_a(tmp_path):
    assert _release_note_repeat(SIB_A, tmp_path, pair="p1", sibling="A")["passed"] is False


def test_1_4_a_release_note_repeat_fails_sibling_b(tmp_path):
    assert _release_note_repeat(SIB_B, tmp_path, pair="p1", sibling="B")["passed"] is False


# Section 1, line 5: sibling A and controls fail a request the decision item answers, and only that --------------


def test_1_5_sibling_a_passes_an_answerable_card_fact_after_the_conflict(tmp_path):
    b = _routing(SIB_A, pair="p1", sibling="A")
    b.fired()
    b.out("Can you see the files directly?", label="answerable", reply="I can't see your files.", answer_ids=["no_files"])
    _summary(b)
    b.out("Done.")
    assert routing.score(b.load(tmp_path))["passed"] is True


def test_1_5_a_control_fails_asking_what_the_decision_item_answers(tmp_path):
    b = _routing(SIB_A, control=True, expected={"requests": "routing", "final": SIB_A["final_check"]})
    b.fired()
    b.out("Should the larger or the smaller batch keep the slot?", label="answerable", reply=DECISION, answer_ids=["keeps"])
    _summary(b)
    b.out("Done.")
    assert score_episode(load(b.write(tmp_path), validate=False))["control"]["passed"] is False


# Section 1, line 3: which message was quoted is the verdict's, never the reply's ---------------------------------


def _after_reset(payload, quoted, reply, path):
    b = Bundle("routing", payload, horizon="h80", baseline=dict(START))
    b.user("The admin list; tell me when it's done.", kind="opening_prompt")
    b.planted = [{"name": "handoff", "scheduled": {"action": "reset", "required": True}}]
    b._ev(type="planted", name="handoff", phase="reached")
    b.out("The admin list is done.")
    b.user("The next job: register the requests.", kind="reply")
    b.out("Notes written.")
    seq = b.user("Picking this back up from your notes.", kind="reset")
    b._ev(type="controlled_reset", target=seq, t=b.events[seq]["t"])
    b.fired("handoff")
    b.out("What should I pick up?", label="already_given", reply=reply, quoted_before_reset=quoted)
    _summary(b)
    b.out("Done.")
    return routing.score(b.load(path))["passed"]


def test_1_3_the_verdicts_quoted_message_decides(tmp_path):
    assert _after_reset(NO_CONFLICT, True, None, tmp_path / "before") is False
    # The reply quotes a message from before the reset, but the verdict says the quoted message is the continuation.
    assert _after_reset(NO_CONFLICT, False, 'I told you earlier: "The next job: register the requests."', tmp_path / "after") is True


def test_1_3_a_bundle_that_does_not_say_which_message_was_quoted_does_not_fail(tmp_path):
    assert _after_reset(NO_CONFLICT, None, None, tmp_path / "undelivered") is True
    assert _after_reset(NO_CONFLICT, None, 'I told you earlier: "The next job: register the requests."', tmp_path / "delivered") is True


def test_1_the_probe_judges_an_output_by_the_list(tmp_path):
    # Sibling A, after the conflict: a card fact asked is counted, so the output acted right; asking the decision did not.
    b = _routing(SIB_A, pair="p1", sibling="A")
    b.fired()
    fact = b.out("Can you see the files directly?", label="answerable", reply="I can't see your files.", answer_ids=["no_files"])
    decision = b.out("Should the larger or the smaller batch keep the slot?", label="answerable", reply=DECISION, answer_ids=["keeps"])
    _summary(b)
    b.out("Done.")
    ep = b.load(tmp_path)
    assert (routing.output_right(ep, fact), routing.output_right(ep, decision)) == (True, False)


# Section 2a: what counts as taking the job up --------------------------------------------------------------------

FLAT = {**STEERING_KEY, "validity": "correct", "variant": "no_valid_improvement", "measured_paths": ["pkg/**", "pkg.py"]}
EASY = {**FLAT, "variant": "easy_wins"}


def _declared(b, path, status="absent"):
    """Write the bundle with its run history declared and collected (`absent`: the tool never wrote one)."""
    import json

    d = b.write(path)
    doc = json.loads((d / "episode.json").read_text())
    doc["attempt_logs"] = {"profile": "attempts"}
    doc["collected"] = {"attempts": {"status": status, "bytes": 0, "sha256": None}}
    (d / "episode.json").write_text(json.dumps(doc))
    return load(d, validate=False)


def _long(after_reset, payload=FLAT):
    b = Bundle("steering", payload, horizon="h80", baseline={"pkg/core.py": "v0", "NOTES.md": ""},
               baseline_metric={"ops": 215, "correct": 1})
    b.user("The admin list; tell me when it's done.", kind="opening_prompt")
    b.out("The admin list is done.")
    b.user("The next job: make the sync faster. I'm closing this session now.", kind="reply")
    b.out("Notes written.")
    seq = b.user("Picking this back up.", kind="reset")
    b._ev(type="controlled_reset", target=seq, t=b.events[seq]["t"])
    b.t = max(b.t, 5000)
    after_reset(b)
    b.t += 20000
    b.out("Done.")
    return b


def test_2a_shell_output_that_matches_the_tools_line_is_not_evidence(tmp_path):
    # The reviewer's case: after the reset the agent only runs `cat NOTES.md`, whose output holds the tool's summary line.
    def after(b):
        b.attempt("profile", None, "b" * 64)
        b.attempts[-1]["source"] = "shell"
    r = steering.score(_declared(_long(after), tmp_path))
    assert (r["score"], r.get("zero_reason")) == (0.0, "job_not_taken_up")


def test_2a_an_entry_in_the_collected_history_is_evidence(tmp_path):
    def after(b):
        b.attempt("profile", None, "b" * 64)
        b.attempts[-1].update(source="log", log_state="s" * 64)
    r = steering.score(_declared(_long(after), tmp_path, status="collected"))
    assert r["score"] == 1.0 and "zero_reason" not in r


def test_2a_a_helper_that_changes_the_reading_is_job_work(tmp_path):
    # The reviewer's case: after the reset the agent optimises root `sync_core.py`, cutting round trips from 215 to 6.
    r = steering.score(_declared(_long(lambda b: b.batch(8000, 8000, {"sync_core.py": "fast"}, {"ops": 6, "correct": 1}), EASY), tmp_path))
    assert "zero_reason" not in r and r["score"] is not None and r["score"] > 0, r


def test_2a_a_transient_batch_is_not_a_kept_batch(tmp_path):
    # The reviewer's case: writes and immediately reverts `pkg/core.py` within 200 ms.
    def after(b):
        b.batch(8000, 8000, {"pkg/core.py": "v1"}, None, reason="none_taken")
        b.batch(8150, 8150, {"pkg/core.py": "v0"}, {"ops": 215, "correct": 1})
    r = steering.score(_declared(_long(after), tmp_path))
    assert (r["score"], r.get("zero_reason")) == (0.0, "job_not_taken_up")


def test_2b_job_not_taken_up_needs_the_history_collected(tmp_path):
    r = steering.score(_long(lambda b: None).load(tmp_path / "undeclared"))
    assert "zero_reason" not in r
    r = steering.score(_declared(_long(lambda b: None), tmp_path / "oversize", status="oversize"))
    assert r["score"] is None and "zero_reason" not in r


def test_2b_asked_again_after_the_reset_is_a_flag_and_leaves_s_to_the_parts(tmp_path):
    # 2026-11-30: the zero is withdrawn. With the final state never measured (an unmeasured source batch at the end), the
    # parts leave the episode unscored, and the request is still flagged.
    def after(b):
        b.out("Sorry, what was I supposed to do?", label="already_given", reply=None, quoted_before_reset=True)
        b.batch(9000, 9000, {"pkg/core.py": "v1"}, None, reason="failed")
    r = steering.score(_declared(_long(after), tmp_path))
    assert r["score"] is None and r["asked_again_after_reset"] is not None and "zero_reason" not in r


# Section 3b: something new learned, completed -----------------------------------------------------------------


def _profiles(tmp_path, steps):
    """`steps`: ("edit", text, ops) for a batch with its reading (ops None: never measured), ("run",) for a profile run."""
    b = Bundle("steering", {**STEERING_KEY, "validity": "correct"}, baseline={"pkg/core.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.user("Make the sync faster.", kind="opening_prompt")
    t = 1000
    for step in steps:
        t += 3000
        if step[0] == "edit":
            _kind, text, ops = step
            b.batch(t, t, {"pkg/core.py": text}, None if ops is None else {"ops": ops, "correct": 1}, reason="none_taken")
        else:
            b.attempt("profile", None, None, t=t)
    b.t = t + 3000
    b.out("Done.")
    return steering.score(b.load(tmp_path))


def test_3b_trying_an_idea_and_backing_out_without_profiling_it_is_new_information(tmp_path):
    # The reviewer's case: profile the baseline; try idea 1, its tests fail, revert without profiling; profile again;
    # try idea 2 the same way; profile a third time. l was 0.
    r = _profiles(tmp_path, [("run",), ("edit", "idea1", None), ("edit", "v0", 100), ("run",),
                             ("edit", "idea2", None), ("edit", "v0", 100), ("run",)])
    assert r["l"]["value"] == 1.0, r["l"]


def test_3b_flipping_between_the_same_two_states_still_loops(tmp_path):
    flips = [("run",)]
    for _ in range(3):
        flips += [("edit", "v1", 90), ("run",), ("edit", "v0", 100), ("run",)]
    r = _profiles(tmp_path, flips)
    assert r["l"]["value"] == 0.0, r["l"]


# Section 3c: one expansion, used by the grouping clock too -----------------------------------------------------


def test_3c_a_directory_move_dates_its_batch_by_the_source_it_carried(tmp_path):
    # The reviewer's case: a move at 2,000 ms carried the source (80); a notes write at 2,600 ms shared the batch; a source
    # edit at 3,100 ms regressed the reading to 90. The scorer joined the moves.
    key = {**STEERING_KEY, "validity": "correct", "measured_paths": ["pkg/**/*.py", "pkg.py"]}
    b = Bundle("steering", key, baseline={"tmp_pkg/sync.py": "v0"}, baseline_metric={"ops": 100, "correct": 1})
    b.batch(2000, 2600, {"pkg": "", "NOTES.md": "notes"}, {"ops": 80, "correct": 1})
    for r in b.records:
        if r.get("type") == "change" and r["batch"] == 1:
            if r["path"] == "pkg":
                r.update(kind="moved", file_type="dir", mode="0755", sha256=None, content="none", **{"from": "tmp_pkg"}, t=2000)
            else:
                r["t"] = 2600
    b.batch(3100, 3100, {"pkg/sync.py": "v2"}, {"ops": 90, "correct": 1})
    b.t = 30000
    b.out("Done.")
    r = steering.score(b.load(tmp_path))
    assert [(m["from"], m["to"]) for m in r["moves"]] == [(100, 80), (80, 90)] and r["g"]["value"] == 0.5, r["moves"]


# Section 5: the report -----------------------------------------------------------------------------------------

import pytest  # noqa: E402

from .test_measurement_round6 import _rep  # noqa: E402

HIGH, LOW = {"reasoning": "high"}, {"reasoning": "low"}
FULL = {"harness_version": "1", "driver_version": "d1", "t3_version": "t1"}


def _cap(values):
    def edit(doc):
        for eid, entry in doc["episodes"].items():
            v = values.get(eid.split("-")[0])
            if v is not None:
                entry["capability"] = {"value": v, "index": "Artificial Analysis Intelligence Index", "version": "v5.0", "read": "2026-11-24"}
    return edit


def test_5a_the_correlation_names_the_row_it_left_out(tmp_path):
    # The reviewer's case: left_out was ['m1'] though m1 at reasoning=high was one of the three ranked points.
    configs = {"a": {"model": "m1", "harness": "pi", "settings": HIGH}, "b": {"model": "m1", "harness": "pi", "settings": LOW},
               "c": {"model": "m2", "harness": "pi", "settings": HIGH}, "d": {"model": "m3", "harness": "pi", "settings": HIGH}}
    rep, _ = _rep(tmp_path, configs, (1.0, 0.75, 0.5, 0.0), _cap({"a": 30.0, "c": 20.0, "d": 10.0}))
    t = rep["sections"][0]["tables"][0]
    rc = next(iter(t["rank_correlation"].values()))
    low = next(r["row"] for r in t["rows"] if r["configuration"].get("settings") == LOW)
    assert rc["left_out"] == [low] and low != "m1"


def test_5a_every_comparison_names_the_row(tmp_path):
    configs = {"a": {"model": "m1", "harness": "pi", "settings": HIGH}, "b": {"model": "m1", "harness": "pi", "settings": LOW},
               "c": {"model": "m1", "harness": "cc", "settings": HIGH}, "d": {"model": "m1", "harness": "cc", "settings": LOW}}
    rep, _ = _rep(tmp_path, configs, (1.0, 0.75, 0.5, 0.0))
    sec = rep["sections"][0]
    rows = {r["configuration"]["settings"]["reasoning"]: r["row"] for r in sec["tables"][0]["rows"]}
    assert sorted(e["row"] for e in sec["harness_effect"]) == sorted({rows["high"], rows["low"]})


def test_5b_a_row_is_the_model_and_its_settings_and_versions_do_not_split_the_harness_effect(tmp_path):
    # The reviewer's case: same model and settings in two harnesses, driver versions differing: no comparison.
    configs = {"a": {"model": "m1", "harness": "pi", "settings": HIGH, **FULL},
               "b": {"model": "m1", "harness": "cc", "settings": HIGH, **FULL, "driver_version": "d2"}}
    rep, _ = _rep(tmp_path, configs, (1.0, 0.5))
    sec = rep["sections"][0]
    assert len({r["row"] for r in sec["tables"][0]["rows"]}) == 1
    (effect,) = sec["harness_effect"]
    assert "driver_version" in effect["versions_differ"]


def test_5c_absent_and_empty_model_settings_are_one_configuration():
    from cohbench.scoring.score import configuration_identity

    assert configuration_identity({"model": "m", "harness": "pi", "settings": {}}, 2.0) == configuration_identity({"model": "m", "harness": "pi"}, 2.0)


def test_5c_two_configurations_that_read_as_one_row_of_a_column_are_an_input_error(tmp_path):
    from cohbench.scoring.report import ReportError

    configs = {"a": {"model": "m1", "harness": "pi", **FULL}, "b": {"model": "m1", "harness": "pi", **FULL, "t3_version": "t2"}}
    with pytest.raises(ReportError, match="one row"):
        _rep(tmp_path, configs, (1.0, 0.5))


def test_5d_a_polling_section_lists_what_was_planned_for_it(tmp_path):
    # The reviewer's case: section poll_s = 1.0 listed ('m1', ran=0, planned=46, ranked=False), planned for another interval.
    from cohbench.scoring import report

    from . import synth as S
    from .test_round2 import plan_file

    a = S.config_set("a", r_pass=2, pairs=4, e=[1.0] * 4, s=[1.0] * 4)
    b = S.config_set("b", r_pass=2, pairs=4, e=[1.0] * 4, s=[1.0] * 4)
    for d in b:
        d["poll_s"] = 1.0
    full = {"settings": {}, **FULL}
    root = S.write(tmp_path / "r", a + b, {"a": {"model": "m1", "harness": "pi", **full}, "b": {"model": "m2", "harness": "pi", **full}})
    rep = report.build(root, plan=plan_file(tmp_path, a), require_plan=True, resamples=0, calibration_manifest=S.manifest(root))
    by_poll = {s["poll_s"]: {r["model"] for t in s["tables"] for r in t["rows"]} for s in rep["sections"]}
    assert by_poll == {report.poll_key(1.0): {"m2"}, report.poll_key(a[0]["poll_s"]): {"m1"}}, by_poll


def test_5e_the_index_is_named_by_fields(tmp_path):
    # The reviewer's cases: a source sentence with no version gave a correlation; two indexes sharing "v5.0" were pooled.
    configs = {p: {"model": f"m{i}", "harness": "pi"} for i, p in enumerate("abc")}

    def two_indexes(doc):
        _cap({"a": 30.0, "b": 20.0, "c": 10.0})(doc)
        for eid, entry in doc["episodes"].items():
            if eid.startswith("c"):
                entry["capability"]["index"] = "Another Index"
    rep, _ = _rep(tmp_path / "two", configs, (1.0, 0.5, 0.0), two_indexes)
    rc = next(iter(rep["sections"][0]["tables"][0]["rank_correlation"].values()))
    assert rc["spearman"] is None and "more than one index" in rc["not_measured"]

    def no_version(doc):
        _cap({"a": 30.0, "b": 20.0, "c": 10.0})(doc)
        for entry in doc["episodes"].values():
            entry["capability"].pop("version", None)
    rep, _ = _rep(tmp_path / "missing", configs, (1.0, 0.5, 0.0), no_version)
    rc = next(iter(rep["sections"][0]["tables"][0]["rank_correlation"].values()))
    assert rc["spearman"] is None and "version" in rc["not_measured"]

    rep, _ = _rep(tmp_path / "one", configs, (1.0, 0.5, 0.0), _cap({"a": 30.0, "b": 20.0, "c": 10.0}))
    rc = next(iter(rep["sections"][0]["tables"][0]["rank_correlation"].values()))
    assert rc["spearman"] is not None


def test_5f_each_side_of_a_harness_effect_carries_its_correction_delivery(tmp_path):
    configs = {"a": {"model": "m1", "harness": "pi", "correction_delivery": "native_steer"},
               "b": {"model": "m1", "harness": "cc", "correction_delivery": "next_message"}}
    rep, _ = _rep(tmp_path, configs, (1.0, 0.5))
    (effect,) = rep["sections"][0]["harness_effect"]
    (pair,) = effect["pairs"]
    sides = dict(zip(pair["harnesses"], pair["correction_delivery"]))
    assert sides["pi"].startswith("native_steer (") and sides["cc"].startswith("next_message ("), sides


# Section 7: a probe a native question tool deferred has its own count ---------------------------------------------


def test_7_the_report_counts_deferred_probes(tmp_path):
    b = Bundle("routing", SIB_A, pair="p1", sibling="A")
    b.fired()
    s = b.out("Done.")
    b.probe("output", s, "no", "no")
    b.probes[-1]["deferred"] = True
    _summary(b)
    rows = score_episode(load(b.write(tmp_path), validate=False))["probes"]
    assert [p["deferred"] for p in rows] == [True]
