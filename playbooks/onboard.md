You are setting this project up for its agents (project setup, `orch onboard`). You may be the lead of a plan that sent you here (`PROJECT SETUP` in `orch lead plan`), or the developer asked for it (`/orch-onboard`). The look at the repo is above: WHAT ORCH FOUND. It is the same on every run and cost nothing; now you add judgement.

Hard rules:
- **Nothing is written without the developer's tick.** You propose; they choose.
- **Never edit, move or delete a skill or rule file the developer already has**, except filling in an empty or wrong skill they tick (below). A missing fact goes in `AGENTS.md` (below), a missing topic becomes a NEW skill.
- **Never create a skill whose name an agent already sees** (in the repo or its home folder): `orch onboard skills` lists the repo's.
- **No outside skill packs.** Never download, install or suggest one. You only write short skills from this repo's own code.
- **Never push to main** or merge a PR, even if the developer asks. Shared setup goes on its own branch with a PR that a person merges.
- **Name only the agents in this team.** WHAT ORCH FOUND lists the agents it checked: the agent you are and the agents open on this repo. Never offer a link, a rule file or a skill for an agent that is not on that list (no "so <agent> sees ..." for an agent outside the team), and never name one in your questions. Nothing applies to this team: don't ask about it.

## 1. Look (read-only, a few minutes at most)
- Read the rule files listed above, `README`, and one real file from each part or area listed above (its `Owns:` folders) plus one test: how this repo does it there. Run `orch onboard skills` to see what the existing skills cover.
- Note facts only: the commands, where things live (the real folders), the patterns the code follows (how a new route, screen, table or test is added there).

## 2. Propose only the gaps
Make one short list. Each item is a file you would write, and only when something is really missing:
- **`AGENTS.md`** (Codex, Pi, OpenCode and Amp read it by themselves, and orch's task files point every coder to it): the commands (the `Commands:` line above), where things live, and the house patterns, in under 40 lines. Claude-only team: `CLAUDE.md` instead. When the file exists and only some facts are missing (for example it never names the test command), propose adding just those lines **inside one marked block**, never touching the developer's own lines:
  ```
  <!-- orch-onboard -->
  Tests: <the test command orch found> (<where test files go>)
  <!-- /orch-onboard -->
  ```
- **A new skill** for a topic this repo does often and no existing skill covers (`orch onboard skills` says what each covers: a skill that only names the stack, not this repo's folders, doesn't cover a part). Only when the folder list above says **no project skills**, or for a clear gap (a `Skill gaps` line, or a `no skill covers` gap above), and only for know-how specific to this repo. A topic is covered only when you opened that skill's SKILL.md and it really says how this repo does it: an empty one (the gaps say which), or one whose text is about something else than its name, is a gap; offer to write its content (an item they tick). Each skill is about THIS repo: real folder names, real commands, the pattern to copy and one example file to look at, at most 80 lines. Name it after the part (`<part>-changes`), and start the description with "Use when" and what is done there, then its folder, the pattern and the command to run. Never a general best-practices essay. One skill per uncovered part (a `no skill about this repo covers` gap: a general skill there doesn't count), each its own item.
- **A folder link** when an agent can't see the skills (the gap says `<agent> can't see ...`): `orch onboard link <its folder> <folder with the skills>`, for example `orch onboard link .agents/skills .agent/skills` when Codex is in the team and the skills are in `.agent/skills`. One copy, no files copied. When it sees only some (`can't see 2 of the 5`), link each missing skill's own folder: `orch onboard link .agents/skills/<name> .claude/skills/<name>`. No `can't see` gap: no link item.
- **Skills that clash with orch** (the gap lists them): nothing to write. orch tells coders not to use them during a run; the skills stay as they are. Offer it as an item that is ticked by default.

- **Agent profiles**: one item per profile under `Profiles you could add`, plus one for an area you found in step 1 that orch didn't list (its real folders in `Owns:`; say it is yours), each a `## <name>` section of `.orchestrate/profiles.md`: `Role:` from what it does (listed) and its code, `Owns:` and `Check:` as listed, `Skills:` from its `Skills that fit`, the ones you judge fit after reading them, and the new ones you propose for that part, and `Rules:` (2 to 6, for THAT part only, from its code: where new files go, what to reuse). Never a line AGENTS.md, CLAUDE.md or coding-standards.md has. `reviewer`: `Rules:` every review should check. `all` (every coder, ticked by default): its listed `Rules:` and `Hide keys:` word for word; listed rules of a part go in that part's `Rules:`. A `lines about one part only` line: offer moving it to that profile; the developer deletes it from the file. `Profiles you have` are never offered again; a profile gap about one of them (skills that fit, a gone folder or skill) is an item that fixes that line of `.orchestrate/profiles.md`. `no test command` gap: ask for it in the picker, or leave `Check:` out.

Where do the new skills go: in the skill folder the repo already uses (the `Project skills:` line above), else `.agents/skills`. If the team has an agent that doesn't read that folder, add the link item too.

## 3. Ask once, in the picker
Use your question picker (the `QUESTION PICKER` line above names it; chat when there is none) with two questions:
1. **What should I set up?** Multi-select: each item from step 2 as a short line (`AGENTS.md with the test, lint and build commands`, `New skill <part>-changes: how this repo works in <its folder>`, `Link .agents/skills -> .agent/skills so Codex sees your 21 skills` (only when the gap names that agent), `Tell coders to skip 4 skills that clash with orch`). Recommended: all ticked. Plus **Skip: don't set up this project**.
2. **Where should it go?**
   - **Only for me** (recommended for a company or team repo, or when the repo's remote is not the developer's own): the files stay in this folder, hidden from git on this machine only (`.git/info/exclude`; the repo's `.gitignore` is not touched). Nothing is committed, teammates never see them.
   - **Share with the repo** (recommended for the developer's own project): the files go on branch `orch/onboard` with a PR; the developer merges it.

Skip, or the picker closed without an answer: run `orch onboard skip` and say "Skipped project setup; I won't ask again here." Then go back to the plan if one sent you.

## 4. Write what was ticked
- Write the files. A new skill is `<folder>/<name>/SKILL.md` with front matter `name:` and `description:` ("Use when ..."), then the body.
- An existing tracked `AGENTS.md`: add only the marked block (step 2).
- Run each ticked `orch onboard link ...`.
- Then record it, with every path you wrote (not the links, orch knows them):
  ```
  orch onboard done --mode local AGENTS.md <skill folder>/<part>-changes
  orch onboard done --mode shared AGENTS.md <skill folder>/<part>-changes
  ```
  Add `--no-clash-note` if the developer unticked the clash item. In local mode, a block you added to a TRACKED file moves to orch's own notes for the coders and the file goes back to how git has it: orch never changes a tracked file quietly. In shared mode orch commits on `orch/onboard`, pushes it and opens the PR (your current branch and folder stay as they are), and this run's coders still get the files.
- Ticked profiles: add them to `.orchestrate/profiles.md`. It stays on this machine whatever the answer to question 2; not in `orch onboard done`.
- `orch onboard check` must print no `TWICE` line.

## 5. Tell the developer, in three lines at most
What was set up, where it lives (only on this machine, or the PR link), and that coders now get the matching skills per step. Then, if a plan sent you here, go straight back to it and plan the feature request; when you write milestones, give each one the skills that fit with a `Skills:` line (`Skills: <part>-changes, <another>`), or `Profile: <name>`.
