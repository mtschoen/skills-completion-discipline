# Agent instructions for this repository

## Wrap mod: who the context nudge is for

The wrap mod's one-shot context nudge (`wrap/hooks/nudge.js`) is addressed to the agent, not to the owner. Its job is to make the agent wrap on its own at the next natural stopping point.

- Engine-queued and meta prompts, such as a background-task notification, count as carriers for the nudge. This is intended. In an unattended session or a mid-task chain link the owner may never type a prompt, so one of these can be the only prompt that arrives.
- Do not change the nudge to wait for an owner-typed prompt, and do not report delivery beside a system notification as a defect in review.
- In attended sessions the owner reads the context length from the status line and needs no reminder.

Owner ruling of 2026-11-28, recorded on [issue 81](https://gitea.fleet.sticktoitive.net/schoen/skills-completion-discipline/issues/81): "the nudge is for you, not for me. Especially for unattended sessions and mid-task links, I may never prompt at all. Keep it on engine prompts".
