# Anki Agent 1.7.0

## Anki Agent Desktop

- Use a single OpenRouter key for all AI features. If you only used Groq before, enter an OpenRouter key in Setup.
- Choose OpenRouter Free Router for free chat with your OpenRouter key. Effort is automatic. Rate limits apply and optional semantic search is billed separately.
- Select reasoning effort beside the model picker. GPT-6 Luna stays the default. DeepSeek V4.1 Flash 1214 and Tencent Hy4.1 Flash replace the Gemini options.
- [Install from Terminal](https://github.com/ajy25/anki-agent/blob/v1.7.0/docs/DESKTOP_INSTALL.md#2-install-from-terminal) or ask your assistant to choose a destination with you. The installer verifies the app and saves a rollback copy on upgrade.
- Desktop opens faster after reviews by updating changed card records in the existing search index.
- Undo in Anki can restore up to three previous Ambient explanations and their citations without another model request.
- Both Tutor modes search the selected deck before answering. Ambient aims for about 150 words, highlights relevant pharmacology or pathology, checks citations for both sides of each comparison, and ends with the card’s tagged yield.
- Choose **Set up semantic search** for an optional estimate. **Build index** sends note fronts and backs to OpenRouter for embedding. Search and Tutor can find related concepts while the vectors stay on your Mac. Updates process only new or changed text.
- Study with Anki on the left and Tutor on the right. The window opens at half screen and can shrink to 360 pixels wide.
- **Ambient Tutor** prepares an explanation when Anki shows each card. Press Space or click Show Answer to reveal it. The card prompt stays hidden unless you choose **Show prompt**.
- **Tell them apart** can compare a card with several similar concepts, each with its own deck citation. Drug and disease cards get an extra section. You can ask follow-up questions in plain language.
- **Settings → Instructions for** lets you customize the system prompt and first reply separately for Tutor and Ambient Tutor.
- Track estimated USD cost and input and output tokens in the toolbar. Ambient totals span all cards and follow-ups until you stop. Regular Tutor totals stay with the chat until you clear it. The ≈ symbol marks estimates while streaming or when counts are unavailable.

## Getting started

Use the [Desktop installation prompt for an assistant](https://github.com/ajy25/anki-agent/blob/v1.7.0/docs/DESKTOP_INSTALL.md#prompt-for-the-user-to-copy) or open the DMG and drag Anki Agent into Applications. For an upgrade, quit the previous app first and choose Replace. Your saved keys and preferences stay on your Mac.

Search and Tutor work without any add-on. To use Ambient, choose **Set up Ambient Tutor next** during Setup or **Tutor → Ambient** later. Install the included add-on through Anki, quit and reopen Anki, then choose **Start Ambient**. Each new card sends text to your model provider and may use API credits, even if you skip the card.

The Apple silicon preview uses an ad-hoc signature and is not notarized by Apple. See the [Mac setup guide](https://github.com/ajy25/anki-agent/blob/v1.7.0/docs/MAC_SETUP.md) for first-open instructions.

Standard GPT-6 Luna pricing is $0.10 per million input tokens, $0.01 per million cached input tokens and $0.50 per million output tokens. See [model prices and indexing costs](https://github.com/ajy25/anki-agent/blob/v1.7.0/docs/PRICING.md) for examples and rate details.

## Anki Agent MCP

The separate MCP installation now supports [optional vector search](https://github.com/ajy25/anki-agent/blob/v1.7.0/docs/MCP.md#optional-vector-search) with a preview of pending notes and cost. Choose a local MiniLM download, OpenRouter or skip. Subsequent setups can update only new or changed notes. Existing installations retain their standard tools and permissions.

[Changelog](https://github.com/ajy25/anki-agent/blob/v1.7.0/CHANGELOG.md) · [Search guide](https://github.com/ajy25/anki-agent/blob/v1.7.0/docs/SEARCH.md)
