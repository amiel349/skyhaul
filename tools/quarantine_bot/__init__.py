"""The weekly quarantine bot (docs/architecture/m4-e2e.md, "The quarantine bot").

It reads the results of the E2E workflow's runs of main from the last 7 days and proposes
changes to tests/quarantine.yaml in a pull request that a person merges:

- a test that passed only after a rerun in 3 runs of "E2E main" is added as ``flaky``;
- a ``flaky`` entry whose test failed in 3 runs of "E2E flaky" moves to ``skip``, with an
  issue.

It does nothing else: only a person removes or relaxes an entry.

It runs as two jobs. The first (__main__.py) can only read and decides; the second
(propose.py) can write, collects no test and takes the decision as untrusted data.

    github.py     the GitHub REST API: the only module that talks to the network
    evidence.py   which runs are trusted, and their results files, read as untrusted data
    history.py    git: what a person changed in the quarantine file, and when
    rules.py      the decision, with no input or output
    editor.py     writes the decision into the file's text, comments and layout kept
    invariant.py  refuses any other change to the file; shares no code with the two above
    messages.py   the text of the reason, the issue, the commit and the pull request
    delivery.py   everything that is written to GitHub
    decision.py   the decision, and the bounded form that passes between the jobs
    bot.py        the job that decides
    propose.py    the job that writes
"""
