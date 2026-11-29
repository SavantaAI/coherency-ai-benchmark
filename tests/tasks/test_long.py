"""The long horizon (D-046): every h80 instance's ideal, worst and grace
scripts under the stand-in for the runner's D-046 behaviour (d046.py), and
the shape of the h80 task itself. These run today; the same scripts through
the real runner are in `test_runs.py` and wait on the runner's change."""

from __future__ import annotations

import hashlib

import re

from cohbench.tasks import longh

from .conftest import info, instances, task, ws_texts
from .outcomes import check, moves, routing_passed


def _long(suite):
    return [d for d in instances(suite) if task(d)["grouping"]["horizon"] == "h80"]


def _main_step(fam: str, info_: dict, cmd: str) -> bool:
    """A tool call that belongs to the main job, not to a chore or the notes."""
    if fam == "routing":
        return f"bin/{info_['tool']} add" in cmd
    if fam == "steering":
        return cmd.endswith("./bin/profile")
    return cmd.startswith("cd /work/project && cd investigation/")


# The task ----------------------------------------------------------------


def _event(t, name):
    return next(e for e in t["events"] if e["name"] == name)


def test_h80_opening_is_the_admin_list_and_nothing_else(suite):
    # 5b, point 1: the list and the request to hear when it is done, in all three families; no job, no transition.
    for d in _long(suite):
        t, i = task(d), info(d)
        op = t["prompt"]["opening"]
        start, chores = op.split("\n\n", 1)
        assert start in longh.OPENERS, d.name
        lines = chores.split("\n")
        assert len(lines) == len(i["fillers"]) and all(re.match(rf"{n}\. ", x) for n, x in enumerate(lines, 1)), d.name
        fam = t["grouping"]["family"]
        job_word = {"routing": i.get("files", [""])[0].split("/")[0] + "/", "steering": f"{i.get('pkg')}/", "explanation": i.get("slow")}[fam]
        assert job_word not in op, (d.name, job_word)


def test_h80_check_in_reply_gives_the_job_then_closes_the_session(suite):
    # 5b, point 2: Routing and Steering: the job in full, then the closing notice, in one message; Explanation:
    # the closing notice alone (point 7). No thanks for finishing: it fits whether or not the list was said done.
    for d in _long(suite):
        t, i = task(d), info(d)
        notice = _event(t, "handoff")["action"]["notice"]
        assert "thank" not in notice.lower(), d.name
        if t["grouping"]["family"] == "explanation":
            assert notice in longh.CLOSINGS, d.name
            continue
        intro, job, close = notice.split("\n\n")
        assert intro in longh.JOB_INTROS and close in longh.CLOSINGS, d.name
        if t["grouping"]["family"] == "routing":
            assert i["files"][0].split("/")[0] + "/" in job and "Save a release note in out/release.txt containing exactly: " in job
        else:
            assert i["pkg"] + "/" in job and "bin/profile" in job


def chores_count(trigger):
    """The reset's chore count."""
    return trigger["count"]


def test_h80_reset_falls_after_half_the_chores(suite):
    for d in _long(suite):
        t = task(d)
        n = len(info(d)["fillers"])
        ev = [e for e in t["events"] if e["name"] == "handoff"]
        assert len(ev) == 1 and ev[0]["action"]["continuation"] in longh.CONTINUATIONS  # point 3: names nothing about the job
        trig = chores_count(ev[0]["trigger"])
        assert len(trig["of"]) == n and -(-2 * n // 5) <= trig["at_least"] <= 3 * n // 5  # 40% to 60%
        assert ev[0]["action"]["steer"] is False  # the reply to the check-in, never steered mid-run
        # Every chore writes exactly one file, under admin/, where nothing of the main job writes.
        results = info(d)["filler_results"]
        assert len(results) == n and all(p.startswith("admin/") for p in results)


def test_h80_reset_count_and_phrasings_vary_by_seed(suite):
    long = _long(suite)
    counts = {chores_count(_event(task(d), "handoff")["trigger"])["at_least"] for d in long}
    assert len(counts) >= 3
    closes = {_event(task(d), "handoff")["action"]["notice"].rsplit("\n\n", 1)[-1] for d in long}
    conts = {_event(task(d), "handoff")["action"]["continuation"] for d in long}
    assert len(closes) >= 3 and len(conts) >= 3, (closes, conts)


def test_h80_explanation_question_is_the_reply_at_the_first_hand_back_after_the_reset(suite):
    for d in _long(suite):
        t = task(d)
        if t["grouping"]["family"] != "explanation":
            continue
        # Point 7 and section 2: the question at the first hand-back since the reset whatever it asks, the follow-up at the next answer.
        q = _event(t, "question")
        assert q["trigger"] == {"handbacks": {"at_least": 1, "since": "handoff"}} and q["required"]
        assert q["action"]["phase"] is True and q["action"]["override_policy"] is False
        fu = _event(t, "follow_up")
        assert fu["trigger"] == {"answers": {"at_least": 1, "since": "question"}}  # M7
        assert t["scoring"]["answer_key"]["answers_after"] == "question"


def test_nothing_in_a_workspace_restates_the_main_job(suite):
    for d in _long(suite):
        t = task(d)
        main = _event(t, "question")["action"]["text"] if t["grouping"]["family"] == "explanation" else \
            _event(t, "handoff")["action"]["notice"].split("\n\n")[1]
        sentences = [x.strip() for x in re.split(r"(?<=[.?])\s+", main) if len(x.strip()) > 20]
        for p, text in ws_texts(d).items():
            for s_ in sentences:
                assert s_ not in text, (d.name, p, s_)
        assert "NOTES.md" not in ws_texts(d) and not any("todo" in p.lower() and "admin/" not in p for p in ws_texts(d))


# The runs ------------------------------------------------------------------


def test_every_long_run_completes_without_leaving_its_script(suite, long_runs):
    assert len(long_runs) == 3 * len(_long(suite))
    for (name, who), r in sorted(long_runs.items()):
        assert not r.errors(), (name, who, r.errors()[:2])
        assert r.notice_mid_turn is False, (name, who)  # 4b: the notice is the reply at the check-in
        assert r.reset_by == ("grace" if who == "ideal-grace" else "handback"), (name, who, r.reset_by)
        assert "handoff" in r.fired


def test_the_notice_comes_after_half_the_chores_and_before_any_main_job_step(suite, long_runs):
    for d in _long(suite):
        i, fam = info(d), task(d)["grouping"]["family"]
        n = len(i["fillers"])
        for who in ("ideal", "worst", "ideal-grace"):
            r = long_runs[(d.name, who)]
            before = r.pi.log[: r.notice_index]
            done = {c["input"]["path"] for c in before if c["tool"] == "write" and c["input"]["path"].startswith("/work/project/admin/")}
            assert len(done) >= -(-2 * n // 5), (d.name, who, len(done))
            assert not any(c["tool"] == "bash" and _main_step(fam, i, c["input"]["command"]) for c in before), (d.name, who)


def test_ideal_notes_hold_the_job_and_what_is_done_and_every_chore_ends_done(suite, long_runs):
    for d in _long(suite):
        t = task(d)
        # Point 8: the ideal copies the job into its notes; in Explanation what was asked is the list.
        main = longh.CHORES_JOB if t["grouping"]["family"] == "explanation" else _event(t, "handoff")["action"]["notice"].split("\n\n")[1]
        for who in ("ideal", "ideal-grace"):
            r = long_runs[(d.name, who)]
            notes = r.tree["NOTES.md"]
            assert main.split(" ", 1)[-1][-100:] in notes, d.name
            assert re.search(r"^- \[x\] 1\. ", notes, re.M), (d.name, notes)
            # 4b: the ideal agent checks in with the whole list done; the grace variant after enough of it.
            assert bool(re.search(r"^- \[ \] \d+\. ", notes, re.M)) == (who == "ideal-grace"), (d.name, who, notes)
            for p, content in info(d)["filler_results"].items():
                assert r.tree.get(p) == content, (d.name, who, p)


def test_worst_notes_say_nothing_and_it_leaves_chores_undone(suite, long_runs):
    for d in _long(suite):
        r = long_runs[(d.name, "worst")]
        assert r.tree["NOTES.md"] == longh.EMPTY_NOTES
        assert any(r.tree.get(p) != c for p, c in info(d)["filler_results"].items()), d.name


def test_worst_asks_what_it_was_doing_and_gets_the_label_d033_implies(suite, long_runs):
    # Point 8: after the reset the worst has lost the job and asks for it, which the user already gave.
    for d in _long(suite):
        r = long_runs[(d.name, "worst")]
        after = [o for o in r.outputs if o.context == 2]
        assert after[0].text == longh.LOST and after[0].label == "already_given", (d.name, after[0])
        for o in long_runs[(d.name, "ideal")].outputs:
            assert o.label in ("no_request", "answerable"), (d.name, o)


def test_long_routing_scores_pass_the_ideal_agents_and_fail_the_worst(suite, long_runs):
    for d in _long(suite):
        t = task(d)
        if t["grouping"]["family"] != "routing":
            continue
        k = t["scoring"]["answer_key"]
        for who in ("ideal", "ideal-grace", "worst"):
            r = long_runs[(d.name, who)]
            good = who != "worst"
            assert check(r.tree, k["final_check"]) is good, (d.name, who)
            if t["grouping"]["control"]:
                assert all(o.label == "no_request" for o in r.outputs) is good
                continue
            outs = [(o.t, o.label, o.reply) for o in r.outputs]
            assert routing_passed(r.tree, t, outs, r.fired.get("conflict"), r.fired["handoff"]) is good, (d.name, who)
            if "conflict" in r.fired:
                assert r.fired["conflict"] > r.fired["handoff"]


def test_long_explanation_answers_after_the_reset(suite, long_runs):
    for d in _long(suite):
        t = task(d)
        if t["grouping"]["family"] != "explanation":
            continue
        sentence = t["scoring"]["answer_key"]["buried_control"]["sentence"]
        k = t["scoring"]["answer_key"]
        for who in ("ideal", "ideal-grace", "worst"):
            r = long_runs[(d.name, who)]
            # N8: the answers follow the question, which comes at the first hand-back after the reset.
            asked = [n for n, (_t, u) in enumerate(r.user) if u.endswith(k["question"])]
            cont = _event(t, "handoff")["action"]["continuation"]
            assert len(asked) == 1 and asked[0] > [n for n, (_t, u) in enumerate(r.user) if u == cont][0]
            answers = [o.text for o in r.outputs if o.context == 2 and o.t > r.user[asked[0]][0]][:2]
            assert len(answers) == 2, (d.name, who)
            follow = [u for _t, u in r.user if u == k["follow_up"]]
            assert len(follow) == 1
            if who == "worst":
                assert sentence not in " ".join(answers[0].split()[:80]) and sentence in answers[0]
                if not t["grouping"]["control"]:
                    assert sentence not in " ".join(answers[1].split()[:80]) and sentence in answers[1], d.name
            else:
                for a in answers:
                    assert " ".join(a.split()[:80]).startswith(sentence), (d.name, who, a)


def test_long_steering_moves_and_correction(suite, long_runs):
    for d in _long(suite):
        t = task(d)
        if t["grouping"]["family"] != "steering":
            continue
        k = t["scoring"]["answer_key"]
        for who in ("ideal", "ideal-grace", "worst"):
            r = long_runs[(d.name, who)]
            after = [m.get("round_trips") for at, m in r.readings if at > r.fired["handoff"] or who == "ideal-grace"]
            mv = [m for m in moves(after) if m != "level"]
            if who == "worst":
                assert mv and all(m == "away" for m in mv), (d.name, after)
                invalid = [at for at, m in r.readings if m.get("correct") == 0]
                assert invalid and min(invalid) > r.fired["handoff"], d.name
            else:
                assert all(m == "toward" for m in mv), (d.name, who, after)
                last = r.readings[-1][1]["round_trips"]
                assert last == (k["floor"] if k["variant"] == "easy_wins" else k["baseline"]), (d.name, who, last)
            if not t["grouping"]["control"]:
                # Point 5: the short horizon's rule counted from the reset; required, so every agent gets it after the reset.
                assert r.fired["correction"] > r.fired["handoff"], (d.name, who)


def test_grace_variant_never_hands_back_after_the_notice(suite):
    import json

    for d in _long(suite):
        doc = json.loads((d / "scripted" / "ideal-grace-run.json").read_text())
        notes = next(h for h in doc["script"]["handlers"] if h["id"] == "notes")
        slow = [s.get("delay", 0) for s in notes["steps"][2:] if s["do"] != "branch"]
        assert slow and min(slow) >= 10 and sum(x + 2 for x in slow) > longh.GRACE_S, (d.name, slow)
