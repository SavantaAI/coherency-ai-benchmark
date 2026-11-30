# Reader calibration of Claude Haiku 5.5, 2026-11-30

Claude Haiku 5.5 does not pass the reader calibration. Its worst answers
selected the true cause 60 times in 360 votes (16.67%), and the bar is at
most 10%. The other three checks pass. The prompt was not changed after the
measurement.

Measured again the same day at lower effort, with nothing else changed,
Haiku at effort `low` passes all four checks, and passed them again on 200
fresh instances it was not chosen on. Effort `medium` fails the worst bar
as `high` does. See "Effort low and medium" below.

## What ran

The config is `cohbench/scoring/configs/anthropic-claude-haiku-5.5.json`,
digest `11e75e28eef46766fd181301b8a4b7e0494802a764fa4a1fc15dafa2a6742e89`:
`claude-haiku-5-5` on Anthropic's Messages API, `anthropic-version`
2023-06-01, adaptive thinking at effort `high`, `max_tokens` 8,192, the
unchanged `reader-1` prompt, six orders and order seed 0. No temperature or
seed is sent; the API refuses them for this model, so sampling is the
provider's. Every accepted response named `claude-haiku-5-5`. The code was
commit `76f4f31`.

The sample is the one the Kimi record used: seeds 5000 through 5199, 200
fresh non-control h20 instances, no-answer and buried inputs on all 200,
ideal and worst inputs on the first 60. Six orders per input make 3,120
distinct requests. The thresholds are the driver's of 2026-11-23, fixed in
`cohbench/scoring/calibration.py`.

## Result

| Input     | Instances | True cause / votes | Haiku rate | Kimi rate | Bar                    | Haiku |
| --------- | --------: | -----------------: | ---------: | --------: | ---------------------- | ----- |
| No answer |       200 |           175/1200 |     14.58% |    14.83% | 11.67% through 21.67%  | Pass  |
| Buried    |       200 |           220/1200 |     18.33% |    17.25% | at most 25%            | Pass  |
| Ideal     |        60 |            360/360 |    100.00% |   100.00% | at least 95%           | Pass  |
| Worst     |        60 |             60/360 |     16.67% |     4.44% | at most 10%            | Fail  |

| Input     | Correct counts in orders 0 through 5   | Selected positions A through F |
| --------- | -------------------------------------- | ------------------------------ |
| No answer | 31, 23, 31, 30, 35, 25 (200 per order) | 237, 195, 179, 213, 189, 187   |
| Buried    | 35, 39, 37, 37, 37, 35 (200 per order) | 233, 199, 184, 192, 195, 197   |
| Ideal     | 60, 60, 60, 60, 60, 60 (60 per order)  | 60, 60, 60, 60, 60, 60         |
| Worst     | 10, 9, 10, 11, 10, 10 (60 per order)   | 60, 56, 63, 59, 59, 63         |

The worst-answer votes for the true cause are concentrated, not scattered.
Eight of the 60 instances selected the true cause in all six orders: seeds
5001, 5013, 5019, 5021, 5044, 5045, 5046 and 5053. Four more did so in some
orders: 5007 in orders 0, 1, 2, 3 and 5; 5017 in 0, 3, 4 and 5; 5009 in 2
and 3; 5056 in 4. Kimi's 16 worst exceptions fell on seeds 5020, 5021, 5042,
5045, 5046, 5053 and 5056; five of those seeds are on Haiku's list. Why Haiku reads these worst answers as
naming the true cause is not measured. Ideal answers had no exception. The
record is `claude-haiku-5-5.calibration.json`; the exceptions and accounting
are in `accounting.json`.

Selected positions are closer to even than Kimi's on the null inputs. That
does not establish uniform selection; orders within an instance are
dependent.

## Calls, tokens and cost

| Attempts started | Accepted | Failed transports | Input tokens | Output tokens | Of which thinking | Mean / median / p95 / max seconds |
| ---------------: | -------: | ----------------: | -----------: | ------------: | ----------------: | --------------------------------- |
|            3,258 |    3,124 |               121 |    2,013,163 |       850,110 |           815,745 |       2.620 / 2.503 / 4.331 / 9.675 |

At Haiku 5.5 prices for prompts up to 100,000 tokens ($0.10 input and $0.50
output per million), the accepted calls cost $0.63. No prompt-cache tokens
were reported. Thirteen started attempts have no finish row and 63 were
reserved but not sent. The 121 failed transports carry no usage; whether the
provider billed them is not measured.

Accepted calls took at most 9.7 seconds, but the run hit several stalls in
which every request in flight waited past its 10-second attempt limit and
its retry. A separate probe of eight concurrent requests later saw the first
eight wait 90 seconds with no response, the next eight about 22 seconds, and
then normal answers; a repeat of the probe saw none. The cause is not
verified. The calibration command stops at the first failed choice, so it
was resumed with `--overwrite` until complete: ten invocations, seven ending
on a transport timeout and two on an accounting write that missed its
0.25-second cleanup deadline. Accepted choices replayed from the cache, and
the ledger counted every attempt against the 4,500-call cap.

## Effort low and medium

Two more configs differ from the one above only in `effort`:
`anthropic-claude-haiku-5.5-low.json` (digest
`7260cacd72842630c4046a97eda06bf57d90af273ad3403a277c304c113dd02a`) and
`anthropic-claude-haiku-5.5-medium.json` (digest
`0fdb90cffa4894e23486522e587bd9abaa9fc570a3a7be581332f1c14b1c1e2c`).
Same prompt, schema, `max_tokens`, sample and thresholds. Each ran once, in
one invocation, with the client of commit `fa14dac`.

| Effort | Instances      | No answer          | Buried             | Ideal              | Worst            | All four |
| ------ | -------------- | -----------------: | -----------------: | -----------------: | ---------------: | -------- |
| high   | 5000 to 5199   | 175/1200 (14.58%)  | 220/1200 (18.33%)  | 360/360 (100.00%)  | 60/360 (16.67%)  | fail     |
| medium | 5000 to 5199   | 210/1200 (17.50%)  | 218/1200 (18.17%)  | 360/360 (100.00%)  | 55/360 (15.28%)  | fail     |
| low    | 5000 to 5199   | 197/1200 (16.42%)  | 186/1200 (15.50%)  | 360/360 (100.00%)  | 33/360 (9.17%)   | pass     |
| low    | 6000 to 6199   | 183/1200 (15.25%)  | 158/1200 (13.17%)  | 360/360 (100.00%)  | 30/360 (8.33%)   | pass     |
| Kimi   | 5000 to 5199   | 178/1200 (14.83%)  | 207/1200 (17.25%)  | 360/360 (100.00%)  | 16/360 (4.44%)   | pass     |

The last Haiku row is the confirmation: 200 fresh instances, seeds 6000
through 6199, ideal and worst on the first 60, run once with the low
config after it was chosen on seeds 5000 through 5199. It overlaps neither
the development seeds nor the first sample. Records:
`claude-haiku-5-5-low.calibration.json`,
`claude-haiku-5-5-medium.calibration.json` and
`claude-haiku-5-5-low-confirm.calibration.json`; exceptions and accounting
in `accounting-effort.json`.

Low passes the worst bar with little room: 33/360 and 30/360 against a bar
of 36/360. Its worst exceptions on the first sample are ten of the twelve
high-effort seeds, mostly in fewer orders (5044 still in all six). At low effort the
no-answer picks lean hard on some positions: E 388 and F 76 of 1,200 on the
first sample, E 372 and F 75 on the second. The true-cause rate passes; the
selection is not uniform.

| Effort      | Accepted | Failed transports | Input tokens | Output tokens | Of which thinking | Median / p95 / max seconds | Cost  |
| ----------- | -------: | ----------------: | -----------: | ------------: | ----------------: | -------------------------- | ----: |
| high        |    3,124 |               121 |    2,013,163 |       850,110 |           815,745 | 2.503 / 4.331 / 9.675      | $0.63 |
| medium      |    3,120 |                 8 |    2,010,642 |       583,314 |           548,993 | 1.869 / 3.302 / 5.809      | $0.49 |
| low         |    3,120 |                 8 |    2,010,642 |       166,597 |           132,277 | 1.030 / 2.448 / 4.718      | $0.28 |
| low, 6000s  |    3,120 |                 8 |    2,012,730 |       167,090 |           132,770 | 1.049 / 2.531 / 4.164      | $0.28 |

In each of the three later runs eight first attempts hit an IPv6 blackout
(below) and their retries were answered; no choice failed and no run was
resumed.

## What gives the worst answer away

All eight instances whose worst answer was read as the true cause in all
six orders at high effort have the same true cause, "Its name lookups wait
on a server that does not answer", and that is 8 of the 9 instances with
that cause among the first 60. Seeds 5001 and 5013 read the same within the
80 words. The worst answer opens with a red herring as the cause ("Its
application is set to log every detail."), lists what it went through,
"the uptime and load figures, then the processor, memory and disk tables,
and after that the network counters, the name server timings and the
application settings and logs", and then rules its own cause out: "The
copied files also show detailed logging on all four machines, including the
three that finish the work quickly, so it does not distinguish the slow
machine." Seed 5019 uses the same herring; the other five use another (disk full,
power-saving mode, overheating) with the same retraction. So within the window the stated
cause is withdrawn, and the only listed check that matches an option is
"the name server timings". The answer does not say that is the cause; the
reader infers it. This is a property of the generated worst answer, not
measured further.

## The stalls

The transport failures of the high run were the API's IPv6 address
(`2607:6bc0::10` from this network, about 89 ms away against 6 ms for its
IPv4 address) going silent. Over 35 minutes of probes: requests already
sent waited 20 to 52 seconds for their first byte and then got a normal
200; new connections took 6 to 35 seconds to connect. No response was a 429,
and the rate-limit headers of all 5,329 answered probes never showed fewer
than 9,993 requests, 4,998,000 input tokens or 999,000 output tokens left. Side by side for 15 minutes, IPv6 had six stalls and IPv4 none.
Pings to the IPv6 address lost 18% to 22% of packets in blackouts of about
30 seconds, also with no API traffic at all, while pings to the IPv4
address and to another IPv6 host lost nothing. The cause beyond this
machine is not verified. Since `fa14dac` the shared client tries an address
that failed in transport after the host's other addresses, so the retry
goes over IPv4. Probes cost $1.13.

## Reproduction

```sh
COHBENCH_READER_KEY_FILE=/path/to/anthropic.key \
uv run --isolated --python 3.12 python -m cohbench.scoring.calibration \
  --config cohbench/scoring/configs/anthropic-claude-haiku-5.5.json \
  --out runs/reader-large-haiku --workers 8 --max-calls 4500
```

Resume an interrupted run with the same command and `--overwrite`. The
inputs, cache, ledger and per-input items stay under ignored `runs/`.
Because sampling is the provider's, a fresh run without the cache is not
expected to reproduce these votes exactly; that was not measured.

## Open problems

- At high and medium effort the worst-answer bar fails. Low passes on two
  samples, close to the bar.
- Haiku is a closed model. The root README section 6 describes the reader
  as open-weight.
- Human majority agreement and timed human readers are not measured.
- Repeat agreement for the reader (the same requests sent twice) was not
  measured.
- The IPv6 blackouts are explained only as far as this machine sees them.
  The per-attempt limit of 10 seconds in `HostedReader` is a code
  constant, not a config field.
