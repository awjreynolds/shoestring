# Set up Shoestring

For the coding agent, when the user says "set up". You run the program, ask the questions below, and run it again. The user types no command except a sign-in.

**Never:** buy anything, sign in, type a password or a key, or read a file with keys. Install nothing without a yes for that one thing. Never go around a refusal: show it.

## 1. Ask which vendor first

Ask which subscriptions the user wants to use. For Claude run `python3 -B setup.py check --vendor anthropic`, for ChatGPT use `--vendor openai`, for both use `--vendor both`. The other vendor's installer, sign-in, worker, hook and usage gauge are optional. Only Claude needs the weekly job. Once subscriptions are saved, run `python3 -B setup.py check`. It changes nothing. Each line says `ok`, `missing` or `cannot tell`, and how to repair it. Tell the user in a few words what is missing.

- **After one yes for each, you may:** install a program with the command in its line, and update one that is too old.
- **Only the user can:** sign in (`gh auth login`, `claude auth login`, `codex login`; a worker with a home of its own needs its own sign-in, with the command in its line), pay for a plan, open T3 Code for the first time, allow "Show in Usage" in its settings, and trust the hook of the Codex worker once (the line `worker guard of Codex` has the command, then `/hooks`). Give the command, wait, then check again. The sign-in to Codex comes before step 3, which refuses without it.

T3 Code must be there: it runs the threads, and no other thread runner is supported today. `subscriptions`, `T3 instances`, `worker guard` and `week of Claude Code` are repaired by step 3. An instance that the user made stays as it is: its line names what to change in T3 Code.

## 2. Ask

Ask these together, once:

1. **Which plan for each selected subscription?** A plan is free text and may stay empty. Never ask for an account name.
2. **With only one vendor:** say what is lost. No second company reviews the work, and nothing takes over when the week is used up. It works, and a second one can come later.
3. **Which folder may hold the state?** Propose `~/.local/state/shoestring`. It lies outside of every repository.
4. **How many builds at a time?** Propose the number in the line `memory`.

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
2. After a yes, run the same command with `--yes CODE`, the code that it printed last. The yes is for these changes only: when something is different by then, it refuses, and you show the new ones and ask again. It keeps a copy of each file of the user, changes only its own part, and puts this clone on the newest release, so that updates reach it. Before the first release there is none: the line `the factory follows releases` stays `missing`, and that stops nothing. A second run changes nothing. It also takes out the two hooks that an earlier version wrote for every session.
3. Run the check again. The line `memory alarm` says `it never ran`: start it with the command in that line, and again after each restart of the Mac. Without it no build starts. What is left is for the user, or comes with a later version of the factory.

With one Claude subscription it also gives launchd a small job, `~/Library/LaunchAgents/shoestring.week-of-claude.plist`. Every 10 minutes it asks Claude Code what is left of the week, without a terminal and without a model, and writes that for the gauge. When the status line of Claude Code writes it already, there is no job. A status line whose text does not show that counts as one when the files are there.

`python3 -B setup.py undo` takes back exactly what was written. A part that the user changed since then stays, and is named.

The copies lie in `~/.config/shoestring/copies`. They can hold keys, as the files themselves can, so only the user can read them, and `undo` deletes them.

## 4. The next step

`python3 -B orchestrator/new-project.py CHECKOUT --check 'COMMAND'` prepares the first project. COMMAND proves a branch of that project, for example `npm test`.
