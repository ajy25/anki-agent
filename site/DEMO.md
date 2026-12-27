# Demo videos

## Four ways to study with MCP

`public/demo.mp4` follows one study session with a simulated assistant and a disposable 45-card Anki collection (60 seconds, 1920×1080, H.264, 30 fps, AAC stereo). The prompts and interface are scripted. Anki Agent MCP supplied the counts and verified both edits on the sample collection.

1. **0:03 · Compare study progress.** Each anatomy topic has 15 cards. The shoulder, hip and knee groups have 3, 9 and 12 mature cards respectively. A mature card has a review interval of at least 21 days.
2. **0:13 · Match lecture topics.** The assistant compares three topics from a sample shoulder lecture against the collection. Two have matches. The third needs a closer look.
3. **0:24 · Draft a card.** After syncing and closing Anki, the student previews the front, back and destination before approving one new card in `Review::Shoulder`. The example uses [the suprascapular nerve’s motor distribution](https://www.ncbi.nlm.nih.gov/books/NBK557880/).
4. **0:36 · Organize missed questions.** Three sample question IDs match 12 unique cards. The student reviews a second preview and approves moving the 12 cards into the same deck, bringing its total to 13. The existing cards keep their schedules.

`public/demo-poster.jpg` shows the progress comparison at 11 seconds. `public/demo.vtt` supplies optional English captions at the top of the frame. The video already has on-screen captions, so leave the track off by default.

## Ambient Tutor

`public/ambient-tutor.mp4` shows a scripted review in Desktop 1.7.1 (40 seconds, 1920×1080, H.264, 30 fps, AAC stereo). It pairs the Tutor interface with simulated Anki cards. The responses, citations, usage and timings are examples.

1. Start Ambient with one-card lookahead enabled. The explanation stays hidden while you recall the answer.
2. Flip the first card to see the drug’s use, mechanism and adverse effects.
3. Advance to the next card and compare propofol with etomidate.
4. Open a numbered citation to see the source card, then ask a follow-up question.

`public/ambient-tutor-poster.jpg` shows the first flip. The video has on-screen captions. Its optional English track, `public/ambient-tutor.vtt`, is off by default. It places captions at the top to keep the on-screen text visible.

## Updating a video

Replace its MP4, poster and captions together. Change the matching `?v=` values in `public/index.html`, including the download link. Keep the public anchors `#demo` and `#ambient-demo` stable. Upload the same MP4 as a GitHub attachment and replace only the corresponding URL in the README demo table. Check that both attachments still render as players and both caption links reach the right video.
