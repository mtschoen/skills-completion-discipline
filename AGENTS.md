# Agent instructions for this repository

## Wrap mod: who the context nudge is for

The wrap mod's context nudge (`wrap/hooks/nudge.js`) is addressed to the agent, not to the owner. Its job is to make the agent wrap on its own at the next natural stopping point.

- Engine-queued and meta prompts, such as a background-task notification, count as carriers for the nudge. This is intended. In an unattended session or a mid-task chain link the owner may never type a prompt, so one of these can be the only prompt that arrives.
- Do not change the nudge to wait for an owner-typed prompt, and do not report delivery beside a system notification as a defect in review.
- The nudge has two stages, each sent once per session: a soft caution at the threshold (250K) and one instruction at 300K: "Wrap now. Start no new work. Hand running lanes over." Both are intended behavior the owner relies on (owner ruling of 2026-12-17, which replaced the 2026-12-16 ruling to keep the older, soft 300K text). Any change that moves the nudge elsewhere must carry both stages, and `wrap/tests/mod/nudge.test.ts` must keep failing if either is removed.
- Each stage goes out beside the next prompt or after the next tool result, whichever comes first (same ruling). With prompts alone, one long turn passed both marks unseen. Keep both carriers.
- In attended sessions the owner reads the context length from the status line and needs no reminder.

Owner ruling of 2026-11-28, recorded on [issue 81](https://gitea.fleet.sticktoitive.net/schoen/skills-completion-discipline/issues/81): "the nudge is for you, not for me. Especially for unattended sessions and mid-task links, I may never prompt at all. Keep it on engine prompts".

## Writing evals

Before writing or changing a skill eval, read [docs/writing-evals.md](docs/writing-evals.md): the no-skill control runs first and must fail, and the results show what the agent saw.
