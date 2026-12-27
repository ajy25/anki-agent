# Desktop pricing and usage

[Mac setup](MAC_SETUP.md) · [Semantic search](MAC_SETUP.md#semantic-search) · [Ambient Tutor](MAC_SETUP.md#review-with-ambient-tutor)

Anki Agent is free. Desktop uses your OpenRouter account for AI features. Keyword-only searches and question ID lookups run locally. [Anki Agent MCP](MCP.md) uses your existing assistant, whose own fees may apply. During [MCP setup](MCP.md#optional-vector-search), choose local MiniLM with no embedding fees, OpenRouter with charges for indexing and text queries, or skip. Use `python3 install_mcp.py --index preview` to estimate the cost of pending notes.

## What would a study session cost?

At the standard **GPT-6 Luna** rate, one request with 10,000 uncached input tokens and 1,000 billed output tokens costs **$0.0015**. At that same size, 100 requests cost **$0.15** and 1,000 cost **$1.50**.

A single question or card can involve several requests. Input includes instructions, relevant note excerpts, previous messages and tool results. Output can include billed reasoning. Deep search, follow-ups and retries can increase the total. **Ambient can start work one card ahead**, so a card you skip or never flip can still cost money.

## Model rates

USD per million text tokens, checked **December 26, 2026**. These are the fallback rates used by Desktop. Luna uses Standard pricing. For the two Flash models, the table uses OpenRouter’s [model catalog](https://openrouter.ai/api/v1/models) rates. Actual routes can cost more.

| Model | Uncached input | Cache read | Output |
| --- | ---: | ---: | ---: |
| [GPT-6 Luna](https://openrouter.ai/openai/gpt-6-luna) | $0.10 | $0.01 | $0.50 |
| [DeepSeek V4.1 Flash 1214](https://openrouter.ai/deepseek/deepseek-v4.1-flash-1214) | $0.02 | $0.018 | $0.10 |
| [Tencent Hy4.1 Flash](https://openrouter.ai/tencent/hy4.1-flash) | $0.035 | $0.0015 | $0.1405 |
| [OpenRouter Free Router](https://openrouter.ai/openrouter/free) | $0 | $0 | $0 |
| [Text Embedding 3 Small](https://openrouter.ai/openai/text-embedding-3-small) | $0.02 | — | — |

### Free Router

Choose **OpenRouter Free Router** in the AI model menu. With your OpenRouter key, `openrouter/free` selects a compatible free model for each chat request. The model can change between tool calls. [OpenRouter’s Free Router guide](https://openrouter.ai/docs/guides/routing/routers/free-router) describes availability and rate limits. A single Ambient explanation often takes multiple requests.

Desktop keeps counting tokens. Chat costs $0, but the optional semantic index and text query embeddings are billed separately. Turn off semantic search to avoid those charges. Tutor still searches the deck with keywords. Selecting a free model preserves earlier costs in the session total.

### Reasoning effort

The **Effort** menu applies to the next Tutor, Ambient, AI assist or Deep search request. Desktop remembers the choice separately for each model. Higher settings can use more billed output tokens and take longer. The model and effort have no effect on the embedding index.

| Model | Choices in Desktop | Default |
| --- | --- | --- |
| [GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna) | Off, Low, Medium, High, Extra high, Max | Low |
| [DeepSeek V4.1 Flash 1214](https://api-docs.deepseek.com/guides/thinking_mode/) | Off, Low, High, Max | Low |
| [Tencent Hy4.1 Flash](https://huggingface.co/tencent/Hy4.1-flash) | Off, High | Off |
| OpenRouter Free Router | Automatic, determined by the selected model | Auto |

**Off** requests no reasoning through [OpenRouter](https://openrouter.ai/docs/guides/best-practices/reasoning-tokens). Providers can vary in how they implement the setting. Effort controls reasoning, while **Thinking** shows available activity and reasoning text. A deck search runs either way.

### GPT-6 Luna cache and routing rates

Desktop sends `openai/gpt-6-luna` to OpenRouter. An input token can be billed as ordinary input, a read from the prompt cache or a write to that cache. Each column below gives the applicable rate per million tokens. Desktop does not set a service tier. Available routes depend on your account and provider.

| Route | Uncached input | Cache read | Cache write | Output |
| --- | ---: | ---: | ---: | ---: |
| Standard | $0.10 | $0.01 | $0.125 | $0.50 |
| Flex | $0.05 | $0.005 | $0.0625 | $0.25 |
| Fast (priority) | $0.20 | $0.02 | $0.25 | $1.00 |

For a **single request over 272,000 input tokens**, OpenAI lists double the input and cache rates and 1.5 times the output rate for the entire request. On Standard, that works out to $0.20 input, $0.02 cache read, $0.25 cache write and $0.75 output per million. The threshold applies separately to each request, even when the toolbar shows a larger cumulative session total.

[OpenRouter route prices](https://openrouter.ai/api/v1/models/openai/gpt-6-luna/endpoints) · [OpenAI’s Luna pricing rules](https://developers.openai.com/api/docs/models/gpt-6-luna)

## What the counters include

| Counter | What it measures | When it resets |
| --- | --- | --- |
| Tutor toolbar | The current conversation, including model changes, deck lookups and follow-ups | **Clear chat** or clearing history on launch |
| Ambient toolbar | Cards, predictions and follow-ups since **Start Ambient** | Each new session starts at zero. **Stop Ambient** restores the regular chat total. |
| Semantic search panel | Embedding builds, updates and query embeddings for this profile and deck | Deleting the index clears its local usage history. **Turn off** keeps it. |

The toolbar shows input and output tokens and estimated USD. It uses [OpenRouter’s reported cost](https://openrouter.ai/docs/cookbook/administration/usage-accounting) when available, including zero. Otherwise, it uses the standard model rates above and discounts reported cache reads. This fallback can miss cache writes, long prompts, service tiers and provider discounts. **≈** marks approximate token counts. Interrupted requests can leave incomplete totals. Check [OpenRouter Activity](https://openrouter.ai/activity) for your actual charges.

A query embedding used by Tutor can appear in both its session estimate and the semantic panel. Adding the panels together can count that request twice.

## Estimating a semantic index

**Set up semantic search** previews the cost and time locally. **Build index** sends the selected deck’s note fronts and backs to OpenRouter for embedding. At $0.02 per million tokens, 25,000 notes averaging 100 tokens each would cost about **$0.05** to embed. One note can generate several cards and still needs only one vector. Your estimate depends on the text in your notes.

After a sync, **Refresh deck** or reopen the app. With **Update automatically** enabled, only new or changed text needs paid embedding. Review history, tag edits and moves within the same scope do not require new embeddings. Turn automatic updates off to review costs first. **Rebuild index** processes the entire index again.

Ambient uses an indexed card’s vector locally for initial suggestions, then requires a deck search before composing the reply. With semantic search enabled, that query may incur an embedding charge. The search step, retrieved notes and roughly 150-word answer can increase chat costs and response time.

**Prepare one card ahead** is enabled by default. Each question can trigger requests for both the displayed card and the predicted next card before you flip. A matching prediction is billed once. A skipped or incorrect prediction can still incur charges, including work done before cancellation. Clear the checkbox in **Tutor → Ambient** to wait for each question. Reusing a completed answer on Again or Undo adds no model or embedding charge.
