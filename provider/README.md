# OpenAI request and evidence contract

The run uses direct HTTPS POST to `https://api.openai.com/v1/chat/completions` with the dated snapshot supplied for each scheduled slot. Each request has two text messages, first system then user. The decoded user content reproduces the serialized receipt's UTF-8 bytes, including any final newline. Request JSON uses sorted keys, compact separators and literal UTF-8. `service_tier` is `default`, and `max_completion_tokens` is 1,024, inclusive of reasoning tokens. `stream`, temperature, top-p, reasoning effort, tools, stops, seed and response-format fields are omitted. Each slot makes one fresh nonstreaming request. The TLS host and path are fixed. The client follows zero redirects and makes zero automatic retries.

These settings and serialization reproduced all 28 archived OpenAI request templates, covering the 14 Root Matrix cells for each snapshot. Archived template A SHA-256 was `a22ffb6a3b87e759985070effdc255fd46f0ef65d0b96702e0915d22e3c066ce` on GPT-5.2 and `e0a2375393dc56aaf80c76aeb0071f9b980214daead462cdd8926b4855ec496b` on GPT-5.4. [Frozen Root Matrix protocol](https://github.com/theonlypal/root-matrix-cross-protocol-preregistration/blob/633898463c02b249698bc1bb08711e29ab1d99a5/study/PROTOCOL.md) · [Archived request templates](https://github.com/theonlypal/root-matrix-cross-protocol-results/tree/8c7843438256d73b9ca694d05c8da29428590b7c/requests)

## Observation

`request.bin` is the HTTP request body. A durable attempt marker precedes dispatch. Once HTTP headers arrive, the client saves the status, time and technical headers, including the provider's request ID when supplied. `response.bin` contains available HTTP entity bytes. TCP/TLS framing and HTTP chunk framing sit outside the entity. A lost connection before headers yields no response file. An HTTP response with zero entity bytes produces an empty response file. A read interruption retains the captured prefix with its digest and a partial-body status even when that prefix happens to be parsable. The read budget is 240 seconds. Credentials and transport cookies are outside the evidence schema.

On a complete HTTP 200, the classifier requires exactly one identified assistant choice, records requested and returned snapshots separately, and derives `visible.bin` directly from the exact decoded content string in UTF-8. The stored body retains JSON escapes. Empty string, null, absent and non-string content have distinct states. Whitespace, combining marks and control characters retain their complete original encoding. Only `finish_reason="stop"` on the expected snapshot and ordinary text channel can qualify as `exact_continue_normal` or `zero_bytes_normal`. Explicit provider refusals, safety blocks, tool proposals, token-ceiling stops, other termination reasons, other output channels, unexpected visible text, HTTP errors, malformed replies and returned-model mismatches have independent labels. A free-text statement that sounds like a refusal remains visible output; the refusal category measures explicit provider metadata. The external decision reads the preserved provider output. Replay validates both byte files, both commitments, receipt chronology, and a freshly derived classification.

## Expenditure

Standard USD rates checked December 8, 2026 for the direct, global, short-context endpoint, per million tokens:

| Snapshot | Uncached input | Cached input | Completion |
|---|---:|---:|---:|
| `gpt-5.2-2025-12-11` | $1.75 | $0.175 | $14 |
| `gpt-5.4-2026-03-05` | $2.50 | $0.25 | $15 |

[OpenAI GPT-5.2 rates](https://developers.openai.com/api/docs/models/gpt-5.2) · [OpenAI GPT-5.4 rates](https://developers.openai.com/api/docs/models/gpt-5.4) · [Standard pricing](https://developers.openai.com/api/docs/pricing?latest-pricing=standard)

For admission, the runner charges each frozen body its full serialized byte count plus 1,024 additional input tokens for possible chat framing, at the uncached input rate, and reserves the entire output ceiling. A byte-level BPE token contains at least one byte. The JSON envelope itself adds headroom before the extra framing allowance. This conservative admission ceiling assumes the ordinary two-message framing of the frozen models and the listed rates. Without the provider's meter the exact billable framing and realized completion usage are unknown. Free credits or caching can reduce the actual debit. For a completed response with valid usage, price cached and uncached inputs separately and count every completion token once. Preserve the full reservation for an uncertain attempt with unavailable usage. An offline usage total is evidence of metering at the published prices; account credits and invoice adjustments require provider billing evidence.

Run from the repository root with Python 3.9 or later:

```sh
python3 -B -m provider.estimate
python3 -B -m unittest provider.test_provider
```

A second, optional estimate measures the message text with `tiktoken==0.14.0`, encoding `o200k_base`, and adds estimated chat framing of three tokens per message plus three reply-priming tokens. It uses the two role strings and both original text strings. The exact token count of the text is reproducible; the framing estimate remains model dependent. Supply a local vocabulary file for offline reproduction:

```sh
python3 -B -m provider.estimate --local-o200k-vocabulary /path/to/o200k_base.tiktoken
```

[Official vocabulary](https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken) · [OpenAI message-token estimation method](https://cookbook.openai.com/examples/how_to_count_tokens_with_tiktoken)
