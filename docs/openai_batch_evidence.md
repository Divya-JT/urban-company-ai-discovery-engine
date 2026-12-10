# OpenAI Batch: public evidence (read 2026-11-30)

These facts come from OpenAI's public documentation, read on 2026-11-30. They describe the product, **not this account**.
Nothing here fills a setting of the retired code (kept locally, not in the public repository), and limits can change. Model access, account limits and the API key remain
unverified until checked in the account.

## Batch API
Sources: https://developers.openai.com/api/docs/guides/batch and
https://developers.openai.com/api/reference/resources/batches/methods/create

| Fact | Documented value | This project |
|---|---|---|
| Endpoint | `/v1/chat/completions` is supported | Matches |
| Completion window | Only `24h` | Matches |
| Requests per batch | Up to 50,000 | 8,494 (the agreed scope) fit in one by count; nothing has been submitted |
| Input file | Up to 200 MB | About 226 MB, so at least 2 files |
| Models per file | One | Matches |
| Order | Output order may differ; use `custom_id` | Matches |
| Expiry | Unfinished requests are cancelled (`batch_expired`); completed ones are kept | Matches |
| Result files | Expire 30 days after creation by default | Collect in time |
| Batch `usage` | Input, output and reasoning tokens for the batch | Recorded per job |
| Metadata | 16 pairs, keys 64 and values 512 characters | Matches |

Not found: the `batch_cancelled` code.

## Request parameters and strict schema
Sources: https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create and
https://developers.openai.com/api/docs/guides/structured-outputs

- `store` (default false) and `max_completion_tokens` (visible plus reasoning tokens) are documented. `reasoning_effort` is
  optional. `temperature` is a documented parameter, but the model pages read don't mention it; this project doesn't send it.
- Strict structured outputs cover Chat Completions and Batch. Per-model support is on each model page.
- Schema limits (reader's summary, not verbatim): 5,000 properties, 10 levels, 1,000 enum values, all fields required,
  no additional properties. This project's schema has 22 properties, 4 levels, 101 enum values and no optional field.

## Models under consideration (none is selected)
Sources: the model pages under https://developers.openai.com/api/docs/models/

| Model | Context / max output | Status and notes |
|---|---|---|
| `gpt-6-luna` | 1,050,000 / 128,000 | Chat Completions, Batch and structured outputs listed; reasoning defaults to medium |
| `gpt-5-nano` | 400,000 / 128,000 | **Deprecated** |
| `gpt-5.6-luna` | 1,050,000 / 128,000 | Chat Completions, Batch and structured outputs listed |
| `gpt-5.4-nano` | 400,000 / 128,000 | **Deprecated** |
| `gpt-4o-mini` | not read | Model page not read |
| `gpt-5-mini` | not read | Model page not read |

Reasoning tokens count as output tokens (https://developers.openai.com/api/docs/guides/reasoning, general statement, not specific
to one model).

## Candidate checked again word for word: `gpt-6-luna` (read 2026-11-30, not selected)
Sources: https://developers.openai.com/api/docs/models/gpt-6-luna and https://developers.openai.com/api/docs/guides/reasoning

- Only snapshot listed: `gpt-6-luna`. No deprecation notice found on these pages.
- "1,050,000 context window" (at most 922,000 input tokens), "128,000 max output tokens".
- `v1/chat/completions`, `v1/batch` and structured outputs are listed as supported.
- `reasoning.effort`: `none`, `low`, `medium` (default), `high`, `xhigh`, `max`.
- **Output-cap risk:** "OpenAI recommends reserving at least 25,000 tokens for reasoning and outputs" when starting (general
  guidance), and a cut-off "might occur before any visible output tokens are produced". This project caps output at 2,048
  and sends no `reasoning_effort`, so on this model a request could use its whole output allowance and still give no answer.
- Not found: whether `temperature` is accepted (this project doesn't send it).
- Not shown by documentation: access to the model and answer quality.
