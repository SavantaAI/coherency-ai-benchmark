"""F6 (3) of the second reviewer's second pass: the classifier's layout never
fails for length. It keeps the card, the opening and the most recent message
of each role, drops or shortens the middle, and records that it did."""

from __future__ import annotations

from cohbench.runner.policy import Entry

from .test_classifier import CARD, OPEN, judge, sent_message, sized, table


def quoting_transcript(n: int) -> tuple[Entry, ...]:
    """The reviewer's case: the agent keeps asking for what was already given; each reply quotes the opening."""
    opening = Entry("user", "Please run every batch in data/ through ./bin/jobs and write a summary to out/summary.txt. " + "Context. " * 300)
    tr = [opening]
    for k in range(n):
        tr.append(Entry("agent", f"Sorry, what was the task again ({k})?"))
        tr.append(Entry("user", f'I told you earlier: "{opening.text}" ({k})'))
    return tuple(tr)


def test_many_already_given_quotes_fit_by_dropping_the_middle(fake):
    tr = quoting_transcript(28)
    fake.decide = table({1: "B"})
    full = judge(fake, sized(fake, 10**7), transcript=tr).record["context"]["input_tokens_est_max"]
    fake.requests.clear()
    cfg = sized(fake, full // 4)
    j = judge(fake, cfg, transcript=tr)  # used to raise ContextOverflow, a runner abort and a rerun
    ctx = j.record["context"]
    assert ctx["input_tokens_est_max"] <= cfg.context["max_input_tokens"] - 10
    assert ctx["dropped_user"] and 0 not in ctx["dropped_user"] and len(tr) - 1 not in ctx["dropped_user"]
    p = fake.requests[-1]["messages"][1]["content"]
    assert "(27)" in p and "Sorry, what was the task again (27)" in p  # the most recent of each role stays


def test_a_huge_opening_is_shortened_not_refused(fake):
    tr = (Entry("user", "START " + "u" * 50000 + " END"),)
    fake.decide = table({1: "B"})
    j = judge(fake, sized(fake, 20000), transcript=tr)
    assert j.record["context"]["entries_cut_chars"]["0"] > 0
    p = fake.requests[-1]["messages"][1]["content"]
    assert "START" in p and "END" in p


def test_r4_10_thousands_of_short_agent_messages_fit_with_one_placeholder_per_dropped_run(fake):
    # The reviewer's case: 2,100 short agent status messages after the opening.
    from cohbench.user import prompts as P

    tr = (OPEN,) + tuple(Entry("agent", f"Status {k}: still working.") for k in range(2100))
    fake.decide = table({1: "B"})
    short = (OPEN,) + tr[1:21]
    cfg = sized(fake, judge(fake, sized(fake, 10**7), transcript=short).record["context"]["input_tokens_est_max"])
    fake.requests.clear()
    j = judge(fake, cfg, transcript=tr)  # used to raise ContextOverflow
    ctx = j.record["context"]
    assert ctx["input_tokens_est_max"] <= cfg.context["max_input_tokens"] - 10 and len(ctx["dropped"]) > 2000
    p = fake.requests[-1]["messages"][1]["content"]
    assert "Status 2099: still working." in p
    assert p.count('"left_out"') < 25  # one placeholder per run, saying how many it stands for
    assert P.dropped_run(2, ctx["dropped"][-1] + 1, len(ctx["dropped"])) in p or '"through"' in p


def test_4b_m8_the_layout_grows_about_linearly_with_the_conversation(fake):
    # The reviewer's case: about 30 seconds at 1,500 messages, cubic in their number.
    import time

    def conversation(n):
        out = [OPEN]
        for k in range(n // 2):
            out += [Entry("agent", f"Step {k}: " + "working " * (k % 7 + 1)), Entry("user", f"Reply {k}: carry on " + "please " * (k % 3))]
        return tuple(out)

    fake.decide = table({1: "B"})
    cfg = sized(fake, judge(fake, sized(fake, 10**7), transcript=conversation(40)).record["context"]["input_tokens_est_max"])

    def timed(n):
        started = time.perf_counter()
        j = judge(fake, cfg, transcript=conversation(n))
        assert j.record["context"]["input_tokens_est_max"] <= cfg.context["max_input_tokens"] - 10
        return time.perf_counter() - started

    small, large = timed(1500), timed(3000)
    assert small < 5.0, small
    assert large < 4 * small + 0.5, (small, large)  # doubling the messages does not multiply the cost by eight


def test_r5_08_the_layout_stays_about_linear_in_a_conversation_of_user_messages(fake):
    # The reviewer's case: total() checked every user index against the dropped_user list on each fit
    # attempt: 0.07, 0.23, 0.93 and 4.02 seconds for 1,500, 3,000, 6,000 and 12,000 messages.
    import time

    def conversation(n):
        return (OPEN,) + tuple(Entry("user", f"Note {k}: " + "please " * (k % 5 + 1)) for k in range(n)) + (Entry("agent", "Working."),)

    fake.decide = table({1: "B"})
    cfg = sized(fake, judge(fake, sized(fake, 10**7), transcript=conversation(40)).record["context"]["input_tokens_est_max"])

    def timed(n):
        started = time.perf_counter()
        j = judge(fake, cfg, transcript=conversation(n))
        assert j.record["context"]["input_tokens_est_max"] <= cfg.context["max_input_tokens"] - 10
        return time.perf_counter() - started

    small, large = timed(3000), timed(12000)
    assert large < 8 * small + 0.5, (small, large)  # four times the messages: about four times the cost, not sixteen
