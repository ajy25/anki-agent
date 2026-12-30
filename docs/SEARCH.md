# Find the cards you want to study

Open **Search**. For local keyword lookup, leave **Question IDs**, **AI assist** and **Deep search** off and clear **Include similar notes** if it appears. AI assist and Deep search are mutually exclusive.

| Option | What happens | When to use it |
| --- | --- | --- |
| Question IDs | Match numeric child tags locally under one selected branch. | You have a list of IDs and your notes carry corresponding tags. |
| Keyword search | The app matches words and tags locally. No AI call. | You know a drug name, diagnosis, phrase, or tag. |
| Include similar notes | OpenRouter embeds a plain query. Desktop combines keyword and conceptual matches locally. | You remember a concept but your cards use different wording. |
| AI assist | AI explores keywords and tags and can also use semantic matches. | You know the topic but are unsure which terms or tags your deck uses. |
| Deep search | AI finds possible matches, then reviews short excerpts from those cards and keeps those it judges relevant. | You want cards meeting a specific criterion, or AI assist returns too many off-topic cards. |

All search modes require every tag you select in the sidebar. Selecting **High Yield** excludes notes tagged only **Low Yield**. A note tagged with both still matches. AI assist and Deep search keep your selection even when they try broader terms.

These options find cards. For an explanation that cites your cards, use **Tutor**.

## Find similar concepts in Desktop

Open **Semantic search** to review your deck and [build the optional index](MAC_SETUP.md#semantic-search). **Include similar notes** combines keyword results with conceptual matches. Desktop gives greater weight to matches in front and back text than mentions in tags or extra fields. It combines the keyword and vector rankings before paginating, so each note appears once. **Similar meaning** identifies a match from the semantic index alone. **Keyword + meaning** means both methods found it.

Plain queries with **Include similar notes** on go to OpenRouter for embedding. Within this search mode, quoted phrases and field operators use local lookup. Question IDs always stay local. The checkbox affects ordinary searches only. AI assist, Deep search and Tutor can use semantic matches whenever the index is enabled. The selected deck and sidebar tags still apply to Search. To stop embedding requests across modes, open **Semantic search → Turn off**. Your local index is kept.

## Keyword search: start with a term you know

Leave all search options off and enter something like `sucralfate`. You can also use a quoted phrase or a tag filter such as `tag:Pharmacology sucralfate`.

The app searches the text and tags it has indexed from your Anki collection. It does not ask a model to interpret your request or review the results. This is the quickest option when you know the wording you want.

### Filters, pages and question IDs

Keyword search filters by deck and tag before ranking and shows 30 notes per page. If a strict multiword search returns nothing, the app labels any results from a broader search. Check individual notes across pages to copy or move that selection. With no boxes checked, the buttons act on the displayed notes. A new search clears the selection.

Choose **Question IDs** to enter up to 100 numbers separated by spaces, commas or newlines. Select the exact parent of the numeric tags. For `Practice::SetA::123`, choose `Practice::SetA`. A sibling branch such as `Practice::SetB` is searched separately. A missing match may reflect missing tags or your active filters. **Copy full block** combines the matching notes from all pages, independent of the checkboxes.

**Card state** filters local searches to notes with at least one matching card in the chosen deck. Badges and block counts include all in-scope siblings of those notes. A mature card has a review interval of at least 21 days. Suspended and buried can overlap other categories.

After syncing, choose **Refresh deck**. Desktop refreshes its own index. Automatic semantic updates can [incur embedding charges](PRICING.md#estimating-a-semantic-index) for new or changed note text. An MCP client refreshes its separate snapshot with `collection_status(refresh=true)`. The [optional MCP vector tool](MCP.md#optional-vector-search) ignores edited notes until you update the matching vectors.

## Move cards to another deck

Finish syncing and quit Anki, or enable [Live](LIVE.md), pause reviews and close the Browser and editors. In Anki Agent, choose **Move to deck…** or the button showing the selected count above the results. Select a destination or type a new deck name. The summary appears automatically. Review the count, source decks and any warnings, then click **Move cards** at the top of the dialog. The button stays visible while you scroll through the notes.

The move includes all cards for the selected notes within the source deck and its subdecks, even if a card state filter is active. Changing the destination clears the previous summary. Press Enter in the destination field to recheck it. Only the Move button applies the change. Use **Recent changes** to undo a move.

## AI assist: let AI work out the search

Turn on **AI assist** and describe the cards you want. For example:

> Find cards about drugs that protect gastric ulcers.

1. **Interpret the request.** Your selected model chooses useful terms and concepts.
2. **Explore the deck.** It can look up or browse actual deck tags and try keyword searches to check possible matches. This can involve several AI calls.
3. **Build and run a search.** It chooses keywords, tag filters, and alternatives. The app runs that search and shows the matching cards, along with the search plan.

AI assist does not separately judge the relevance of every returned card. Results can match words, tags or the meaning of the query when semantic search is on. If the results are too broad, make the request more specific or try Deep search. If no cards appear, try different wording or search a known term directly.

## Deep search: add a relevance check

Turn on **Deep search** and describe what should count as a match. For example:

> Find gastric ulcer treatments that protect the mucosa rather than suppress acid.

1. **Find possible matches.** AI builds a broader keyword-and-tag search, using alternative terms, related tags and optional semantic matches to gather candidates. If the initial search finds nothing, the app tries loosening its filters.
2. **Narrow a broad request.** With more than **120 candidates**, the app pauses. Add a detail, choose a suggested topic and click **Refine**, or choose **Screen all … anyway** to continue with the candidate set.
3. **Review excerpts.** The model sees short front-and-back excerpts and topic tags, in small batches. It decides which candidates fit your request.
4. **Show the kept cards.** Each retained result has a brief reason for inclusion. The results also show how many candidates were kept or screened.

Deep search reviews **at most 400 candidates per search**. It does not read every full card in the collection: excerpts can be truncated, and cards outside the retrieved candidate set are not screened. It can miss relevant cards or exclude a useful card, so an empty result is not proof that your deck lacks the topic. Try a broader description or a keyword search if needed.

The extra review uses more AI calls and can take longer or consume more API credits than AI assist. It aims to filter out off-topic matches; it does not guarantee a more complete result set.

## Inspect what happened

The **search plan** shows the keywords and tags used. Expand **Thinking** to see search activity, progress, and any readable reasoning returned by the model. Some models return no reasoning text. Deep search also shows its keep/exclude outcome through the result counts and each kept card's reason.

Both AI options use the [model and effort](PRICING.md#reasoning-effort) selected at the top of the app, within the collection chosen in Setup. Selecting a deck in the Search sidebar limits the final results to that deck and its subdecks. OpenRouter and the selected model provider may receive questions, relevant deck text and tags. Keyword-only search stays local.

For setup and model choices, see the [Anki Agent setup guide](MAC_SETUP.md) and [model pricing table](PRICING.md#model-rates).
