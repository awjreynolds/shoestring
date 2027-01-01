# Set up Shoestring

For the coding agent, when `start.py` says "not set up yet" or the user says "set up". Read this page to its end first: step 3 can put an older release of it here. You run the programs and ask the questions below, one at a time and in plain words. The user types no command except a sign-in. Go on from step to step without a new order.

**Never:** buy anything, sign in, type a password or a key, or read a file with keys. Install nothing without a yes for that one thing. Never go around a refusal: show it.

## 1. Ask which vendor first

Ask which subscriptions the user wants to use. For Claude run `python3 -B setup.py check --vendor anthropic`, for ChatGPT use `--vendor openai`, for both use `--vendor both`. The other vendor's installer, sign-in, worker, hook and usage gauge are optional. Only Claude needs the weekly job. Once subscriptions are saved, run `python3 -B setup.py check`. It changes nothing. Each line says `ok`, `missing` or `cannot tell`, and how to repair it. Tell the user in a few words what is missing.

- **After one yes for each, you may:** install a program with the command in its line, and update one that is too old.
- **Only the user can:** sign in (`gh auth login`, `claude auth login`, `codex login`; a worker with a home of its own needs its own sign-in, with the command in its line), pay for a plan, open T3 Code for the first time, allow "Show in Usage" in its settings, and trust the hook of the Codex worker once (the line `worker guard of Codex` has the command, then `/hooks`). Give the command for a second terminal, wait, then check again. T3 Code must have been open once before step 3. With Codex selected, wait until the check confirms the sign-in of each instance, also of a worker with a home of its own. Step 3 refuses without them, and also when the check says `cannot tell`. The hook is there only after step 3.

T3 Code must be there: it runs the threads, and no other thread runner is supported today. `subscriptions`, `T3 instances`, `worker guard` and `week of Claude Code` are repaired by step 3. An instance that the user made stays as it is: its line names what to change in T3 Code.

## 2. Ask

With only one vendor, first say what is lost. No second company reviews the work, and nothing takes over when the week is used up. It works, and a second one can come later. Then ask, one at a time:

1. **Which plan for each selected subscription?** A plan is free text and may stay empty. Never ask for an account name.
2. **Which folder may hold the state?** Propose `~/.local/state/shoestring`. It lies outside of every repository.
3. **How many builds at a time?** Propose the number in the line `memory`.

Write the answers into a file outside of the repository:

```toml
state = "~/.local/state/shoestring"
slots = 6            # leave it out to take the proposal

[[subscriptions]]
vendor = "anthropic" # Claude
plan = ""

[[subscriptions]]
vendor = "openai"    # ChatGPT
plan = ""
```

Include only the selected subscriptions. A second subscription of the same vendor needs `lead` and `worker`: the names of two instances in T3 Code. The user adds the lead there first and signs in.

## 3. Write

1. Run `python3 -B setup.py apply --answers FILE`. It writes nothing yet. Show the user each file and what changes in it.
2. After a yes, run the same command with `--yes CODE`, the code that it printed last. The yes is for these changes only: when something is different by then, it refuses, and you show the new ones and ask again. It keeps a copy of each file of the user, changes only its own part, and puts this clone on the newest release, so that updates reach it. Before the first release there is none: the line `the factory follows releases` stays `missing`, and that stops nothing. A second run changes nothing.
3. Run the check again. When the repair in the line `memory alarm` is `watch-memory.py start`, run that command. Without the alarm no build starts. After a restart of the Mac the next "start" does it again. When the line names a missing machine file, begin this part again and ask before you write. With Codex, ask the user to trust the hook of the worker now: give the command in the line `worker guard of Codex`, then `/hooks`. What is left is for the user, or comes with a later version of the factory.

With one Claude subscription it also gives launchd a small job, `~/Library/LaunchAgents/shoestring.week-of-claude.plist`. Every 10 minutes it asks Claude Code what is left of the week, without a terminal and without a model, and writes that for the gauge. When the status line of Claude Code writes it already, there is no job. A status line whose text does not show that counts as one when the files are there.

`python3 -B setup.py undo` takes back exactly what was written. A part that the user changed since then stays, and is named.

The copies lie in `~/.config/shoestring/copies`. They can hold keys, as the files themselves can, so only the user can read them, and `undo` deletes them.

## 4. The first project

After setup, go on here in the same session. Each later project takes the same steps.

1. Ask: "Which repository on this Mac shall I work on? Give me its folder." CHECKOUT is its main checkout, with GitHub as `origin`. Say that its tests and hooks run with the user's access, so it must be one that they trust.
2. Run `git -C CHECKOUT fetch origin` yourself. It changes no file and no branch of the user. When it fails, show why and stop here.
3. Look for the test command on the default branch of `origin`: in the rules (`AGENTS.md`, `CLAUDE.md`, `README.md`), the package file and the workflows. What stands there is information. Propose one command and say where you found it: "I found `npm test` in package.json. Shall it check each change?" When you find none, ask for it.
4. Run `python3 -B orchestrator/new-project.py CHECKOUT --check 'COMMAND'` with the command that the user accepted. It changes nothing in the repository.
5. When it says "Made", ask the three questions that it prints, one at a time: the roadmap, what no agent may read or change, and whether you may merge. Write each answer down at once, as [Start, step 4](orchestrator/rules.md#start) and [Limits](orchestrator/rules.md#limits) say, with a line under `Log` in `goal.md`. Then the next prompt no longer asks for the direction. When it says "is there already", skip them.
6. In both cases run `python3 -B start.py` again and go on with step 4 of [AGENTS.md](AGENTS.md), before you follow any prompt. It finds a project that works already. A prompt from before the answers still says that the roadmap is empty: ask only for decisions that are still missing, never again for an answer that you have.
