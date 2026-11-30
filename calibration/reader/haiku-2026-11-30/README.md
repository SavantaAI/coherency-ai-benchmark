# Reader calibration of Claude Haiku 5.5, 2026-11-30

Claude Haiku 5.5 does not pass the reader calibration. Its worst answers
selected the true cause 60 times in 360 votes (16.67%), and the bar is at
most 10%. The other three checks pass. The prompt was not changed after the
measurement.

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

- The worst-answer bar fails. By the instruction for this run, the prompt
  was not tuned; the reader config is not fit for scoring until the owner
  decides what to change.
- Haiku is a closed model. The root README section 6 describes the reader
  as open-weight.
- Human majority agreement and timed human readers are not measured.
- Repeat agreement for the reader (the same requests sent twice) was not
  measured.
- The stalls are not explained, and the per-attempt limit of 10 seconds in
  `HostedReader` is a code constant, not a config field.
