"""The flaky-test agent (docs/architecture/m6-flaky-agent.md).

So far, what it stands on and what a person can use by hand: the test container
(``sandbox.py``), the runs that reproduce a failure and prove a fix (``runs.py``), and the
guard that reads a diff (``guard.py``). No model yet.
"""
