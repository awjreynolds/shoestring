# Contribute

1. Open an [issue](https://github.com/awjreynolds/shoestring/issues). Describe the problem and its effect.
2. Wait for an answer before you write code.

If the problem is a vulnerability, do not open an issue. Use the [private form](SECURITY.md#report-a-vulnerability).

## Do a check of the change

1. Install Git and [uv](https://docs.astral.sh/uv/).
2. If you use a fork, update its `main` branch.
3. If you correct a fault, add a test that fails without the correction.
4. Set your Git e-mail address to the no-reply address of your GitHub account.
5. Commit the change.
6. Run this command in your clone:

```sh
uv run --no-project --python 3.13 python -B door/joined.py HEAD
```

The command joins your commit with the `main` branch of `origin` in a temporary clone. Then it runs all test files, ruff and the [check for private words](door/README.md).

The check looks for e-mail addresses, paths of home folders and common types of keys. It permits no-reply addresses. The change is ready only if the last line starts with `GREEN`.

## Open a pull request

1. Put only one subject in each pull request.
2. Describe the new behavior.
3. Write which tests you did not do.
4. Copy the last line of the check into the description.

The [GitHub workflow](.github/workflows/door.yml) starts when a person or a program pushes to this repository. A pull request from a fork does not start it.

The [merge program](loop/README.md#merge-program) and [land.py](door/land.py) refuse a pull request from a fork. The maintainer reads the full change first. Then the maintainer puts the change on a branch of this repository, and the workflow starts.

When you send a change, you agree to the [MIT licence](LICENSE) for that change.
