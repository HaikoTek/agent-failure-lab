# Security Policy

## Status

This project is early and has not had a release yet. There is no supported version. Once we publish a release, this section will list which versions get security fixes.

## Reporting a vulnerability

Please do not open a public issue for a security problem.

Use GitHub's private reporting instead: open the **Security** tab of this repository and choose **Report a vulnerability**. If that is not available, email **[SECURITY CONTACT EMAIL TO BE ADDED]**.

Please include:

- what you found and where
- steps to reproduce it
- the impact, as you see it
- the version or commit

We will aim to reply within a week. We will keep you updated, fix the problem, and credit you if you want that. We do not run a bug bounty.

## What counts

Examples that matter for this project:

- A way to get past a budget or loop limit (for example, a race that lets spend go over the limit)
- A way to write a claim into memory without passing validation
- A way to change or delete the append-only log
- A kill switch that does not stop a task
- Anything that leaks data from the SQLite or Redis state

## What does not count

- Failures that we already list under "Known limits" in the docs. These are known, and we want ideas for them in a normal issue.
- Problems in the scripted demo code that cannot affect real use.

## A note on use

The guards in this project reduce risk. They are not a security boundary on their own. Do not rely on them as your only protection against prompt injection, data leaks, or fraud.
