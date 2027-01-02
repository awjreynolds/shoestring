"""For the tests: plant a fault in a copy of the merge program and name the test that catches it.

usage: merge_faults.py [WORDS]
Without WORDS it plants all of them, four side by side. It ends with 1 when one is not caught.
"""

import concurrent.futures
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MERGE, REDS, TIDY = "merge-when-green.py", "red_runs.py", "tidy.py"
RUNNERS = "runners.py"
FILES = {
    "test_merge_when_green": ("Judge", "Repositories"),
    "test_train": ("Lean", "Together", "Dry", "Probes", "Pulls"),
    "test_after_merge": ("Joins", "Reds", "Clean"),
    "test_merge_projects": ("Projects",),
    "test_merge_bases": ("Base", "Member", "NoRemoteCheck"),
    "test_merge_places": ("Address", "Fork", "Inside", "LocalBranch"),
    "test_merge_restart": ("Restart",),
    "test_merge_drafts": ("Drafts", "Stop"),
    "test_handover": ("TwoProjects",),
    "test_train_room": ("Room",),
}
# What is wrong, the program, its text, the text of the fault, and the test that catches it.
FAULTS = [
    (
        "retry: an unchanged open pull halts after the first lost reply",
        MERGE,
        '            and not train.get("retried")',
        "            and False",
        "Base.test_an_open_pull_gets_one_more_try_after_a_lost_merge_call",
    ),
    (
        "retry: a second lost reply permits another merge call",
        MERGE,
        '            and not train.get("retried")',
        "",
        "Base.test_a_second_lost_merge_call_halts_the_train",
    ),
    (
        "landing: a stale open reply discards the interrupted merge",
        MERGE,
        '    if view["state"] != "MERGED" and not train.get("landed"):\n',
        '    if view["state"] != "MERGED" and not train.get("landed"):\n        scrap(base, "")\n        return\n',
        "Base.test_a_stale_reply_after_a_crash_cannot_hide_a_merge_elsewhere",
    ),
    (
        "landing: an older success counts over a later failure",
        MERGE,
        'max(exact, key=lambda run: run["databaseId"], default=None)',
        'max(exact, key=lambda run: run["conclusion"] == "success", default=None)',
        "Base.test_a_newer_failed_run_blocks_both_bases_in_either_order",
    ),
    (
        "landing: a withdrawn grant still allows a merge",
        MERGE,
        '        if not grants.merges(rounds.LEAD["folder"]):',
        "        if False:",
        "Base.test_a_withdrawn_grant_stops_an_approved_merge",
    ),
    (
        "landing: cleanup overlooks a busy nested worktree",
        TIDY,
        "busy_inside = here and works(row) and here.is_relative_to(folder.resolve())",
        "busy_inside = False",
        "Clean.test_a_running_job_in_an_ignored_subfolder_keeps_both_worktrees",
    ),
    (
        "landing: cleanup loses an ignored draft",
        TIDY,
        "        if not output(path):",
        "        if False:",
        "Clean.test_an_ignored_draft_stays_with_its_original_bytes",
    ),
    (
        "landing: cleanup looks only at the first two hundred open pulls",
        MERGE,
        (
            '            for side in ("--head", "--base")\n'
            "            for row in json.loads(\n"
            '                gh("pr", "list", side, branch, "--limit", "1", "--json", "number")\n'
            "            )"
        ),
        (
            '            for row in json.loads(gh("pr", "list", "--limit", "200", "--json", '
            '"number,headRefName,baseRefName"))\n'
            '            if branch in (row["headRefName"], row["baseRefName"])'
        ),
        "Clean.test_an_open_pull_request_beyond_the_first_page_keeps_the_branch",
    ),
    (
        "landing: a success hides an unfinished check of the same name",
        MERGE,
        "return done and {name for name, states",
        "return {name for name, states",
        "Member.test_a_second_workflow_with_the_same_check_name_must_finish",
    ),
    (
        "landing: git quotes a file of the checks",
        MERGE,
        'git("diff", "--name-only", "-z", "--no-renames", *between).split("\\0")[:-1]',
        'git("diff", "--name-only", "--no-renames", *between).splitlines()',
        "Base.test_a_quote_in_a_workflow_name_still_requires_review",
    ),
    (
        "landing: git quotes a source file",
        MERGE,
        'git("diff", "--name-only", "-z", "--no-renames", *between).split("\\0")[:-1]',
        'git("diff", "--name-only", "--no-renames", *between).splitlines()',
        "Base.test_a_quote_in_a_source_name_still_requires_a_run",
    ),
    (
        "landing: go-on clears a halt in another project",
        MERGE,
        "        rounds.own_state()\n        HALT.unlink",
        "        HALT.unlink",
        "Projects.test_go_on_leaves_another_projects_halt_alone",
    ),
    (
        "landing: an unrelated missing run stops all merges",
        MERGE,
        'reds(pull, pull["headRefOid"], optional=True)',
        'reds(pull, pull["headRefOid"])',
        "Reds.test_missing_diagnostics_of_an_unapproved_pull_do_not_stop_merges",
    ),
    (
        "a join that changed a source file keeps its approval",
        MERGE,
        ("return f\"it differs from a plain merge in {', '.join(other[:5])}\" if other else None"),
        "return None",
        "Joins.test_a_join_that_changed_a_source_file_ends_the_approval",
    ),
    (
        "a join with another history keeps its approval",
        MERGE,
        ("len(parents) != 2\n        or parents[0] != commit\n        or not"),
        ("False\n        or False\n        or not"),
        "Joins.test_a_join_with_one_more_commit_ends_the_approval",
    ),
    (
        "the joined base need not be next",
        MERGE,
        'or not holds(f"refs/remotes/origin/{WORK}", parents[1])',
        "",
        "Joins.test_a_join_of_something_else_ends_the_approval",
    ),
    (
        "a failed join keeps its approval",
        MERGE,
        '        end(number, commit, f"not joined',
        ('        if number: return\n        end(number, commit, f"not joined'),
        "Joins.test_a_refused_join_ends_the_approval_and_names_an_unpushed_commit",
    ),
    (
        "nothing is joined after a merge",
        MERGE,
        "        for other, commit in load().items()\n",
        "        for other, commit in ()\n",
        "Joins.test_a_clean_join_moves_the_approval_and_is_merged",
    ),
    (
        "a merge into the release joins others",
        MERGE,
        "        if base == WORK\n        and approved(other",
        "        if approved(other",
        "Joins.test_a_merge_into_release_joins_nothing",
    ),
    (
        "a branch for the release is joined",
        MERGE,
        (
            "        if not approved(number, WORK, commit):\n"
            '            commit = ""\n'
            "        if commit and number in riding():\n"
            "            continue\n"
            "        if commit:\n"
            '            fields = "state,headRefOid,baseRefName,headRefName,'
            'isCrossRepository,isDraft"\n'
            '            view = heed(number, asked("pr", number, fields))\n'
            '            if view["isCrossRepository"]:\n'
            '                end(number, commit, f"it is not joined with {WORK}, {FORK}")\n'
            '            elif (view["state"], view["baseRefName"]) == ("OPEN", WORK):\n'
        ),
        (
            "        if commit and number in riding():\n"
            "            continue\n"
            "        if commit:\n"
            '            fields = "state,headRefOid,baseRefName,headRefName,'
            'isCrossRepository,isDraft"\n'
            '            view = heed(number, asked("pr", number, fields))\n'
            '            if view["isCrossRepository"]:\n'
            '                end(number, commit, f"it is not joined with {WORK}, {FORK}")\n'
            '            elif view["state"] == "OPEN":\n'
        ),
        "Base.test_nothing_is_joined_for_another_approval",
    ),
    (
        "conflicts with the release are joined",
        MERGE,
        ("if base != WORK:\n        end(number, commit, CONFLICT)"),
        ('if base == "other":\n        end(number, commit, CONFLICT)'),
        "Joins.test_release_is_never_joined",
    ),
    (
        "the old head after a join ends the approval",
        MERGE,
        'if verdict == f"the head is now {moved[number]}":',
        "if False:",
        "Joins.test_a_late_answer_about_the_new_head_is_awaited",
    ),
    (
        "a running long-files run is green",
        MERGE,
        '        return f"{SUITE} is {going[0]}"',
        '        return ""',
        "Lean.test_a_missing_run_is_started_once_and_awaited",
    ),
    (
        "an ancestor with other Lean files counts",
        MERGE,
        "return holds(commit, old) and not lean_changed(old, commit)",
        "return holds(commit, old)",
        "Lean.test_a_run_on_an_ancestor_counts_until_a_lean_file_changes",
    ),
    (
        "a run on an unrelated commit counts",
        MERGE,
        "return holds(commit, old) and not lean_changed(old, commit)",
        "return not lean_changed(old, commit) or True",
        "Lean.test_a_green_run_of_another_suite_or_commit_does_not_count",
    ),
    (
        "train: only the first of three is aboard",
        MERGE,
        "    rows = alone or ready\n",
        "    rows = ready[:1]\n",
        "Together.test_three_approved_ones_need_one_run_and_land_as_the_tested_tree",
    ),
    (
        "train: the branch stays",
        MERGE,
        '        if there == [train["commit"]]:',
        "        if False:",
        "Together.test_three_approved_ones_need_one_run_and_land_as_the_tested_tree",
    ),
    (
        "train: a late one starts a second train",
        MERGE,
        ('        if base not in state()["trains"]:\n            board'),
        ("        if True:\n            board"),
        "Together.test_one_approved_during_the_run_waits_for_the_next_train",
    ),
    (
        "train: a moved base does not end it",
        MERGE,
        'return "" if tip_of(base) == train["tip"] else f"{base} changed"',
        'return ""',
        "Together.test_a_merge_by_hand_during_the_run_ends_the_train",
    ),
    (
        "train: a lost approval does not end it",
        MERGE,
        "if not approved(number, base, head)]",
        "if False]",
        "Probes.test_an_approval_that_goes_during_the_last_looks_stops_the_merge",
    ),
    (
        "train: imports are not followed",
        MERGE,
        "            left += [module",
        "            [module",
        "Together.test_a_red_file_with_one_author_takes_out_that_one_only",
    ),
    (
        "train: a red run sends all away",
        MERGE,
        "    if len(guilty) == 1:",
        "    if guilty:",
        "Together.test_red_files_of_two_authors_send_each_alone",
    ),
    (
        "train: nobody goes alone after a red run",
        MERGE,
        "        alone = [number for number, _ in members]\n",
        "",
        "Together.test_a_red_file_without_an_author_sends_each_alone",
    ),
    (
        "train: a new toolchain is never at fault",
        MERGE,
        ' or red and LEAN.fullmatch(name) and not name.endswith(".lean")',
        "",
        "Together.test_a_toolchain_can_break_every_file",
    ),
    (
        "train: a red local check is not asked",
        MERGE,
        "(red := local(train, tested))",
        '(red := "")',
        "Together.test_a_red_local_check_ends_the_train_too",
    ),
    (
        "train: a member is joined during the run",
        MERGE,
        ("        if commit and number in riding():\n            continue\n"),
        "",
        "Together.test_a_member_is_not_joined_during_the_run",
    ),
    (
        "1: a hand commit is not noticed after the merge",
        MERGE,
        '    if tree(new) != tree(train["result"]):',
        "    if False:",
        ("Probes.test_a_commit_by_hand_at_the_last_second_stops_everything_until_the_lead_answers"),
    ),
    (
        "1: the program goes on after a difference",
        MERGE,
        ("    if HALT.exists():\n        return\n"),
        "",
        ("Probes.test_a_commit_by_hand_at_the_last_second_stops_everything_until_the_lead_answers"),
    ),
    (
        "1: go-on does nothing",
        MERGE,
        "        HALT.unlink(missing_ok=True)",
        "        pass",
        ("Probes.test_a_commit_by_hand_at_the_last_second_stops_everything_until_the_lead_answers"),
    ),
    (
        "1: the last look at the approvals is left out",
        MERGE,
        "        if why := broken(base, train):\n            return why\n        verdict = look(",
        "        verdict = look(",
        "Probes.test_an_approval_that_goes_during_the_last_looks_stops_the_merge",
    ),
    (
        "1: the merge of a train is noted in two steps",
        MERGE,
        'scrap(base, "", **done | {"clean": more | done["clean"]})',
        'note(**done | {"clean": more | done["clean"]})\n    scrap(base, "")',
        "Together.test_a_program_that_ends_before_it_clears_the_train_goes_on",
    ),
    (
        "1: a merge that is not visible yet ends the train",
        MERGE,
        ("    if verdict == MERGED:\n        linger(base, train,"),
        ("    if verdict == MERGED:\n        leave(base, train,"),
        "Base.test_a_merge_by_hand_that_the_base_does_not_show_yet_is_awaited",
    ),
    (
        "1: the approval ends while the merge is not visible",
        MERGE,
        "(verdict != MERGED or number not in riding())",
        "True",
        "Base.test_a_merge_by_hand_that_the_base_does_not_show_yet_is_awaited",
    ),
    (
        "2: a taken branch is moved on",
        MERGE,
        'f"--force-with-lease={ref}:", "origin", f"{commit}:{ref}")',
        '"origin", f"{commit}:{ref}")',
        "Probes.test_a_branch_with_the_name_of_a_train_that_is_not_ours_stays",
    ),
    (
        "2: a taken branch is used",
        MERGE,
        ('    if there and there != [commit]:\n        return ""\n'),
        "",
        "Probes.test_a_branch_with_the_name_of_a_train_that_is_not_ours_stays",
    ),
    (
        "2: a moved train branch is deleted",
        MERGE,
        (
            '        if there == [train["commit"]]:\n'
            "            act(\n"
            '                f"delete {ref} on GitHub",\n'
            '                lambda ref=ref, commit=train["commit"]:'
        ),
        (
            "        if there:\n"
            "            act(\n"
            '                f"delete {ref} on GitHub",\n'
            "                lambda ref=ref, commit=there[0]:"
        ),
        "Probes.test_a_train_branch_that_somebody_moved_is_not_deleted",
    ),
    (
        "2: the run of somebody else is cancelled",
        MERGE,
        'if runners.has(run["displayTitle"], row["request"]):',
        'if commit in run["displayTitle"]:',
        "Probes.test_a_run_of_somebody_else_on_the_same_commit_is_never_cancelled",
    ),
    (
        "2: the own run goes on",
        MERGE,
        'lambda run=run: gh("run", "cancel", str(run))',
        "lambda: None",
        "Together.test_a_head_that_moves_during_the_run_ends_the_train_and_its_run",
    ),
    (
        "3: the approvals have no lock",
        MERGE,
        "        fcntl.flock(lock, fcntl.LOCK_EX)\n",
        "",
        "Probes.test_an_approval_that_comes_while_another_one_ends_is_kept",
    ),
    (
        "3: the merge does not hold the lock",
        MERGE,
        (
            "    with approvals() as table:\n"
            '        for number, commit in train["members"]:\n'
            "            if why"
        ),
        (
            "    table = granted()\n"
            "    if True:\n"
            '        for number, commit in train["members"]:\n'
            "            if why"
        ),
        "Probes.test_nobody_can_approve_during_a_merge",
    ),
    (
        "3: an end takes out a newer approval",
        MERGE,
        'if table.get(number, {}).get("commit") == commit:',
        "if number in table:",
        "Probes.test_the_end_of_an_old_commit_leaves_a_newer_approval",
    ),
    (
        "3: a member that changed on GitHub is merged",
        MERGE,
        '        return f"#{number} changed on GitHub"\n',
        "        pass\n",
        "Together.test_a_member_that_changes_during_the_last_look_stops_the_merge",
    ),
    (
        "4: a train that stands still is not told",
        MERGE,
        ('    elif not train["told"] and time.time() - train["since"] > 60 * TRAIN_MINUTES:'),
        "    elif False:",
        "Probes.test_what_stands_still_is_told_once_with_its_reason",
    ),
    (
        "4: it is told at each look",
        MERGE,
        "        keep(base, told=True)\n",
        "",
        "Probes.test_what_stands_still_is_told_once_with_its_reason",
    ),
    (
        "4: one that is not ready is not told",
        MERGE,
        '        overdue(number, commit, verdict == "wait" and base == WORK)\n',
        "",
        "Probes.test_one_that_is_not_ready_is_told_once_and_holds_nobody",
    ),
    (
        "4: that is told at each look",
        MERGE,
        "        waiting[number][2] = True\n",
        "",
        "Probes.test_one_that_is_not_ready_is_told_once_and_holds_nobody",
    ),
    (
        "4: a blocked member holds the train",
        MERGE,
        '(view["state"], view["headRefOid"]) != ("OPEN", commit):',
        '(view["state"], view["headRefOid"]) != ("OPEN", commit) or look(number, commit, base) != "merge":',
        "Probes.test_a_member_that_is_blocked_after_the_start_does_not_hold_the_train",
    ),
    (
        "5: a red group is taken apart at once",
        MERGE,
        '        report(f"train {names(train)}: {why}\\nNo',
        '        for row in members:\n            board([row], base)\n            ride(base, set(), set())\n        report(f"train {names(train)}: {why}\\nNo',
        "Probes.test_a_red_group_is_taken_apart_in_later_rounds",
    ),
    (
        "pull: its red check is not read",
        MERGE,
        '        verdict, keys = reasons_of(train["pull"], train["commit"], verdict)\n',
        "",
        "Pulls.test_its_red_check_ends_it_and_each_goes_alone",
    ),
    (
        "pull: one look at its checks is enough",
        MERGE,
        '        verdict = twice(train["pull"], verdict, green)\n',
        "",
        "Pulls.test_it_waits_for_its_checks_at_two_looks",
    ),
    (
        "pull: it stays open",
        MERGE,
        ('gh(\n                    "pr", "close", pull, "--comment", said\n                )'),
        "None",
        "Pulls.test_its_red_check_ends_it_and_each_goes_alone",
    ),
    (
        "pull: a restart opens a second one",
        MERGE,
        "    if not found:\n",
        "    if True:\n",
        "Pulls.test_a_program_that_ends_after_it_opened_one_finds_it_again",
    ),
    (
        "pull: a train is a stranger",
        MERGE,
        'not pull["headRefName"].startswith("train/")',
        "True",
        "Pulls.test_nobody_is_told_about_the_checks_of_a_train",
    ),
    (
        "pull: a single one gets a train",
        MERGE,
        ("if len(chosen) == 1\n        else"),
        ("if False\n        else"),
        "Pulls.test_a_single_one_gets_no_train",
    ),
    (
        "pull: a member that stays open is not told",
        MERGE,
        '            report(f"PR {number} at {commit} is in {base}, but its',
        '            str(f"PR {number} at {commit} is in {base}, but its',
        "Pulls.test_a_member_that_github_does_not_call_merged_is_told",
    ),
    (
        "pull: nobody waits until a member is merged",
        MERGE,
        "elif time.time() - since < 60 * MERGED_MINUTES:",
        "elif False:",
        "Pulls.test_a_member_that_github_does_not_call_merged_is_told",
    ),
    (
        "release: two go together",
        MERGE,
        '    if base != WORK:\n        return f"{base} takes no trains"\n',
        "",
        "Pulls.test_two_into_release_are_tested_and_merged_one_by_one",
    ),
    (
        "single: other Lean files of the base are not proved",
        MERGE,
        "base == WORK and outdated(*chosen[0], tip)",
        "False",
        "Pulls.test_one_behind_other_lean_files_is_joined_first",
    ),
    (
        "the paths of the settings do not decide which need a run",
        MERGE,
        're.compile(work["changed"])',
        're.compile("plans/.*")',
        "Lean.test_a_missing_run_is_started_once_and_awaited",
    ),
    (
        "a run of any suite counts",
        MERGE,
        "if tested(run)[:1] == (SUITE,)]",
        "if tested(run)]",
        "Lean.test_a_green_run_of_another_suite_or_commit_does_not_count",
    ),
    (
        "the bases are swapped",
        MERGE,
        'SUITE, LEAN, LONG = needs(MACHINES.get("needs", []))',
        'SUITE, LEAN, LONG = needs(MACHINES.get("needs", []))\nWORK, RELEASE = RELEASE, WORK',
        "Joins.test_a_clean_join_moves_the_approval_and_is_merged",
    ),
    (
        "a merged request inside an approved one is forgotten",
        MERGE,
        ' | {"clean": more | done["clean"]}',
        "",
        "Clean.test_a_merged_request_inside_an_approved_one_is_cleaned_up_too",
    ),
    (
        "each listed request counts as merged with the approved one",
        MERGE,
        '        if row["headRefOid"] in inside',
        "",
        "Clean.test_only_what_the_merge_holds_is_cleaned_up_with_it",
    ),
    (
        "what an earlier merge carried is carried again",
        MERGE,
        """, f"^{train['tip']}").split()""",
        ").split()",
        "Clean.test_what_an_earlier_merge_carried_is_not_told_again",
    ),
    (
        "a fork counts as merged with the approved one",
        MERGE,
        '        and not row["isCrossRepository"]\n',
        "",
        "Clean.test_only_what_the_merge_holds_is_cleaned_up_with_it",
    ),
    (
        "a dirty folder is removed",
        TIDY,
        '"--untracked-files=normal", where=folder):',
        '"--untracked-files=normal", where=folder) and False:',
        "Clean.test_a_dirty_folder_stays",
    ),
    (
        "git is told to remove a dirty folder",
        TIDY,
        'git("status", "--porcelain", "--untracked-files=normal", where=folder):',
        'git("status", "--porcelain", "--untracked-files=no", where=folder):',
        "Clean.test_a_dirty_folder_stays",
    ),
    (
        "inner repositories are not looked at",
        TIDY,
        "    return sorted(found, reverse=True)",
        "    return []",
        "Clean.test_a_dirty_inner_repository_stays",
    ),
    (
        "settling a thread hides its unfinished work",
        TIDY,
        'if not works(row) and row["settled"]:',
        'if row["settled"]:',
        "Clean.test_a_working_thread_keeps_the_folder",
    ),
    (
        "a folder with a working thread is removed",
        "job_rows.py",
        'return row["status"] not in ENDED or any(row.get(name) for name in waits)',
        "return False",
        "Clean.test_a_working_thread_keeps_the_folder",
    ),
    (
        "a background task is not work",
        "job_rows.py",
        '"pendingBackgroundTasks", ',
        "",
        "Clean.test_a_working_thread_keeps_the_folder",
    ),
    (
        "an unmerged commit is dropped with its folder",
        TIDY,
        'if not holds(tip, git("rev-parse", "HEAD", where=folder)):',
        "if False:",
        "Clean.test_an_unmerged_commit_keeps_the_folder",
    ),
    (
        "a newer branch on GitHub is deleted",
        TIDY,
        "if holds(tip, remote[0]):",
        "if True:",
        "Clean.test_a_newer_commit_on_github_keeps_that_branch",
    ),
    (
        "a branch that another pull request uses is deleted",
        TIDY,
        "    if used:",
        "    if False:",
        "Clean.test_a_branch_that_another_pull_request_uses_stays",
    ),
    (
        "the base for work is deleted after a merge into the release",
        TIDY,
        'KEPT = {SETTINGS["train"].get(name) for name in ("work", "release")}',
        "KEPT = set()",
        "Clean.test_the_bases_are_never_deleted",
    ),
    (
        "the thread is not settled",
        TIDY,
        't3("settle", row["threadId"])',
        "None",
        "Clean.test_everything_goes",
    ),
    (
        "a dry run acts",
        MERGE,
        ('    if DRY:\n        print("WOULD", text)\n    else:\n        do()'),
        ('    print("WOULD", text)\n    if do:\n        do()'),
        "Clean.test_a_dry_run_clears_no_train",
    ),
    (
        "a dry run hides why a pull request goes alone",
        MERGE,
        "    why = apart(number, base)\n",
        '    why = ""\n',
        "Dry.test_a_red_train_without_a_culprit_is_named",
    ),
    (
        "a dry run gives a member of a train a reason",
        MERGE,
        '    if number in state()["alone"]:\n        return',
        "    if DRY:\n        return",
        "Dry.test_members_of_a_train_get_no_reason",
    ),
    (
        "a dry run hides changed files of the checks",
        MERGE,
        "if not why and (found :=",
        "if False and (found :=",
        "Dry.test_files_of_the_checks_are_named_up_to_three",
    ),
    (
        "a dry run gives a closed one a reason",
        MERGE,
        '    if view["state"] != "OPEN" or view["isDraft"]:\n        return ""\n',
        '    if view["isDraft"]:\n        return ""\n',
        "Dry.test_a_closed_one_is_told_without_a_fetch",
    ),
    (
        "a dry run fetches for a draft",
        MERGE,
        '    if view["state"] != "OPEN" or view["isDraft"]:\n        return ""\n',
        '    if view["state"] != "OPEN":\n        return ""\n',
        "Dry.test_a_waiting_draft_moves_no_local_ref",
    ),
    (
        "a dry run gives a head that moved a reason",
        MERGE,
        '    if view["headRefOid"] != commit or view["baseRefName"] != base:\n        return ""\n',
        '    if view["baseRefName"] != base:\n        return ""\n',
        "Dry.test_a_moved_head_on_stable_gets_no_reason",
    ),
    (
        "a dry run gives another base a reason",
        MERGE,
        '    if view["headRefOid"] != commit or view["baseRefName"] != base:\n        return ""\n',
        '    if view["headRefOid"] != commit:\n        return ""\n',
        "Dry.test_another_base_gets_no_reason",
    ),
    (
        "the same red is told at every look",
        MERGE,
        ("        if rows.keys() <= set(told):\n            continue\n"),
        "",
        "Reds.test_the_reason_of_another_one_is_told_once_and_again_for_a_new_run",
    ),
    (
        "an approved red is told again as not approved",
        MERGE,
        "        heard(keys)\n    return ready",
        "    return ready",
        "Reds.test_the_reason_of_an_approved_one_is_told_once",
    ),
    (
        "old reds are told at the first look",
        MERGE,
        'if state()["told"] is None:',
        "if False:",
        "Reds.test_what_was_red_before_the_first_look_is_not_news",
    ),
    (
        "a limit is started again without end",
        REDS,
        'if all(passing) and facts["run_attempt"] == 1 and restart(run, 1):',
        'if all(passing) and restart(run, facts["run_attempt"]):',
        "Reds.test_a_job_at_the_limit_runs_once_more",
    ),
    (
        "a limit is never started again",
        REDS,
        'if all(passing) and facts["run_attempt"] == 1 and restart(run, 1):',
        "if False:",
        "Reds.test_a_job_at_the_limit_runs_once_more",
    ),
    (
        "each cancelled job is a limit",
        REDS,
        ('return any("exceeded the maximum execution time" in note["message"] for note in notes)'),
        "return True",
        "Reds.test_a_cancelled_job_is_not_a_limit",
    ),
    (
        "a missing build is not named",
        REDS,
        "if MISSING.search(block)",
        "if False",
        "Reds.test_the_reason_of_an_approved_one_is_told_once",
    ),
    (
        "a reason has more than six lines",
        REDS,
        "if len(lines) > LINES:",
        "if False:",
        "Reds.test_at_most_six_lines",
    ),
    (
        "lines of green steps are told",
        REDS,
        'for step in steps if "##[error]" in step',
        "for step in steps",
        "Reds.test_the_reason_of_an_approved_one_is_told_once",
    ),
    (
        "disposable: the settings of a Lake build keep the folder",
        TIDY,
        'parent.name in {"build", "config"}',
        'parent.name == "build"',
        "Clean.test_ignored_build_output_does_not_keep_a_worktree",
    ),
    (
        "disposable: a virtual environment keeps the folder",
        TIDY,
        '"target", ".venv", ',
        '"target", ',
        "Clean.test_ignored_build_output_does_not_keep_a_worktree",
    ),
    (
        "disposable: the setting has no effect",
        TIDY,
        "ignored(folder, git, DISPOSABLE)",
        "ignored(folder, git)",
        "Clean.test_a_disposable_folder_of_the_settings_does_not_keep_the_worktree",
    ),
    (
        "disposable: a folder of the same name further down is given up",
        TIDY,
        "any(top in path.parents for top in given_up)",
        "any(top.name in path.parts for top in given_up)",
        "Clean.test_a_draft_outside_the_disposable_folder_stays",
    ),
    (
        "disposable: the setting also judges an inner worktree",
        TIDY,
        "ignored(place, git)",
        "ignored(place, git, DISPOSABLE)",
        "Clean.test_the_disposable_folder_does_not_hide_an_inner_worktree",
    ),
    (
        "disposable: a folder outside the worktree is accepted",
        TIDY,
        ' or ".." in folder.parts',
        "",
        "Clean.test_a_wrong_disposable_folder_is_refused_by_its_key",
    ),
    (
        "a branch that moved during the tidying is deleted",
        TIDY,
        'f"--force-with-lease={ref}:{commit}", "origin", f":{ref}")',
        '"origin", f":{ref}")',
        "Probes.test_a_branch_that_moves_while_it_is_tidied_up_is_not_deleted",
    ),
    (
        "gh takes the repository of the working folder",
        MERGE,
        'output("gh", *args, "-R", REPO)',
        'output("gh", *args)',
        "Projects.test_each_call_names_its_project_wherever_the_program_starts",
    ),
    (
        "gh and t3 run in the working folder",
        MERGE,
        "timeout=90, cwd=CHECKOUT",
        "timeout=90",
        "Projects.test_each_call_names_its_project_wherever_the_program_starts",
    ),
    (
        "git runs in the working folder",
        MERGE,
        "cwd=where or CHECKOUT",
        "cwd=where",
        "Projects.test_each_call_names_its_project_wherever_the_program_starts",
    ),
    (
        "one call of git has no folder",
        MERGE,
        ("tip, commit],\n        check=False,\n        cwd=CHECKOUT,"),
        ("tip, commit],\n        check=False,"),
        "Projects.test_no_process_starts_without_a_folder",
    ),
    (
        "git follows GIT_DIR into another repository",
        MERGE,
        "    os.environ.pop(name, None)",
        "    pass",
        "Projects.test_each_call_names_its_project_wherever_the_program_starts",
    ),
    (
        "the origin of the checkout is not looked at",
        MERGE,
        ("    judge_checkout()\n    if"),
        "    if",
        "Projects.test_a_checkout_of_another_repository_is_refused",
    ),
    (
        "the address for a push is not looked at",
        "own_repository.py",
        'for words in ((), ("--push",)):',
        "for words in ((),):",
        "Projects.test_a_checkout_of_another_repository_is_refused",
    ),
    (
        "the end of an address is enough",
        "own_repository.py",
        "found = ADDRESS.fullmatch(address)",
        "found = ADDRESS.search(address)",
        "Projects.test_the_forms_of_an_origin",
    ),
    (
        "an empty repository is taken",
        MERGE,
        'if not re.fullmatch(r"[\\w.-]+/[\\w.-]+", REPO):',
        "if False:",
        "Projects.test_settings_that_leave_the_project_open_are_refused",
    ),
    (
        "a relative path is taken",
        # The merge program and tidy both validate paths.folder at import.
        "../factory_settings.py",
        'elif form == PLACE and not value.startswith("/"):',
        'elif form == PLACE and name != "paths.folder" and not value.startswith("/"):',
        "Projects.test_settings_that_leave_the_project_open_are_refused",
    ),
    (
        "work and release may be one branch",
        MERGE,
        'RELEASE in ("", WORK)',
        'RELEASE == ""',
        "Projects.test_settings_that_leave_the_project_open_are_refused",
    ),
    (
        "nothing need test a merge",
        MERGE,
        "if not ALWAYS and not CHECK:",
        "if False:",
        "Projects.test_settings_that_leave_the_project_open_are_refused",
    ),
    (
        "a base may be left out of the needs",
        MERGE,
        "if len(rows) != len(BASES) or by_base.keys() != set(BASES):",
        "if False:",
        "Projects.test_settings_that_leave_the_project_open_are_refused",
    ),
    (
        "a pull request that goes elsewhere by now is merged",
        MERGE,
        '    if (into := view["baseRefName"]) != base:',
        '    if (into := view["baseRefName"]) is None:',
        "Member.test_a_member_with_another_base_stops_the_landing",
    ),
    (
        "the default branch is deleted",
        TIDY,
        " or branch == default_branch(git)",
        "",
        "Clean.test_the_default_branch_is_never_deleted_though_no_setting_names_it",
    ),
    (
        "the lock belongs to the folder of the code",
        MERGE,
        'LOCK = FOLDER / "merge.lock"',
        'LOCK = HERE / "merge.lock"',
        "Projects.test_two_projects_run_side_by_side_and_stop_on_their_own",
    ),
    (
        "the mark of a round belongs to the folder of the code",
        MERGE,
        'ROUND = FOLDER / "merge-round"',
        'ROUND = HERE / "merge-round"',
        "Projects.test_two_projects_run_side_by_side_and_stop_on_their_own",
    ),
    (
        "the approvals belong to the folder of the code",
        MERGE,
        'APPROVED = FOLDER / "approved.json"',
        'APPROVED = HERE / "approved.json"',
        "Projects.test_two_projects_run_side_by_side_and_stop_on_their_own",
    ),
    (
        "a project without required checks here is stopped",
        MERGE,
        "if not CHECK or key",
        "if key",
        "Projects.test_the_smallest_settings_merge_what_was_approved_and_nothing_else",
    ),
    (
        "a join runs in a worktree of another project",
        MERGE,
        "    if not is_own(CHECKOUT, folder):",
        "    if False:",
        "Projects.test_a_worktree_of_another_project_is_never_joined_or_pushed",
    ),
    (
        "the tidying does not ask whose worktree a folder is",
        TIDY,
        "    if not is_own(checkout, folder):",
        "    if False:",
        "Projects.test_a_worktree_of_another_project_is_never_removed",
    ),
    (
        "every folder belongs to the project",
        "own_repository.py",
        "own == common(folder)",
        "common(folder) is not None",
        "Projects.test_a_worktree_of_another_project_is_never_joined_or_pushed",
    ),
    (
        "an inner worktree of another project is removed",
        TIDY,
        "        if not is_helper(checkout, place):",
        "        if False:",
        "Clean.test_an_inner_worktree_of_a_repository_outside_the_checkout_stays",
    ),
    (
        "an inner worktree of a repository in build/ stays",
        TIDY,
        "    return is_own(checkout, place) or bool(",
        "    return is_own(checkout, place) and bool(",
        "Clean.test_everything_goes",
    ),
    (
        "an answer about another number or repository counts",
        MERGE,
        'if made(place, row.get("url", "")) != str(number):',
        "if False:",
        "Repositories.test_an_answer_about_something_else_is_no_approval_and_no_merge",
    ),
    (
        "a new pull request is noted though its branch is another",
        MERGE,
        '["headRefName"]) != branch:',
        '["headRefName"]) == "":',
        "Pulls.test_success_without_the_number_of_the_new_one_is_an_error",
    ),
    (
        "the number of a new one may come from another repository",
        RUNNERS,
        "{re.escape(repository)}/actions",
        ".*/actions",
        "Pulls.test_a_run_of_another_repository_is_never_noted_as_started",
    ),
    (
        "a state file is written in place",
        MERGE,
        "    safe_write.replace(path, json.dumps(table, indent=1))",
        "    path.write_text(json.dumps(table, indent=1))",
        "Repositories.test_a_write_that_breaks_off_leaves_the_old_state",
    ),
    (
        "the join does not name the settings",
        MERGE,
        '"--settings", str(FILE), ',
        "",
        "Joins.test_a_clean_join_moves_the_approval_and_is_merged",
    ),
    (
        "base: another base does not end an approval",
        MERGE,
        'if view["baseRefName"] != base or base not in BASES:',
        'if view["baseRefName"] not in BASES:',
        "Judge.test_base",
    ),
    (
        "base: an approval of another repository counts",
        MERGE,
        'if row["repository"] != REPO:',
        "if False:",
        "Base.test_an_approval_of_another_repository_ends",
    ),
    (
        "base: an approval without its base is read",
        MERGE,
        'if not isinstance(row, dict) or row.keys() - {"reviewer"} != grant("", "").keys():',
        "if False:",
        "Base.test_an_approval_without_its_base_is_an_error",
    ),
    (
        "base: a merge into another base is not noticed",
        MERGE,
        '    if view["state"] != "MERGED" and not train.get("landed"):',
        "    if True:",
        "Base.test_a_new_base_at_the_merge_call_of_a_single_one_stops_everything",
    ),
    (
        "base: a merge elsewhere does not stop the others",
        MERGE,
        "    halt(\n        f\"#{train['pull']} at",
        "    str(\n        f\"#{train['pull']} at",
        "Base.test_a_new_base_at_the_merge_call_of_a_train_stops_everything",
    ),
    (
        "base: a restart forgets a merge that was asked for",
        MERGE,
        "        keep(base, landing=time.time())\n        try:",
        "        try:",
        "Base.test_a_program_that_ends_at_a_merge_into_another_base_stops_when_it_is_back",
    ),
    (
        "base: a merge that never shows is awaited for ever",
        MERGE,
        "\n    if into == base and waiting:",
        "\n    if into == base:",
        "Base.test_a_merge_that_never_shows_in_the_base_stops_everything",
    ),
    (
        "head: the merge does not name the commit",
        MERGE,
        '"--merge", "--match-head-commit", train["commit"])',
        '"--merge")',
        "Projects.test_a_head_that_moves_at_the_merge_call_is_not_merged",
    ),
    (
        "head: a base that changed at the merge call is no news",
        MERGE,
        '    halt(\n        f"#{train[',
        '    str(\n        f"#{train[',
        "Projects.test_a_base_that_changes_at_the_merge_call_stops_every_merge",
    ),
    (
        "member: a red check does not stop the landing",
        MERGE,
        '    if red:\n        return f"#{number} is red',
        '    if False:\n        return f"#{number} is red',
        "Member.test_a_member_with_a_red_check_stops_the_landing",
    ),
    (
        "member: a required check that is not green is no matter",
        MERGE,
        '    return "" if covered(checks) else CHECKS_OF + number',
        '    return ""',
        "Member.test_a_member_whose_required_check_runs_again_waits",
    ),
    (
        "member: it is told as merged though it is open",
        MERGE,
        '        elif view["state"] == "MERGED":\n',
        "        elif True:\n",
        "Member.test_one_that_leaves_at_the_merge_call_is_not_told_as_merged",
    ),
    (
        "zero tests: a head on top of its base needs none",
        MERGE,
        'or ALWAYS and not train["ref"]',
        'or not train["ref"]',
        "NoRemoteCheck.test_a_single_one_on_top_of_its_base_is_tested_here",
    ),
    (
        "zero tests: settings without any check are taken",
        MERGE,
        "    if not ALWAYS and not CHECK:",
        "    if False:",
        "Projects.test_settings_that_leave_the_project_open_are_refused",
    ),
    (
        "place: git acts wherever origin leads",
        MERGE,
        '    if "origin" in args and (others',
        "    if False and (others",
        "Address.test_a_train_is_not_pushed_to_another_address",
    ),
    (
        "place: a push does not ask for the address",
        MERGE,
        '    if "origin" in args and (others',
        '    if "origin" in args and "push" not in args and (others',
        "Address.test_an_address_that_changes_directly_before_a_push_gets_nothing",
    ),
    (
        "place: a join does not ask the folder for its address",
        MERGE,
        "    if others := strangers(folder, REPO):\n        end(",
        "    if others := []:\n        end(",
        "Address.test_a_worktree_with_another_address_is_never_joined",
    ),
    (
        "place: the hand-over does not ask again before the push",
        "handover.py",
        '    own_folder(folder)\n    said("push"',
        '    said("push"',
        "TwoProjects.test_an_origin_that_changes_during_the_checks_is_not_pushed",
    ),
    (
        "place: the hand-over does not ask for the address",
        "handover.py",
        "    if others := strangers(folder, REPO):",
        "    if others := []:",
        "TwoProjects.test_a_folder_whose_origin_leads_elsewhere_is_never_fetched_or_pushed",
    ),
    (
        "fork: it is approved",
        MERGE,
        '    if view["isCrossRepository"]:\n        raise SystemExit(',
        "    if False:\n        raise SystemExit(",
        "Fork.test_a_pull_request_from_a_fork_is_not_approved",
    ),
    (
        "fork: it is joined",
        MERGE,
        '            if view["isCrossRepository"]:\n                end(',
        "            if False:\n                end(",
        "Fork.test_a_pull_request_from_a_fork_is_never_joined",
    ),
    (
        "fork: the branch with its name is tidied away",
        MERGE,
        '    if view["isCrossRepository"]:\n        return f"NOT',
        '    if False:\n        return f"NOT',
        "Fork.test_a_pull_request_from_a_fork_is_never_tidied_away",
    ),
    (
        "inside: only the first folders are looked at",
        TIDY,
        "        folders[:] = [] if bare else [",
        (
            "        folders[:] = [] if bare or len(Path(place).parts) > "
            "len(Path(folder).parts) + 1 else ["
        ),
        "Inside.test_a_worktree_of_another_project_stays_at_every_depth",
    ),
    (
        "inside: a bare repository is not seen",
        TIDY,
        '        bare = "HEAD" in files and {"objects", "refs"} <= set(folders)',
        "        bare = False",
        "Inside.test_a_repository_stays_at_every_depth",
    ),
    (
        "inside: a commit that is nowhere else is lost",
        TIDY,
        "        if not kept(place, git):",
        "        if False:",
        "Inside.test_a_helper_with_a_commit_that_is_nowhere_else_stays",
    ),
    (
        "inside: a folder that cannot be read is empty",
        TIDY,
        ", onerror=unreadable",
        "",
        "Inside.test_a_folder_that_cannot_be_read_keeps_everything",
    ),
    (
        "crash: a pushed join is not looked for",
        MERGE,
        'if state()["joining"].get(number) == commit:',
        "if False:",
        "Restart.test_a_join_that_was_pushed_is_found_again",
    ),
    (
        "crash: a pushed join is not judged",
        MERGE,
        "    if reason := beyond(commit, new):",
        "    if reason := None:",
        "Restart.test_a_pushed_head_that_is_no_plain_join_still_ends_the_approval",
    ),
    (
        "crash: going alone is noted after the end of the train",
        MERGE,
        '    scrap(base, "a check of it was red", alone=[*state()["alone"], *alone])',
        '    scrap(base, "a check of it was red")\n    note(alone=[*state()["alone"], *alone])',
        "Restart.test_a_red_train_without_a_culprit_is_never_made_again",
    ),
    (
        "crash: a train is gone before its line",
        MERGE,
        '    if train["ref"]:\n        report(f"train {names(train)} ends',
        (
            "    scrap(base, why)\n"
            '    note(trains=state()["trains"] | {base: train})\n'
            '    if train["ref"]:\n'
            '        report(f"train {names(train)} ends'
        ),
        "Restart.test_the_end_of_a_train_is_always_told",
    ),
    (
        "crash: a red check is noted before its line",
        MERGE,
        '        lines, keys = reds(pull, pull["headRefOid"], optional=True)\n',
        '        lines, keys = reds(pull, pull["headRefOid"], optional=True)\n        heard(keys or [])\n',
        "Restart.test_a_red_check_is_told_after_a_restart",
    ),
    (
        "crash: a red approved one is noted before its line",
        MERGE,
        '        lines, keys = reds(asked("pr", number, FIELDS), commit, repeat=repeat)\n',
        (
            '        lines, keys = reds(asked("pr", number, FIELDS), commit, repeat=repeat)\n'
            "        heard(keys or [])\n"
        ),
        "Restart.test_a_red_approved_one_is_told_with_its_reason_after_a_restart",
    ),
    (
        "crash: a repeat is asked for at every look",
        MERGE,
        "    if key not in asked_for:",
        "    if True:",
        "Restart.test_a_repeat_is_asked_for_once_for_each_run_and_attempt",
    ),
    (
        "crash: a repeat that never comes is awaited for ever",
        MERGE,
        '    return time.time() - state()["repeated"][key] < 60 * FIND_MINUTES',
        "    return True",
        "Restart.test_a_repeat_is_asked_for_once_for_each_run_and_attempt",
    ),
    (
        "crash: the halt is written in place",
        MERGE,
        '    safe_write.replace(HALT, text + "\\n")',
        '    HALT.write_text(text + "\\n")',
        "Restart.test_a_halt_is_written_as_a_whole",
    ),
    (
        "crash: a start does not tell of the halt",
        MERGE,
        '        tell_halt("STILL STOPPED")\n',
        "        pass\n",
        "Restart.test_a_program_that_starts_tells_of_a_halt",
    ),
    (
        "crash: a halt does not stop the joins",
        MERGE,
        "    if not HALT.exists():\n        joins()",
        "    if True:\n        joins()",
        "Restart.test_nothing_is_joined_during_a_halt",
    ),
    (
        "a train starts without room",
        MERGE,
        "        keep(base, waits=since)\n    return why",
        '        keep(base, waits=since)\n    return ""',
        "Room.test_it_waits_for_its_room_and_starts_then",
    ),
    (
        "a train does not count the other projects",
        MERGE,
        "runners.joined(others.load, load)",
        "load",
        "Room.test_it_waits_for_its_room_and_starts_then",
    ),
    (
        "a train that waits is young again at each look",
        MERGE,
        'train.get("waits") or runners.now()',
        "runners.now()",
        "Room.test_it_waits_for_its_room_and_starts_then",
    ),
    (
        "a missing long-files run is green",
        MERGE,
        '    still = [old for old, row in known.items() if old == commit or not row["ended"]]\n',
        '    return ""\n    still = [old for old, row in known.items() if old == commit or not row["ended"]]\n',
        "Lean.test_a_missing_run_is_started_once_and_awaited",
    ),
    (
        "long-files is started at every look",
        MERGE,
        "    if any(same_lean(old, commit) for old in still):\n",
        "    if False:\n",
        "Room.test_a_new_train_of_a_commit_with_a_request_starts_nothing_although_there_is_room",
    ),
    (
        "a request that ended red is awaited forever",
        MERGE,
        ' if old == commit or not row["ended"]]',
        "]",
        "Lean.test_the_same_lean_files_run_again_after_a_red_run",
    ),
    (
        "2: the start is noted after it",
        RUNNERS,
        "    note(request)\n    words = [",
        "    words = [",
        "Restart.test_a_start_that_nobody_can_tell_from_a_lost_one_is_not_made_again",
    ),
    (
        "a request belongs to the train and not to the commit",
        MERGE,
        "any(same_lean(old, commit) for old in still)",
        'state()["trains"][base]["run"]',
        "Room.test_a_new_train_of_a_commit_with_a_request_starts_nothing_although_there_is_room",
    ),
    (
        "a start whose number never came is made again",
        MERGE,
        '        if row["missed"] + 1 == runners.TOLD_AFTER:\n',
        ('        if row["missed"] + 1 == runners.TOLD_AFTER:\n            note(requests={})\n'),
        "Lean.test_a_run_that_never_appears_is_told_once_and_awaited",
    ),
    (
        "nobody hears of a start without an answer",
        MERGE,
        '        if row["missed"] + 1 == runners.TOLD_AFTER:\n',
        "        if False:\n",
        "Lean.test_a_run_that_never_appears_is_told_once_and_awaited",
    ),
    (
        "only the newest runs are searched for a request",
        MERGE,
        "    for look_at in (newest_runs, every_run):\n        try:",
        "    for look_at in (newest_runs,):\n        try:",
        "Restart.test_a_run_that_was_never_seen_is_found_on_a_later_page",
    ),
    (
        "a run is taken for its commit and not its request",
        MERGE,
        'if runners.has(run["displayTitle"], row["request"]):',
        'if commit in run["displayTitle"]:',
        "Restart.test_a_run_whose_number_is_lost_is_found_by_its_request",
    ),
    (
        "a refused start stays open",
        MERGE,
        (
            '        note(requests={key: row for key, row in state()["requests"].items() '
            "if key != commit})\n"
            "        raise\n"
        ),
        "        raise\n",
        "Lean.test_a_refused_start_ends_the_approval",
    ),
    (
        "a run repeats in a private repository",
        MERGE,
        "runners.is_private(REPO)",
        "False",
        "Lean.test_a_private_repository_repeats_nothing",
    ),
    (
        "without a list a private repository starts",
        RUNNERS,
        "    if is_private(repository):\n        raise Refused(PRIVATE)\n",
        "",
        "Lean.test_a_private_repository_starts_nothing",
    ),
    (
        "a train of a private repository starts",
        RUNNERS,
        "    if is_private(repository):\n        raise Refused(PRIVATE)\n",
        "",
        "Room.test_a_private_repository_is_told",
    ),
    (
        "a train that started still waits",
        MERGE,
        '        keep(base, waits="")\n\n    try:',
        "\n    try:",
        "Room.test_it_waits_for_its_room_and_starts_then",
    ),
    (
        "a train without a list of projects waits forever",
        MERGE,
        "    if listed:\n        others",
        "    if True:\n        others",
        "Room.test_without_a_list_it_starts",
    ),
    (
        "a train counts without the lock",
        MERGE,
        "with runners.lock() if listed else contextlib.nullcontext():",
        "with contextlib.nullcontext():",
        "Room.test_a_train_that_counted_starts_before_another_project_counts",
    ),
    (
        "a train starts beside too many runs of its project",
        MERGE,
        "    if len(load.long) >= own.runs_at_once:",
        "    if False:",
        "Room.test_the_project_has_only_so_many_runs",
    ),
    (
        "a train waits for a silent project and nobody hears of it",
        MERGE,
        "runners.look_around(own, report)",
        "runners.look_around(own, print)",
        "Room.test_a_project_that_cannot_be_asked_counts",
    ),
    (
        "a train starts although an answer is missing",
        RUNNERS,
        "    if not others.complete:",
        "    if False:",
        "Room.test_a_project_that_cannot_be_asked_counts",
    ),
    (
        "grant: only the base and the commit are compared",
        MERGE,
        "    return wanted.items() <= row.items()",
        '    wanted.pop("repository")\n    return wanted.items() <= row.items()',
        "Base.test_nothing_is_joined_for_another_approval",
    ),
    (
        "grant: only the repository and the commit are compared",
        MERGE,
        "    return wanted.items() <= row.items()",
        '    wanted.pop("base")\n    return wanted.items() <= row.items()',
        "Base.test_nothing_is_joined_for_another_approval",
    ),
    (
        "grant: a pushed join is taken over for another approval",
        MERGE,
        "    if not approved(number, WORK, commit):\n        return\n    if reason",
        "    if reason",
        "Base.test_an_approval_that_changes_during_a_join_is_not_moved",
    ),
    (
        "grant: a merge is noted for another approval",
        MERGE,
        "            if not approved(number, base, commit, over=True):",
        "            if False:",
        "Base.test_nothing_is_tidied_up_for_another_approval",
    ),
    (
        "grant: what is merged is tidied up for another approval",
        MERGE,
        "        ours = approved(number, base, commit, over=True)",
        "        ours = True",
        "Base.test_nothing_is_tidied_up_for_another_approval",
    ),
    (
        "grant: a merge looks at the commit of another approval",
        MERGE,
        "        and approved(other, WORK, commit)\n",
        "",
        "Base.test_another_approval_does_not_stop_a_merge",
    ),
    (
        "branch: the local one is deleted",
        TIDY,
        "    local = local_tip(branch, git)\n    if local and not",
        (
            "    local = local_tip(branch, git)\n"
            "    if local:\n"
            '        git("update-ref", "-d", f"refs/heads/{branch}", local)\n'
            "    if local and not"
        ),
        "LocalBranch.test_a_worktree_that_is_added_at_the_last_moment_keeps_its_commit",
    ),
    (
        "branch: the one that is kept is not named",
        TIDY,
        (
            '    return f"{CLEAN}. Kept here: the branch {branch}" if local_tip(branch, '
            "git) else CLEAN"
        ),
        "    return CLEAN",
        "LocalBranch.test_the_local_branch_is_kept_and_named",
    ),
    (
        "branch: one that is not here is named",
        TIDY,
        " if local_tip(branch, git) else CLEAN",
        "",
        "LocalBranch.test_a_branch_that_was_never_here_is_not_named",
    ),
    (
        "run: a list that is not complete ends the round",
        MERGE,
        "        except runners.Lost:\n            runs = []\n",
        "        except ZeroDivisionError:\n            runs = []\n",
        "Restart.test_nothing_is_started_again_while_github_does_not_show_every_run",
    ),
    (
        "run: a list that is not complete is a proof",
        MERGE,
        (
            '        return f"nobody knows whether {SUITE} ran on {commit}, GitHub does '
            'not list every run"\n'
        ),
        "        own = []\n",
        "Restart.test_nothing_is_started_while_an_older_run_may_be_hidden",
    ),
    (
        "run: one that was seen is looked for on the first page only",
        MERGE,
        "    for look_at in (newest_runs, every_run):\n        runs = look_at()",
        "    for look_at in (newest_runs,):\n        runs = look_at()",
        "Lean.test_a_green_run_of_an_ancestor_counts_behind_a_red_one",
    ),
    (
        "run: a new train of the same commit does not know the start",
        MERGE,
        '    still = [old for old, row in known.items() if old == commit or not row["ended"]]\n',
        '    still = [old for old, row in known.items() if row["run"]]\n',
        "Restart.test_a_new_train_of_the_same_commit_knows_the_start_and_the_runs",
    ),
    (
        "run: one that GitHub does not know stops the program",
        MERGE,
        '        if "HTTP 404" in str(error):',
        "        if False:",
        "Restart.test_an_ended_train_whose_run_github_does_not_know_is_cleared",
    ),
    (
        "run: a red ancestor ends the search for a green one",
        MERGE,
        "        runs = look_at()\n        if exact :=",
        "        runs = look_at()\n        if runs_for(commit, runs): break\n        if exact :=",
        "Lean.test_a_green_run_of_an_ancestor_counts_behind_a_red_one",
    ),
    (
        "run: its own one is looked for in the lists only",
        MERGE,
        '    if row and row["run"] and (run := hosted(row["run"])):',
        "    if False:",
        "Lean.test_its_own_green_run_counts_although_github_does_not_list_every_run",
    ),
    (
        "run: an ended one that is not shown any more is started again",
        MERGE,
        '        mark(commit, ended=False)\n    still = [old for old, row in known.items() if old == commit or not row["ended"]]\n',
        '        pass\n    still = [old for old, row in known.items() if not row["ended"]]\n',
        "Lean.test_an_ended_run_that_github_does_not_show_any_more_is_not_replaced",
    ),
    (
        "run: nobody hears of an ended one that is not shown any more",
        MERGE,
        "        mark(commit, ended=False)\n",
        "        pass\n",
        "Lean.test_an_ended_run_that_github_does_not_show_any_more_is_not_replaced",
    ),
    (
        "title: one that does not accept a request is taken",
        MERGE,
        "if MACHINES:\n    judge_title()",
        "if False:\n    judge_title()",
        "Projects.test_settings_that_leave_the_project_open_are_refused",
    ),
    (
        "room: failed jobs run again beside too many runs",
        MERGE,
        "            if why:\n                return True\n",
        "",
        "Room.test_failed_jobs_run_again_only_within_the_number_of_the_project",
    ),
    (
        "room: without a list a train starts beside too many runs",
        MERGE,
        "            yield room(base, train, listed)",
        '            yield room(base, train, listed) if listed else ""',
        "Room.test_without_a_list_the_project_has_only_so_many_runs",
    ),
    (
        "draft: its conflict counts",
        MERGE,
        '    if view["isDraft"]:\n        return DRAFT\n',
        "",
        "Drafts.test_a_draft_in_conflict_with_the_release_keeps_its_approval",
    ),
    (
        "draft: it is joined after a merge",
        MERGE,
        ' and not view["isDraft"]:',
        ":",
        "Drafts.test_a_draft_in_conflict_is_joined_only_when_it_is_ready",
    ),
    (
        "draft: it is told in each round",
        MERGE,
        "draft != (number in known)",
        "draft",
        "Drafts.test_a_draft_in_conflict_is_joined_only_when_it_is_ready",
    ),
    (
        "draft: its approval ends",
        MERGE,
        'verdict not in ("wait", DRAFT)',
        'verdict != "wait"',
        "Drafts.test_a_draft_starts_no_hosted_run_and_holds_nobody",
    ),
    (
        "draft: a waiting train starts its run",
        MERGE,
        "return draft_in(train) or begin(base, train)",
        "return begin(base, train)",
        "Drafts.test_a_waiting_train_starts_no_run_for_a_new_draft",
    ),
    (
        "draft: the members of a train are read too late",
        MERGE,
        "    seen = {number: heed(number, asked(",
        "    seen = {number: (lambda _, view: view)(number, asked(",
        "Drafts.test_a_waiting_train_starts_no_run_for_a_new_draft",
    ),
    (
        "draft: no answer about it counts as no",
        MERGE,
        'not isinstance(row.get("isDraft"), bool)',
        "False",
        "Drafts.test_no_answer_about_the_draft_is_an_error_before_any_act",
    ),
    (
        "draft: a blocked train waits with it",
        MERGE,
        "lines or draft or checks or",
        "lines or checks or draft or",
        "Drafts.test_a_blocked_train_with_a_draft_lets_the_others_go_on",
    ),
    (
        "draft: a check of it runs again",
        MERGE,
        'draft = number in state()["drafts"] or any(',
        "draft = any(",
        "Drafts.test_a_check_at_its_limit_runs_again_only_when_the_draft_is_ready",
    ),
    (
        "draft: a check of its train runs again",
        MERGE,
        " or any(map(draft_in, trains))",
        "",
        "Drafts.test_a_check_of_a_train_at_its_limit_does_not_run_again_for_a_draft",
    ),
    (
        "draft: failed jobs run again",
        MERGE,
        "    if draft_in(train):\n        return True\n",
        "",
        "Drafts.test_failed_jobs_do_not_run_again_for_a_draft",
    ),
    (
        "draft: the required checks begin",
        MERGE,
        " and not draft and (red :=",
        " and (red :=",
        "Drafts.test_the_run_of_a_train_ends_but_no_check_and_no_merge_follows",
    ),
    (
        "draft: the last look overlooks it",
        MERGE,
        '    if view["isDraft"]:\n        return f"#{number} is a draft"\n',
        "",
        "Drafts.test_a_draft_at_the_last_look_is_not_merged",
    ),
    (
        "draft: approve does not name it",
        MERGE,
        '    if view["isDraft"]:\n        print(',
        "    if False:\n        print(",
        "Drafts.test_a_draft_can_be_approved_and_is_named",
    ),
    (
        "stop: a new join begins",
        MERGE,
        "    rounds.between()\n    note(joining",
        "    note(joining",
        "Stop.test_no_new_join_begins_after_a_stop",
    ),
    (
        "stop: a new join of a group begins",
        MERGE,
        "        rounds.between()\n        generate(",
        "        generate(",
        "Stop.test_no_new_join_of_a_group_begins_after_a_stop",
    ),
]


def test_of(part):
    """Return a test with its module, as unittest names it."""
    group = part.split(".")[0]
    return f"{next(file for file, groups in FILES.items() if group in groups)}.{part}"


def plant(fault):
    """Run the test of a fault on a copy that has it. Return its name and what the test said."""
    name, file, good, bad, part = fault
    with tempfile.TemporaryDirectory(prefix="fault-") as folder:
        loop = Path(folder) / "loop"
        shutil.copytree(HERE, loop, ignore=shutil.ignore_patterns("__pycache__"))
        for shared in ("factory_settings.py", "safe_write.py"):
            shutil.copy(HERE.parent / shared, folder)
        text = (loop / file).read_text()
        if text.count(good) != 1:
            return name, f"NOT PLANTED, {text.count(good)} places"
        (loop / file).write_text(text.replace(good, bad))
        run = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", test_of(part)],
            cwd=loop,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
    if run.returncode == 0:
        return name, "NOT CAUGHT"
    said = [
        line for line in run.stderr.splitlines() if re.match(r"\w*(?:Error|Exception|Exit)", line)
    ]
    return name, f"{part}: {(said or run.stderr.splitlines()[-1:])[-1][:100]}"


def main():
    """Plant the faults whose name has the words."""
    chosen = [fault for fault in FAULTS if " ".join(sys.argv[1:]) in fault[0]]
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        results = list(pool.map(plant, chosen))
    for name, result in results:
        print(f"{name} -> {result}")
    sys.exit(not results or any(result.startswith("NOT") for _, result in results))


if __name__ == "__main__":
    main()
