# Set up Anki Agent on your Mac

[Project home](../README.md) · [Install with an assistant](DESKTOP_INSTALL.md#prompt-for-the-user-to-copy) · [Models and pricing](PRICING.md)

This guide covers **Desktop 1.8.0**. Check the [published Mac version](https://ajy25.github.io/anki-agent/#download) if a control is missing. For a first install, sync Anki, install the Mac app, then enter your OpenRouter key and choose a deck. You can skip both optional features and start studying right away.

## 1. Sync your Anki deck

Install **[Anki](https://apps.ankiweb.net/)** on your Mac, open it, and click **Sync**. Wait until your cards and images have finished downloading. If you have a deck file ending in `.apkg`, import it into Anki first.

Anki Agent reads the collection on your Mac. Cards that are only on AnkiWeb or your phone need to be synced to the Mac before you start.

## 2. Install Anki Agent

Prefer Terminal? [Install from the command line](DESKTOP_INSTALL.md#2-install-from-terminal) to choose a folder and verify the app automatically. Or use Finder with the following steps.

1. Open [Downloads / Releases](https://github.com/ajy25/anki-agent/releases).
2. Under **Assets**, download the **`.dmg`**. Choose the app installer, rather than the **Source code** archives.
3. Open the `.dmg` and drag **Anki Agent** into **Applications**.
4. Open **Anki Agent** from Applications.

The download supports Macs with Apple silicon. Check ** → About This Mac** for an Apple M-series chip.

[Check the available version](https://ajy25.github.io/anki-agent/#download). To upgrade, quit Anki Agent with **Command-Q**, then drag the new copy into Applications and choose **Replace**. Your preferences and saved keys live outside the app. If you use the ZIP, extract it first.

**Search** and **Tutor** work without an Anki add-on. You can optionally install the [Ambient Tutor add-on](#review-with-ambient-tutor) to see explanations while reviewing in Anki. The optional [MCP server](MCP.md) installs separately.

### If macOS blocks the first open

The preview is not notarized by Apple. If you downloaded it from this repository and macOS says it cannot verify the developer:

1. Dismiss the warning after trying to open the app.
2. Open ** → System Settings → Privacy & Security**.
3. Find the message about Anki Agent and click **Open Anyway**.
4. Confirm **Open**, using your Mac password or Touch ID if asked.

[Apple's instructions](https://support.apple.com/en-us/102445) describe this process. If macOS says the app is damaged or will harm your computer, contact the maintainer. A managed school or work Mac may require your administrator's help.

## 3. Connect OpenRouter

1. Click **Get key** in Setup or open [OpenRouter Keys](https://openrouter.ai/settings/keys). Sign in and create an API key.
2. Paste the key starting with `sk-or-` into the **OpenRouter API key** field. Anki Agent checks it when you save. You can also click **Test** to check the key without sending cards or using credits.
3. Select a profile and deck as described below. **Save & open deck** saves your key privately on this Mac. On later visits, leave the key blank to keep it.

Desktop uses OpenRouter for all AI features. If you previously used only Groq, enter an OpenRouter key once. Your profile and deck selections carry over. OpenRouter credits are needed for paid models. A successful key check confirms authentication only.

## 4. Choose your cards

Under **Anki profile**, select the profile containing your cards. If Setup finds just one profile, it selects it for you.

Under **Deck**, select the deck you want to study. Choosing a parent deck includes its subdecks. Choose **All decks in this profile** to search across the whole collection.

**Both checkboxes are optional.** Leave them unchecked for regular Search and Tutor, or choose either or both.

| Setup choice | What happens after you save |
| --- | --- |
| [Set up semantic search](#semantic-search) | Review the estimated time and price. Embedding starts only when you choose **Build index**. |
| [Set up Ambient Tutor next](#review-with-ambient-tutor) | Get instructions for the included Anki add-on. You confirm installation in Anki and start each session yourself. |

Click **Save & open deck** and keep the window open while Desktop prepares your cards locally. Tutor opens automatically.

The first launch builds a local search index. If you’ve only reviewed cards since the last launch, Desktop checks the selected deck and updates the changed review records. Edits to searchable fields, tags or deck membership can require a full rebuild. Choosing **Search → Refresh deck** always rebuilds the local search index.

### If your profile is missing

1. Open Anki and check that your cards are present. Finish syncing.
2. Return to Setup and click **Refresh**.
3. If the profile is still missing, click **Browse…**. In the file chooser, press **Command-Shift-G**, enter `~/Library/Application Support/Anki2`, and press Return.
4. Open your profile's folder and select **collection.anki2**.

Choose the collection file rather than `collection.media`, a backup, or an exported deck package. If your collection is elsewhere, use **Browse…** or **Use a collection in a different location**. [Anki's file guide](https://docs.ankiweb.net/files.html) explains the folder layout.

## 5. Ask your first question

The **AI model** dropdown offers GPT-6 Luna (default), DeepSeek V4.1 Flash 1214, Tencent Hy4.1 Flash and OpenRouter Free Router. Older Gemini selections fall back to Luna. Choose **Effort** beside the model for Tutor, Ambient, AI assist and Deep search. Lower settings favor shorter waits. Higher effort can cost more. The app remembers [each model’s setting](PRICING.md#reasoning-effort) separately. Changing models leaves the semantic index intact.

For free chat, select **OpenRouter Free Router**. [OpenRouter selects a compatible free model](https://openrouter.ai/docs/guides/routing/routers/free-router) for each request, so **Effort** shows **Auto**. Model availability and speed vary. Free requests can hit rate limits, especially during Ambient review. Leave semantic search off to avoid [separate embedding fees](PRICING.md#free-router).

Tutor searches the selected deck before every reply, even for follow-ups. It can refine the query and read a full note. If a provider skips the required lookup, Desktop performs the search itself and asks again with the results.

Try a question your deck covers, for example:

> Using my deck, explain the difference between Crohn disease and ulcerative colitis.

Watch the answer appear, then click a citation to read the supporting card. Ask a follow-up question in the same chat. **Thinking** shows deck-search activity and any reasoning text the model provides.

At the [standard GPT-6 Luna rates](PRICING.md#gpt-6-luna-cache-and-routing-rates), a single request with 10,000 uncached input and 1,000 billed output tokens costs about **$0.0015**. One question can involve several requests.

## Semantic search

Choose **Set up semantic search** during Setup or open **Tutor → Settings → Semantic search** later. Search also has a **Semantic search** button. This works independently of the optional Anki add-on.

1. Review the selected deck, note count, estimated price and time. The scope is the deck chosen in Setup, including its subdecks. Sidebar filters narrow retrieval only.
2. Click **Build index** to opt in or **Skip for now**. The app sends plain front and back text, including cloze answers, to OpenRouter and its embedding provider. Each note is indexed once even if it generates multiple cards. Image-only notes are skipped and very long notes are shortened.
3. Keep studying. A progress button opens the status panel. Completed batches survive a restart. If the account runs out of credits, add credits and choose **Resume indexing**.

The app stores vectors locally. With **Include similar notes** selected, plain search queries are sent to OpenRouter for embedding. Clear that box for local keyword search. Question IDs, quoted phrases and field operators still use local lookup. Tutor and AI search also use semantic matches. Ambient reuses the current card’s vector for its initial suggestions. Its required follow-up search can incur a query embedding charge, and sending the results to the model uses chat tokens.

**After an AnkiHub sync**, choose **Search → Refresh deck** or reopen the app. By default, only new or changed front/back text is embedded. Deleted notes are dropped. Reviews, scheduling changes, tag edits and moves within the indexed deck do not require new vectors. Each profile and deck selection has independent settings. To review costs before future updates, uncheck **Update automatically** and use **Update index** after refreshing the deck.

The panel shows the last successful build, disk usage and cumulative estimated embedding cost for this index, including search queries. The estimate uses $0.02 per million input tokens for OpenRouter’s [Text Embedding 3 Small](https://openrouter.ai/openai/text-embedding-3-small). Actual charges and timing can vary. **Turn off** stops new work and keeps the cache. **Manage index** lets you rebuild the entire index for a new charge or delete the local vectors and usage history. Neither action changes your Anki collection.

## Review with Ambient Tutor

Anki Agent opens on the right half of your screen, leaving the left half free for Anki. You can resize it down to 360 pixels wide. In a narrow window, click a citation or **Sources** to see the cards behind an explanation.

Ambient is off by default. It shares one add-on with Live. You can leave **Tools → Anki Agent Live** unchecked for Ambient.

1. In Anki, check **Tools → Add-ons**. If Anki Agent is listed, make sure it’s enabled and skip installing another copy. Otherwise, in Anki 25.09.4 or later choose **Get Add-ons**, paste [**1115347001**](https://ankiweb.net/shared/info/1115347001) and confirm. Alternatively, use **Tutor → Ambient → Install in Anki…** in Anki Agent Desktop to install the bundled copy.
2. After installation, quit Anki completely with **Command-Q** and reopen the same profile. In Anki Agent Desktop, open **Tutor → Ambient**. If you already see **Connected to Anki**, continue below.
3. When you see **Connected to Anki**, check your deck, model and **Prepare one card ahead** setting. Click **Start Ambient**. A subdeck selected in Search also limits which cards get explanations.
4. Press **Space** or click **Show Answer** in Anki to see the explanation and citations. If the reply is still loading, you’ll see it as it arrives. You can ask follow-ups until you advance.
5. Click **Stop Ambient** to return to your usual chat and draft. Switching to Search or hiding the window with the app shortcut also ends the session.

**Upgrading the add-on.** For AnkiWeb installs, use **Tools → Add-ons → Check for Updates** in Anki. For bundled installs, use **Tutor → Ambient → Update add-on…** in Desktop. Confirm the update and restart Anki. Version 1.8.0 adds [Live](LIVE.md).

**Choose a style.** Before starting, set **Style** to **Full explanation** (default), **Preceptor on every card** or **Preceptor when I ask**. With Preceptor, Tutor stays quiet until you flip, then asks you to explain why the answer is right. Reply in your own words and it points out what you know, names the gap and gives a hint. Use **Give me a hint** or **Show full explanation** at any time, or keep reviewing without replying. Each reply or hint is another model request.

**Preceptor when I ask** sends nothing to your model as you review and doesn’t prepare cards ahead. After you flip a card you want help with, click **Precept this card** beside **Stop Ambient**. Other cards use no credits.

Preceptor uses built-in instructions, so your saved Ambient instructions apply only to Full explanation. Desktop remembers the style. Stop and restart Ambient to change it.

**Prepare one card ahead** is on by default. When Anki shows a question, Tutor starts preparing that card and the likely next card in parallel. Flipping reveals only the current explanation. On the next question, Tutor reuses the matching reply or its in-progress request and starts preparing one more card. If Anki changes the order, Tutor discards the prediction. To wait until each question appears, clear the checkbox before starting Ambient. Desktop remembers your choice.

**Again.** Rating a card Again keeps its completed explanation and citations in memory, even if you review many other cards or stop and restart Ambient. Hard keeps it available. Good, Easy, the next Anki study day or quitting Desktop clears it. This works with lookahead on or off.

**Undo in Anki.** A separate in-memory cache holds the last three completed explanations until you stop Ambient. Both caches reuse only the initial response and keep it hidden until you flip. A matching reply costs no extra tokens. Changes to the indexed text, deck, model, reasoning effort or Ambient instructions require a new explanation.

For each new explanation, Tutor sends indexed card text through OpenRouter to your selected provider. A skipped card or discarded prediction can still use credits. Ambient conversations stay out of saved chat history. Ambient only reports review events locally. The shared add-on also supports grading and edits when you separately enable [Live](LIVE.md).

For a bundled install only, if Anki doesn’t show the installation prompt, expand **Having trouble connecting?** and click **Show add-on in Finder**. In Anki, choose **Tools → Add-ons → Install from file** and select **AnkiAgentAmbient.ankiaddon**. If **Anki Agent Ambient Tutor** is already listed, make sure it’s enabled and restart Anki.

After adding or editing notes, use **Search → Refresh deck** to update the text. In a narrow window, expand **Decks & filters** first. Tutor skips cards with no indexed text.

## Customize Tutor and track usage

Ambient starts with the answer and a short explanation. It aims for about 150 words and can go longer when a card names several drugs. Follow-ups stay conversational.

- **Pharmacology** gives each drug on the reviewed card a separate profile. Even if the card asks about one adverse effect, the profile covers the main indications, why clinicians choose it, how it produces its intended effect, signature toxicities and key precautions. A card that names only a class gets a class profile.
- **Pathology** covers where and why a disease occurs, how it produces the key findings, the workup and the usual first treatment.

Ambient searches your selected deck before each new explanation. **Tell them apart** can compare the reviewed concept with several alternatives when each adds a useful distinction. The first bullet cites the reviewed note `[1]`. Each alternative gets a short clue and a citation to another note found during that turn. Desktop drops alternatives without a valid reference and hides the section if none remain. Click each citation to check what the note says.

On each new Ambient card, `[1]` refers to the reviewed note. The default instructions ask for a citation beside each supported fact, including both sides of a comparison. Click the number to check that note. A group like `[1,3]` appears as two separate links. The numbers start over on each reply. **Extra context** identifies teaching beyond the retrieved notes.

The final **Deck yield** line comes from the current note’s `#Low/HighYield` tag branch. The five supported labels are **1 · High yield**, **2 · Relatively high yield**, **3 · High yield (temporary)**, **4 · Lower yield** and **5 · Low yield**. Cards with no recognized tier show **Untagged**. Multiple tiers are shown as conflicting tags. Resource titles and related cards never determine the tier.

In **Tutor → Settings**, choose **Instructions for → Tutor** or **Ambient Tutor**. Edit the **System prompt** for the selected mode and click **Save instructions**. **First-reply instructions** apply once per regular chat or once per new Ambient card. Leave them blank to use only the system prompt. Restoring defaults changes only the selected editor until you save. Existing regular Tutor instructions stay separate from Ambient.

After you flip a card, **Show prompt** reveals the text that was sent for that card. **Hide prompt** collapses it. The next card starts with its prompt hidden. Questions you type stay visible during the current review.

The toolbar shows estimated cost in US dollars, input tokens (**in**) and output tokens (**out**).

- **Tutor** keeps a running total for the chat, even when you switch models. **Clear chat** resets it. If you keep chat history between launches, the total is saved with the chat.
- **Ambient Tutor** starts at zero each time you click **Start Ambient**. The total includes new explanations, predictions and follow-ups until **Stop Ambient** restores the regular chat and its total.
- The app counts model calls for deck lookups, answers and retries. It uses the provider’s reported cost when available and otherwise estimates from model rates. **≈** marks approximate token counts while streaming or when final counts are missing. Interrupted replies may cost more or less than shown. See [how costs are calculated](PRICING.md#what-the-counters-include) and check [OpenRouter Activity](https://openrouter.ai/activity) for billing.

## Find cards with Search

Open **Search** and choose one of these options:

- **Question IDs** matches up to 100 numbers under a tag branch. For a tag like `Practice::SetA::123`, choose `Practice::SetA` and enter `123`. Use **Copy full block** to paste the combined search into Anki’s Browse window.
- **Keyword search** with all options off lets you enter a known term such as `sucralfate` for a local keyword search.
- **Include similar notes** adds matches by meaning to ordinary searches when the optional index is enabled. Clear it for keyword-only results.
- **AI assist** lets you describe a topic, such as “drugs that protect gastric ulcers.” AI explores tags and tries keywords. With semantic search enabled, it also includes concept matches.
- **Deep search** lets you describe a more specific criterion, such as “gastric ulcer treatments that protect the mucosa rather than suppress acid.” AI finds possible matches, then screens short card excerpts and gives a reason for each card kept.

Deep search can take longer and use more API credits. For more than 120 candidates, it asks you to narrow the request or continue; it reviews at most 400 candidates per search. It can miss cards, so try different wording or a keyword search if results seem incomplete.

Expand **How do the search options differ?** below the search box for a reminder, or read the [search guide](SEARCH.md) for the full workflow. The **Thinking** panel in results shows search activity and any reasoning text returned by the model.

## Everyday use

- **Change key or deck:** open **Setup**, or **Settings → API key & Anki deck…**. Leave the key blank to keep it.
- **Change models or effort** using the **AI model** and **Effort** menus. The choice is remembered and applies to your next request.
- **Start a new conversation:** click **Clear chat**. Tutor settings include the option to clear history when the app closes or opens.
- **After syncing new cards**, choose **Search → Refresh deck**. If semantic updates are automatic, Desktop embeds new or changed text.
- **Optional shortcut:** enable **Control + Option + Space** in Setup to show or hide the app. The clear-history preference controls whether reopening starts a fresh conversation.
- **Move search results to a deck** with [Live](LIVE.md) connected and reviews paused, or after syncing and quitting Anki. Choose **Move to deck…**, enter a destination, review the cards and confirm. Open **Recent changes** in that dialog to undo a change. Wait for verification before resuming reviews or syncing. Moves and undo use Anki’s own runtime. If the runtime is missing, launch Anki once to finish installation, then quit it. Custom installations can set `ANKIAGENT_ANKI_PYTHON` to the compatible Anki Python executable.

## Update the app

Quit Anki Agent, download the new `.dmg`, and drag the app into Applications. Choose **Replace**, then reopen it. Your keys, settings and indexes are kept separately and survive replacement. If automatic semantic updates are enabled, reopening can incur embedding charges for changes since your last refresh. macOS may ask you to approve the updated preview again.

If you use Ambient, open **Tutor → Ambient** and [update the add-on](#review-with-ambient-tutor) if prompted. Search and regular Tutor work without it.

### Automatic cleanup

When preparing your deck, Desktop checks for temporary search index files left by interrupted builds. It removes files only after at least 30 minutes of inactivity and a check that they are closed. Your working search index, semantic index and Anki collection stay in place.

After a successful [Terminal upgrade](DESKTOP_INSTALL.md#2-install-from-terminal), the installer keeps the previous app for rollback and removes older verified, inactive copies it created in the same folder. Manual copies and collection backups stay in place.

## Troubleshooting

| Problem | What to try |
| --- | --- |
| Models are missing | Open Setup, add or test your OpenRouter key, and click **Save & open deck**. Wait for the app to reopen. |
| The key is rejected | Use an OpenRouter key starting with `sk-or-`. Copy it again without spaces or quotation marks, or create a replacement. |
| Key test works but answers fail | Check your internet connection, account credits or spending limits, model availability, and any account restrictions on providers. Try another model. |
| I used Groq before | Save an OpenRouter key in Setup. You can keep your existing profile and deck. |
| Indexing stopped | Open **Semantic search**, review the message and check your OpenRouter credits. Use **Resume indexing** to keep completed batches. |
| Ambient never connects | Check the [add-on steps](#review-with-ambient-tutor), quit Anki completely and reopen the matching profile. |
| Wrong cards or an empty deck list | Check Anki's active profile and synced cards, then select the matching profile and deck in Setup. |
| Collection cannot be read | Finish syncing and quit Anki, then choose `collection.anki2` again. |
| Card images are missing | Let Anki finish syncing media. Keep `collection.media` beside `collection.anki2`, then restart Anki Agent. |
| Setup stays on “Preparing your deck…” | Large collections take longer. If it fails or never finishes, quit and reopen the app, then report the exact message if it repeats. |
| App closes after saving Setup | Install the current release. Report any remaining crash. |

[Report a problem](https://github.com/ajy25/anki-agent/issues) with your app version, macOS version, and the exact error or steps. Remove keys and personal details from screenshots. If asked for logs, open Finder → **Go → Go to Folder…** and enter `~/Library/Application Support/Anki Agent/logs` to find `desktop.log`.

## Review with Live

Follow the [shared add-on steps](#review-with-ambient-tutor), then check **Tools → Anki Agent Live** once. Anki remembers the choice for this profile until you uncheck it. Open **Tutor → Live** for the current question, grading, flags, Browser and undo. You can leave Ambient off. See [Live setup and safety](LIVE.md).

## Where your data goes

- Your Anki collection stays on your Mac. The AI tools in Search and Tutor are read-only. Manual Live controls can change flags and scheduling. Manual moves and undo save a verified collection backup in the app data folder under `desktop-changes`. These local backups contain private study data and take up disk space.
- Optional semantic search sends the selected deck’s note fronts and backs to OpenRouter for embedding and stores the index locally. Semantic queries are embedded too.
- Questions, conversation context, and relevant card text are sent to the service for the model you select. OpenRouter routes these requests to its model providers. Your account’s routing and data policies apply; Anki Agent does not enforce zero data retention.
- Keys are stored as plain text in `~/Library/Application Support/Anki Agent/.env`, with access restricted to your Mac account. Keep this file private. The app does not use Keychain.
- Settings, the search index, and logs are stored in the same Anki Agent folder.

Use citations to check AI answers against your cards and course materials.
