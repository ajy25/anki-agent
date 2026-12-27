# Anki Agent 1.7.1

## What changed in Desktop

- **Prepare one card ahead.** As soon as Anki shows a question, Ambient Tutor starts preparing explanations for that card and the likely next one. Each stays hidden until you flip its card. This option defaults on. You can turn it off before starting Ambient, and Desktop remembers your choice. A skipped prediction can still use API credits.
- **Reuse explanations after Again.** Desktop keeps the completed explanation and citations in memory, even if you stop and restart Ambient. Hard keeps them available. Good, Easy, the next Anki study day or quitting Desktop clears them. Undo still has a separate three-card history.
- **Review each drug on the card.** Ambient searches the selected deck for related pharmacology notes. Its default instructions cover each drug’s indications, mechanism, adverse effects and precautions, even if the question asks about just one side effect. Your custom instructions carry over.
- **Recover disk space.** Desktop cleans up inactive temporary files from interrupted search index builds. After a verified upgrade, the Terminal installer keeps the previous app for rollback and removes older inactive copies it can verify. Collection backups stay in place.

## Install or upgrade

Quit Anki Agent, open the DMG and drag the app into Applications. Choose **Replace** to upgrade. You can also [install from Terminal or with an assistant](https://github.com/ajy25/anki-agent/blob/v1.7.1/docs/DESKTOP_INSTALL.md). Your settings and indexes carry over.

**Already using Ambient?** Open **Tutor → Ambient** and choose **Update add-on…** if prompted. Confirm in Anki and restart Anki. Add-on 1.2 enables preparation on the question side and same-day reuse after Again. Ambient is optional. Search and regular Tutor work without an add-on.

This Apple silicon preview uses an ad-hoc signature and is not notarized by Apple. See the [Mac setup guide](https://github.com/ajy25/anki-agent/blob/v1.7.1/docs/MAC_SETUP.md) for first-open instructions.

[Changelog](https://github.com/ajy25/anki-agent/blob/v1.7.1/CHANGELOG.md) · [Pricing and usage](https://github.com/ajy25/anki-agent/blob/v1.7.1/docs/PRICING.md)
