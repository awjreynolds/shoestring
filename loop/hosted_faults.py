"""For the tests: plant one fault at a time in a copy of the long checks.

usage: hosted_faults.py [WORDS]
Without WORDS it plants all of them, some side by side. It ends with 1 when one is not caught.
"""

import concurrent.futures
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOSTED, RUNNERS, ROUNDS = "hosted.py", "runners.py", "rounds.py"
SIDE_BY_SIDE = 6
OLD = ("Flow", "Judging", "Dot", "Trouble", "Owner")
# What is wrong, the program, its text, the text of the fault, and the test that catches it.
FAULTS = [
    (
        "the example of a workflow runs in a private repository",
        "long-checks.yml",
        "    if: github.event.repository.private == false\n",
        "",
        "Workflow.test_the_example_does_what_the_program_needs",
    ),
    (
        "the example of a workflow does not show the request",
        "long-checks.yml",
        "${{ inputs.commit }} ${{ inputs.request }}",
        "${{ inputs.commit }}",
        "Workflow.test_the_example_does_what_the_program_needs",
    ),
    (
        "a run of another commit passes",
        HOSTED,
        '"displayTitle": ME.title(entry),',
        '"event": "workflow_dispatch",',
        "Judging.test_run_of_another_commit",
    ),
    (
        "a result of another commit passes",
        HOSTED,
        (
            '        "commit": entry["commit"],\n'
            '        "suite": entry["suite"],\n'
            '        "part": part,'
        ),
        '        "suite": entry["suite"],\n        "part": part,',
        "Judging.test_run_of_another_commit",
    ),
    (
        "a missing part passes",
        HOSTED,
        "        if name not in found\n    ]",
        "        if False\n    ]",
        "Judging.test_each_missing_part",
    ),
    (
        "a skipped part in a green run passes",
        HOSTED,
        '!= ["completed", "success"]:',
        'not in (["completed", "success"], ["completed", "skipped"]):',
        "Judging.test_part_skipped_while_the_run_is_green",
    ),
    (
        "a part with two results passes",
        HOSTED,
        "if len(found) != len(set(found)):",
        "if False:",
        "Judging.test_part_twice_or_foreign",
    ),
    (
        "an exit code false counts as 0",
        HOSTED,
        'type(row["exitCode"]) is not int or row["exitCode"] != 0',
        'row["exitCode"] != 0',
        "Judging.test_every_field_of_a_result",
    ),
    (
        "a repeated run passes",
        HOSTED,
        '        "attempt": 1,\n',
        "",
        "Judging.test_every_field_of_a_run",
    ),
    (
        "the text of a result is repeated",
        HOSTED,
        'command {index} failed")',
        "command {index} failed: {row['command']}\")",
        "Judging.test_text_of_a_result_is_not_repeated",
    ),
    (
        "the same request runs twice",
        HOSTED,
        "if old is None:",
        "if True:",
        "Flow.test_same_request_twice",
    ),
    (
        "a commit on no branch starts",
        HOSTED,
        'if not names:\n        raise Refused("the commit is on no branch of our repository")',
        "if not names:\n        return",
        "Flow.test_commit_not_on_a_branch",
    ),
    (
        "an unread patch of Dot starts",
        HOSTED,
        "    if patch is None:\n",
        "    if patch is None:\n        return\n    if patch is None:\n",
        "Dot.test_dot_branch_needs_the_exact_patch",
    ),
    (
        "the patch need not be in the inbox of Dot",
        HOSTED,
        "if patch not in kept:",
        "if False:",
        "Dot.test_dot_branch_needs_the_exact_patch",
    ),
    (
        "the patch of another branch is enough",
        HOSTED,
        'if not any(re.fullmatch(rf"dot',
        'if False and not any(re.fullmatch(rf"dot',
        "Dot.test_dot_branch_needs_the_exact_patch",
    ),
    (
        "a request of Dot is told each round",
        HOSTED,
        '            table["requests"][path.name] = digest\n',
        "",
        "Dot.test_unread_request_never_starts",
    ),
    (
        "a run that never ends is awaited forever",
        HOSTED,
        "> LONGEST for job",
        "> 10**9 for job",
        "Trouble.test_run_that_never_ends",
    ),
    (
        "a broken run stops the others",
        HOSTED,
        (
            "            except (Lost, KeyError, TypeError, ValueError) as error:\n"
            "                failed = error\n"
            "    post()"
        ),
        "            except Lost as error:\n                failed = error\n    post()",
        "Trouble.test_one_broken_run_does_not_stop_the_others",
    ),
    (
        "the program runs twice",
        ROUNDS,
        "fcntl.LOCK_EX | fcntl.LOCK_NB",
        "fcntl.LOCK_SH | fcntl.LOCK_NB",
        "Trouble.test_only_one_program_and_ask_beside_it",
    ),
    (
        "a line is glued to the last one",
        "../safe_write.py",
        "broken = size and os.pread(",
        "broken = False and os.pread(",
        "Trouble.test_line_after_a_file_without_a_last_newline",
    ),
    (
        "each project counts alone",
        RUNNERS,
        "        total = joined(total, load)\n",
        "",
        "Sharing.test_the_limit_holds_for_all_projects_together",
    ),
    (
        "there is no lock from the count to the start",
        RUNNERS,
        "        fcntl.flock(file, fcntl.LOCK_EX)\n",
        "",
        "Sharing.test_two_that_ask_at_the_same_moment",
    ),
    (
        "each project has its own lock",
        RUNNERS,
        'return place().with_name("github.lock")',
        "return Path(f\"{os.environ['FACTORY_SETTINGS']}.lock\")",
        "Sharing.test_two_that_ask_at_the_same_moment",
    ),
    (
        "a run of unknown size counts as one machine",
        RUNNERS,
        "return max(busy, suite_size(one, title) or limit)",
        "return max(busy, suite_size(one, title) or 1)",
        "Sharing.test_a_run_of_unknown_size_counts_as_all",
    ),
    (
        "another owner counts too",
        RUNNERS,
        "        if owner(one.repository) == owner(own.repository):",
        "        if True:",
        "Sharing.test_another_owner_has_other_machines",
    ),
    (
        "the case of the owner makes a difference",
        RUNNERS,
        '.partition("/")[0].lower()',
        '.partition("/")[0]',
        "Sharing.test_another_owner_has_other_machines",
    ),
    (
        "the number of the list is not read",
        RUNNERS,
        'settings.get("github", {}).get("machines", MACHINES)',
        "MACHINES",
        "Limit.test_the_number_of_the_list",
    ),
    (
        "without a number there are 21 machines",
        RUNNERS,
        "MACHINES = 20",
        "MACHINES = 21",
        "Everything.test_nineteen_of_twenty_without_the_table",
    ),
    (
        "true is a number of machines",
        RUNNERS,
        "if type(limit) is not int or limit <= SPARE:",
        "if limit <= SPARE:",
        "Limit.test_a_wrong_number_is_refused",
    ),
    (
        "what can never start waits forever",
        HOSTED,
        "            if size > others.limit:\n",
        "            if False:\n",
        "Limit.test_a_lower_limit_ends_what_can_never_start",
    ),
    (
        "a broken list ends the program",
        HOSTED,
        "            failed = Lost(str(error))\n",
        "            raise\n",
        "Limit.test_a_broken_list_stops_the_starts_and_not_the_program",
    ),
    (
        "a project that the others cannot see runs",
        HOSTED,
        "    if os.path.realpath(FILE) not in files:",
        "    if False:",
        "Limit.test_only_a_listed_project_runs",
    ),
    (
        "the last known runs are forgotten",
        RUNNERS,
        '"runs": live, "still": kept,',
        '"runs": {}, "still": {},',
        "Silent.test_the_last_known_runs_count",
    ),
    (
        "the lead hears each round of a start without an answer",
        HOSTED,
        '["missed"] == TOLD_AFTER',
        '["missed"] >= TOLD_AFTER',
        "Trouble.test_a_start_without_an_answer_is_never_made_again",
    ),
    (
        "the lead hears each round of a silent project",
        RUNNERS,
        '["missed"] == TOLD_AFTER',
        '["missed"] >= TOLD_AFTER',
        "Silent.test_the_lead_is_told_once_after_ten_times",
    ),
    (
        "a project without a file of settings is left out",
        RUNNERS,
        "            if known in (None, owner(own.repository)):",
        "            if False:",
        "Silent.test_broken_settings_and_an_entry_without_settings",
    ),
    (
        "a repository that is gone has no runs",
        RUNNERS,
        '        gh("api", f"repos/{one.repository}", "--jq", ".full_name")\n',
        "",
        "Silent.test_a_workflow_that_is_not_there_yet_has_no_runs",
    ),
    (
        "no room is kept for the one before",
        HOSTED,
        "if (turn, asked) < here",
        "if False",
        "Fair.test_a_large_run_gets_its_room_although_small_ones_keep_coming",
    ),
    (
        "the small one always goes first",
        HOSTED,
        "if (turn, asked) < here",
        "if (turn, asked) > here",
        "Fair.test_nobody_is_overtaken_forever",
    ),
    (
        "a run in the line blocks all machines",
        RUNNERS,
        'line.append((place, entry["asked"], need))',
        'line.append((place, entry["asked"], limit))',
        "Fair.test_two_small_runs_go_side_by_side",
    ),
    (
        "only the time of the request counts",
        RUNNERS,
        '    return max(map(moment, [*starts, *ends])).isoformat() if starts or ends else ""',
        '    return ""',
        "Fair.test_many_old_requests_do_not_stop_a_new_one_of_another_project",
    ),
    (
        "a run of the merge program is no turn",
        RUNNERS,
        '    starts += [row["createdAt"] for row in runs.values()]\n',
        "",
        "Fair.test_a_run_of_the_merge_program_is_a_turn",
    ),
    (
        "critical does not go first",
        RUNNERS,
        '            not e["critical"],\n',
        "",
        "Fair.test_critical_goes_first_within_its_project_only",
    ),
    (
        "a suite can wait forever",
        RUNNERS,
        '            minutes_since(e["asked"]) <= WAIT_MINUTES,\n',
        "",
        "Fair.test_a_suite_that_waited_too_long_goes_before_the_others",
    ),
    (
        "a private repository starts",
        HOSTED,
        "    if runners.is_private(REPO):\n",
        "    if False:\n",
        "Private.test_it_is_refused",
    ),
    (
        "an unclear answer counts as public",
        RUNNERS,
        '    if said not in ("true", "false"):\n',
        "    if False:\n",
        "Private.test_an_unclear_answer_starts_nothing",
    ),
    (
        "other jobs are not counted",
        RUNNERS,
        "        return busy\n",
        "        return 0\n",
        "Everything.test_other_jobs_count",
    ),
    (
        "a job that waits for a person counts",
        RUNNERS,
        'not in ("completed", "waiting") for',
        'not in ("completed",) for',
        "Everything.test_other_jobs_count",
    ),
    (
        "a run without jobs is not counted",
        RUNNERS,
        "max(1, sum(",
        "max(0, sum(",
        "Everything.test_other_jobs_count",
    ),
    (
        "other jobs of the project itself are free",
        HOSTED,
        "runners.joined(others.load, own), runners.turn",
        "others.load, runners.turn",
        "Everything.test_other_jobs_of_the_project_itself_count",
    ),
    (
        "a run that moves on is not seen",
        RUNNERS,
        '("requested", "pending", "queued", "in_progress")',
        '("in_progress", "queued", "pending", "requested")',
        "Everything.test_a_run_that_moves_on_while_it_is_asked_for",
    ),
    (
        "a long check counts only with the jobs that are there",
        RUNNERS,
        "or shows_all_parts(jobs)",
        "or jobs",
        "Everything.test_a_run_whose_later_jobs_are_not_listed_keeps_its_size",
    ),
    (
        "a long check never counts with its jobs",
        RUNNERS,
        "or shows_all_parts(jobs)",
        "or False",
        "Everything.test_a_run_that_shows_all_its_parts_counts_with_its_jobs",
    ),
    (
        "parts of two names count as one matrix",
        RUNNERS,
        'r"(.*) ([0-9]+) of ([0-9]+)"',
        'r"(.{0}).* ([0-9]+) of ([0-9]+)"',
        "Everything.test_parts_of_two_names_are_not_one_complete_matrix",
    ),
    (
        "a part that is not listed is not missed",
        RUNNERS,
        "set(parts) == wanted and",
        "",
        "Everything.test_a_run_whose_later_jobs_are_not_listed_keeps_its_size",
    ),
    (
        "a run between two jobs holds one machine",
        RUNNERS,
        ' and any(state != "completed" for state, _ in jobs)',
        "",
        "Everything.test_a_run_whose_later_jobs_are_not_listed_keeps_its_size",
    ),
    (
        "more jobs than in the settings are not counted",
        RUNNERS,
        "return max(busy, suite_size(one, title) or limit)",
        "return suite_size(one, title) or limit",
        "Everything.test_a_run_whose_later_jobs_are_not_listed_keeps_its_size",
    ),
    (
        "an error keeps the old number of jobs",
        RUNNERS,
        '[(state, "") for state, _ in jobs]',
        "jobs",
        "Everything.test_a_run_keeps_its_size_while_github_gives_no_usable_answer",
    ),
    (
        "a project with its runs still asks the others",
        HOSTED,
        " or len(runners.load_of(ME, runs, {}, 1).long) >= RUNS_AT_ONCE",
        "",
        "Everything.test_a_project_with_its_runs_does_not_ask_the_others",
    ),
    (
        "the number of runs at once is not read",
        RUNNERS,
        'hosted.get("runs_at_once", 1)',
        "1",
        "Several.test_all_that_fits_starts_in_one_round",
    ),
    (
        "a critical run is passed",
        HOSTED,
        '                if entry["critical"]:\n',
        "                if False:\n",
        "Several.test_nothing_passes_a_critical_run",
    ),
    (
        "a small run takes the last place",
        HOSTED,
        " + len(kept) >= RUNS_AT_ONCE",
        " >= RUNS_AT_ONCE",
        "Several.test_nothing_takes_the_last_place_from_a_run_that_waits",
    ),
    (
        "a skipped job counts as one that waited",
        RUNNERS,
        'if state == "waiting" or ended in ("skipped", "cancelled"):',
        "if False:",
        "Status.test_how_long_ordinary_checks_waited_today",
    ),
    (
        "a job without a machine did not wait",
        RUNNERS,
        'state in ("in_progress", "completed") else now()',
        'state in ("in_progress", "completed") else moment(made)',
        "Status.test_a_job_that_still_waits_counts_until_now",
    ),
    (
        "an unfinished run is asked once",
        RUNNERS,
        ' if other[number] == "completed"',
        "",
        "Status.test_a_run_that_ended_is_asked_once",
    ),
    (
        "a long check takes the last machine",
        RUNNERS,
        "    return limit - SPARE, [",
        "    return limit, [",
        "Everything.test_nineteen_of_twenty_without_the_table",
    ),
    (
        "no project goes first",
        RUNNERS,
        'return "" if goes_first(one) else f"after',
        'return f"after',
        "First.test_it_goes_first_although_it_just_had_its_turn",
    ),
    (
        "every project goes first",
        RUNNERS,
        ' for row in read_list()[1] if row["first"]]',
        " for row in read_list()[1]]",
        "First.test_its_line_goes_before_one_that_never_ran",
    ),
    (
        "room is kept only for one run of the first project",
        RUNNERS,
        'line[: left if place == "" else 1]',
        "line[:1]",
        "First.test_all_that_it_could_start_now_goes_first",
    ),
    (
        "the first project keeps room for more than it may start",
        RUNNERS,
        'line[: left if place == "" else 1]',
        "line",
        "First.test_all_that_it_could_start_now_goes_first",
    ),
    (
        "a request to stop is not read",
        HOSTED,
        "        rounds.rest(60)\n",
        "        __import__('time').sleep(60)\n",
        "Stop.test_it_ends_on_request_and_finds_its_runs_again",
    ),
    (
        "rounds.py does not know the program",
        ROUNDS,
        '"hosted.py", ',
        "",
        "Stop.test_it_ends_on_request_and_finds_its_runs_again",
    ),
    (
        "the look of another project ends a start",
        ROUNDS,
        "    for _ in range(20):\n",
        "    for _ in range(1):\n",
        "Stop.test_a_look_at_the_lock_does_not_end_a_start",
    ),
    (
        "without [hosted] the program goes on",
        HOSTED,
        "    if not ME:\n        sys.exit(",
        "    if False:\n        sys.exit(",
        "Less.test_no_long_checks",
    ),
    (
        "without Dot a branch dot/ is special",
        HOSTED,
        "return DRIVE is not None and branch",
        "return branch",
        "Less.test_no_dot_and_no_release",
    ),
    (
        "the word of the threads is fixed",
        HOSTED,
        'WORD = SETTINGS["threads"]["word"].lower()',
        'WORD = "job"',
        "Less.test_the_word_of_the_threads",
    ),
    (
        "the word can be that of the tickets",
        HOSTED,
        '(WORD in ("lead", "ticket"),',
        "(False,",
        "Less.test_settings_that_do_not_fit_together",
    ),
    (
        "--paths does not name the lock",
        HOSTED,
        "runners.lock_file(),",
        "",
        "Less.test_the_paths_and_nothing_else",
    ),
    (
        "a failed run counts as done",
        HOSTED,
        "            if known == [commit, suite, True] and",
        "            if known[:2] == [commit, suite] and",
        "Flow.test_a_failed_run_may_run_again",
    ),
    (
        "a pass counts under another definition",
        HOSTED,
        "            if known == [commit, suite, True] and not stale(record):",
        "            if known == [commit, suite, True]:",
        "Judging.test_an_old_pass_counts_only_for_the_same_suite",
    ),
    (
        "the number of parts is not in the definition",
        HOSTED,
        "ME.ref, SUITES.get(suite, 0)]",
        "ME.ref]",
        "Judging.test_an_old_pass_counts_only_for_the_same_suite",
    ),
    (
        "the jobs of the parts are not compared",
        HOSTED,
        '    wrong += judge_plan([str(job.get("name")) for job in jobs], entry)\n',
        "",
        "Judging.test_each_part_needs_its_job",
    ),
    (
        "a job of a foreign part passes",
        HOSTED,
        "    if set(ran) - set(wanted):",
        "    if False:",
        "Judging.test_each_part_needs_its_job",
    ),
    (
        "only the first page of result files is read",
        HOSTED,
        'artifacts?per_page=100",\n        "--paginate",\n',
        'artifacts?per_page=100",\n',
        "Judging.test_result_files_on_a_second_page",
    ),
    (
        "only the first page of branches is read",
        HOSTED,
        'branches?per_page=100",\n        "--paginate",\n',
        'branches?per_page=100",\n',
        "Flow.test_a_branch_on_a_second_page",
    ),
    (
        "a run of the same commit is taken for the new one",
        RUNNERS,
        "request in title.split()",
        "True",
        "Trouble.test_only_the_request_names_the_run",
    ),
    (
        "the request is not in the name that passes",
        RUNNERS,
        'entry["commit"], entry.get("request")]',
        'entry["commit"]]',
        "Trouble.test_answer_of_the_start_lost",
    ),
    (
        "the request is not sent",
        RUNNERS,
        '            *(*words, "-f", f"request={request}"),\n',
        "            *words,\n",
        "Trouble.test_answer_of_the_start_lost",
    ),
    (
        "a start without an answer is made again",
        HOSTED,
        '    if entry["missed"] == TOLD_AFTER:\n',
        '    if entry["missed"] == TOLD_AFTER:\n        change(entry, state="waiting")\n',
        "Trouble.test_a_start_without_an_answer_is_never_made_again",
    ),
    (
        "nobody hears of a start without an answer",
        HOSTED,
        '    if entry["missed"] == TOLD_AFTER:\n',
        "    if False:\n",
        "Trouble.test_a_start_without_an_answer_is_never_made_again",
    ),
    (
        "a run is searched only on the first page",
        RUNNERS,
        'gh("api", path, "--paginate", "--jq", query)',
        'gh("api", path, "--jq", query)',
        "Trouble.test_its_run_is_found_on_a_later_page",
    ),
    (
        "a run that GitHub does not find is given up",
        HOSTED,
        '    except Absent:\n        miss(entry)\n        return\n    if entry["missed"]',
        (
            "    except Absent:\n"
            '        change(entry, state="waiting", run=None)\n'
            "        return\n"
            '    if entry["missed"]'
        ),
        "Trouble.test_a_run_that_github_does_not_find_stays",
    ),
    (
        "a refused start stays open",
        RUNNERS,
        '            raise Refused(f"GitHub refused it: {error}") from error\n',
        "            pass\n",
        "Trouble.test_a_refused_start_ends_the_request",
    ),
    (
        "a timeout of GitHub is a refusal",
        RUNNERS,
        "HTTP 4(?!08)[0-9]{2}",
        "HTTP [45][0-9]{2}",
        "Trouble.test_an_unclear_refusal_leaves_the_request_open",
    ),
    (
        "somebody deletes the lock",
        RUNNERS,
        "        fcntl.flock(file, fcntl.LOCK_EX)\n        yield\n",
        "        fcntl.flock(file, fcntl.LOCK_EX)\n        yield\n        lock_file().unlink()\n",
        "Sharing.test_nobody_deletes_the_lock",
    ),
    (
        "the second start of a round uses the old count",
        HOSTED,
        (
            "            start(entry)\n"
            "        except Refused as error:\n"
            '            finish(entry, [f"not started: {error}"])\n'
            "            continue\n"
            "        return True\n"
        ),
        (
            "            start(entry)\n"
            '            everything.held[entry["suite"]] = size\n'
            "        except Refused as error:\n"
            '            finish(entry, [f"not started: {error}"])\n'
            "            continue\n"
        ),
        "Sharing.test_jobs_that_come_between_two_starts_count",
    ),
    (
        "a start that GitHub does not show is forgotten",
        RUNNERS,
        "    held |= missing\n",
        "",
        "Sharing.test_a_run_that_github_does_not_show_yet",
    ),
    (
        "a start is recorded after it",
        RUNNERS,
        "    note(request)\n    words = [",
        "    words = [",
        "Sharing.test_a_crash_between_the_record_and_the_start",
    ),
    (
        "a run counts twice before its number is known",
        RUNNERS,
        " and not any(has(title, request) for title in titles)",
        "",
        "Sharing.test_a_start_without_an_answer_counts_until_it_is_found_and_once",
    ),
    (
        "a run of the merge program is not seen at once",
        RUNNERS,
        '.get("requests", {}).values()\n        if not row["ended"]',
        '.get("requests", {}).values()\n        if False',
        "Sharing.test_runs_of_the_merge_program_count_before_github_shows_them",
    ),
    (
        "a run of the merge program that ended still counts",
        RUNNERS,
        '        if not row["ended"]\n',
        "",
        "Sharing.test_runs_of_the_merge_program_count_before_github_shows_them",
    ),
    (
        "a project that cannot be asked counts as zero",
        RUNNERS,
        "return Load({name: limit}, set())",
        "return Load({}, set())",
        "Silent.test_unknown_counts_as_all",
    ),
    (
        "nobody says that a project cannot be asked",
        RUNNERS,
        "        print(trouble, flush=True)\n",
        "",
        "Silent.test_broken_settings_and_an_entry_without_settings",
    ),
    (
        "a start does not wait for a missing answer",
        RUNNERS,
        "    if not others.complete:",
        "    if False:",
        "Silent.test_nothing_starts_while_an_answer_is_missing",
    ),
    (
        "fewer rows than GitHub names are enough",
        RUNNERS,
        "if wanted is None or len(found) < min(wanted, most or wanted):",
        "if wanted is None:",
        "Silent.test_nothing_starts_while_an_answer_is_missing",
    ),
    (
        "only the first page of jobs counts",
        RUNNERS,
        'gh("api", path, "--paginate", "--jq", query)',
        'gh("api", path, "--jq", query)',
        "Everything.test_jobs_on_a_second_page_count",
    ),
    (
        "a program that ended keeps its room",
        RUNNERS,
        "    if not lives(one):\n        return []\n",
        "",
        "Fair.test_a_program_that_does_not_live_keeps_no_room",
    ),
    (
        "a project with its one run keeps room",
        RUNNERS,
        "    if left < 1:\n        return []\n",
        "",
        "Fair.test_a_project_with_its_one_run_keeps_no_room",
    ),
    (
        "what a run held is kept after its end",
        RUNNERS,
        'alive = {number for number, row in runs.items() if row["status"] != "completed"}',
        "alive = set(runs)",
        "Fair.test_an_ended_run_takes_nothing_from_the_others",
    ),
    (
        "the visibility is not asked before the start",
        RUNNERS,
        "    if is_private(repository):\n        raise Refused(PRIVATE)\n",
        "",
        "Private.test_it_becomes_private_while_the_branches_are_asked",
    ),
    (
        "small runs pass a large one forever",
        HOSTED,
        "                kept.append(size)\n",
        "",
        "Several.test_nothing_passes_a_large_run_that_has_no_room",
    ),
    (
        "what waits before a run keeps no room in its own project",
        HOSTED,
        "size, kept + ahead)",
        "size, ahead)",
        "Several.test_nothing_passes_a_large_run_that_has_no_room",
    ),
    (
        "a second start keeps the first turn",
        RUNNERS,
        '    starts = [entry["since"] for entry in one.asked() if entry["since"]]\n    starts += ',
        "    starts = ",
        "Several.test_two_projects_take_turns",
    ),
    (
        "the waits of long checks count",
        RUNNERS,
        "if workflow != one.workflow\n    }",
        "\n    }",
        "Status.test_how_long_ordinary_checks_waited_today",
    ),
    (
        "a request goes into the state of another project",
        HOSTED,
        "    rounds.own_state()\n",
        "",
        "Owner.test_the_state_of_another_project_is_neither_read_nor_written",
    ),
    (
        "a pass that waits is handed out for another suite",
        HOSTED,
        '        if stale(record := letter["record"]):',
        '        if stale(record := letter["record"]) and False:',
        "Judging.test_a_letter_with_a_pass_of_another_suite_is_not_handed_out",
    ),
    (
        "an old pass that names no suite is handed out",
        HOSTED,
        'record.get("defined") != defined(record["suite"])',
        'record.get("defined", defined(record["suite"])) != defined(record["suite"])',
        "Judging.test_a_letter_with_a_pass_of_another_suite_is_not_handed_out",
    ),
    (
        "the branch of the workflow in the settings is not used",
        RUNNERS,
        'hosted.get("ref") or ',
        "",
        "Flow.test_the_settings_may_name_the_branch_of_the_workflow",
    ),
]


def test_of(part):
    """Return a test with its module, as unittest names it."""
    module = "test_hosted" if part.split(".")[0] in OLD else "test_runners"
    return f"{module}.{part}"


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
    ends = r"[\w.]*(?:Error|Lost|Refused|Exit|Expired)|FAILED"
    said = [line for line in run.stderr.splitlines() if re.match(ends, line)]
    return name, f"{part}: {(said[:-1] or said or ['no words'])[-1][:100]}"


def main():
    """Plant the faults whose name has the words."""
    chosen = [fault for fault in FAULTS if " ".join(sys.argv[1:]) in fault[0]]
    with concurrent.futures.ThreadPoolExecutor(SIDE_BY_SIDE) as pool:
        results = list(pool.map(plant, chosen))
    for name, result in results:
        print(f"{name} -> {result}")
    sys.exit(not results or any(result.startswith("NOT") for _, result in results))


if __name__ == "__main__":
    main()
