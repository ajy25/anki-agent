# Demo videos

## MCP and Desktop overview

`public/demo.mp4` is a 30-second animated overview of Anki Agent, added on 2026-12-15 (1920×1080, H.264, 60 fps, AAC stereo). It replaces the earlier 17-second screen recording of Desktop 1.3.1.

Scenes, matching `public/demo.vtt`:

1. 0–3 s: "What if you could talk to your Anki deck?"
2. 3–6 s: Anki Agent MCP connecting Anki to ChatGPT.
3. 6–11 s: Finding the weakest AnKing subject by card maturity.
4. 11–16 s: Matching a lecture PDF to AnKing cards.
5. 16–21 s: Previewing a card move, approving it, and offering Undo.
6. 21–25 s: Anki Agent Desktop with Deep Search by question ID and a Tutor answer linked to its source card.
7. 25–30 s: Closing title with the website address.

The animation uses sample card counts, percentages and question IDs. It contains no personal collection data, API keys or credentials.

`public/demo-poster.jpg` is the frame at 2.5 s. `public/demo.vtt` supplies scene captions.

## Ambient Tutor

`public/ambient-tutor.mp4` shows a scripted review in Desktop 1.7.1 (40 seconds, 1920×1080, H.264, 30 fps, AAC stereo). It pairs the Tutor interface with simulated Anki cards. The responses, citations, usage and timings are examples.

1. Start Ambient with one-card lookahead enabled. The explanation stays hidden while you recall the answer.
2. Flip the first card to see the drug’s use, mechanism and adverse effects.
3. Advance to the next card and compare propofol with etomidate.
4. Open a numbered citation to see the source card, then ask a follow-up question.

`public/ambient-tutor-poster.jpg` shows the first flip. The video has on-screen captions. Its optional English track, `public/ambient-tutor.vtt`, is off by default. It places captions at the top to keep the on-screen text visible.

## Updating a video

Replace its MP4, poster and captions together. Change the matching `?v=` values in `public/index.html`, including the download link. Keep the public anchors `#demo` and `#ambient-demo` stable. Upload the same MP4 as a GitHub attachment and replace only the corresponding URL in the README demo table. Check that both attachments still render as players and both caption links reach the right video.
