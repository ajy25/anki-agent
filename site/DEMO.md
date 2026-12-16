# Demo video

`public/demo.mp4` is a 30-second animated overview of Anki Agent, added on 2026-12-15 (1920×1080, H.264, 60 fps, no audio). It replaces the earlier 17-second screen recording of Desktop 1.3.1.

Scenes, matching `public/demo.vtt`:

1. 0–3 s: "What if you could talk to your Anki deck?"
2. 3–6 s: Anki Agent MCP connecting Anki to ChatGPT.
3. 6–11 s: Finding the weakest AnKing subject by card maturity.
4. 11–16 s: Matching a lecture PDF to AnKing cards.
5. 16–21 s: Previewing a card move, approving it, and offering Undo.
6. 21–25 s: Anki Agent Desktop with Deep Search by question ID and a Tutor answer linked to its source card.
7. 25–30 s: Closing title with the website address.

The video is a motion-graphics illustration, not a screen recording. The card counts, percentages and question IDs are placeholders, and each data scene is labeled "Illustrative study data" on screen. No personal collection, API key or credentials appear.

`public/demo-poster.jpg` is the frame at 2.5 s. The video has no audio; `public/demo.vtt` supplies scene captions.

To update the demo, replace the MP4, poster and captions together. Change the `?v=` query on all three in `public/index.html` so browsers fetch the new files, and update this note.
