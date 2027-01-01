# Contribute

**Open an [issue](https://github.com/awjreynolds/shoestring/issues) first.** Say what went wrong or what it costs you, and wait for an answer before you write code. A fault that touches security goes into the [private form](SECURITY.md#report-a-fault).

## Prove the change

You need Git and [uv](https://docs.astral.sh/uv/). Commit, then run this in your clone:

```sh
uv run --no-project --python 3.13 python -B door/joined.py HEAD
```

It joins your commit with `main` of your `origin`, in a temporary clone. There it runs every test file, ruff and the [check for private words](door/README.md). In a fork, bring its `main` up to date first. Only a run without a red line counts.

- A repair comes with a test that fails without it.
- Commit with the no-reply address of your GitHub account. The check refuses any other e-mail address, a path of a home folder and the usual forms of a key.
- One subject for each pull request. Say what it does now and what you did not test.

## What happens to a pull request

A pull request from a fork gets no check here by itself: [door.yml](.github/workflows/door.yml) runs on a push to this repository. So paste the last lines of your own run.

The [merge program](loop/README.md#merge-program) and [land.py](door/land.py) refuse a pull request from a fork. The maintainer reads the change in full first. Then it goes onto a branch of this repository, where the checks run.

By sending a change you agree that it stands under the [MIT licence](LICENSE).
