# Jev request and reply shapes

**Verified on 1 December 2026.** Live calls with the synthetic Acme fixture returned the expected model, a yes/no probability, a choice with probabilities, and numeric usage. Automated tests use a local service.

## Request

`POST ${TM_JEV_BASE_URL}/decisions` (default base `https://openrouter.ai/api/alpha`), header
`Authorization: Bearer <OPENROUTER_API_KEY>`. The body is JSON:

| Field | Meaning |
|---|---|
| `model` | `TM_JEV_MODEL`, default `typesafe/jev-1.13` |
| `state` | What Jev reads. Fusion sends the records of one company. Matching sends one record and its candidates |
| `questions` | Named questions. Each has a `type`, `instructions` and `criteria` |

Question types we use:

- `choice`: Jev picks one option. `criteria` maps an option key (`a`, `b`, ...) to its text. Fusion's choice questions
  also offer `none` ("None of these values is correct"), which is never used as a value.
- `noul`: a yes or no question. `criteria` is `{"true": ..., "false": ...}`.

We never send record IDs or cluster IDs. Matching sends no source names either.

Examples, each built by the code and checked by a test:

- [`decision_request.example.json`](decision_request.example.json): fusion, one `choice` and one `noul`.
  `scripts/jev_smoke.sh` sends this file.
- [`decision_request_matching.example.json`](decision_request_matching.example.json): matching, one record and two
  candidates, one `noul` question each.

## Reply

[`decision_response.example.json`](decision_response.example.json):

| Field | Meaning |
|---|---|
| `model` | The dated model that answered. The clients refuse any reply whose model is not `TM_JEV_RESPONSE_MODEL` (default `typesafe/jev-1.13-20260917`) |
| `answers.<question>.choice` | The option key Jev picked |
| `answers.<question>.probabilities` | One probability per option key. We use `probabilities[choice]` and ignore `confidence`. When the choice is `none`, fusion uses the source value option with the highest probability, or the tuned rules' pick when no source value has any |
| `answers.<question>.noul` | The probability that the answer is yes |
| `usage.input_tokens`, `usage.output_tokens`, `usage.cost` | The cost in USD. The clients add up `usage.cost` and refuse a reply without it |

A reply is refused, and not cached, when the model is wrong, `usage.cost` is missing, or a question has no answer
(fusion). Matching accepts a reply with missing answers once, makes no link for them and asks again next time.

## Live smoke result

| Item | Value |
|---|---|
| Date | 1 December 2026 |
| Model name that worked in the request | `typesafe/jev-1.13` |
| Model in the reply | `typesafe/jev-1.13-20260917` |
| Input and output tokens per request | 564 input, 49 output |
| `usage.cost` of the smoke request | US$0.000023688 |
