"""Fakes of the API's seams (``create_app``'s ``sandbox_control`` and ``publisher``), and a
probe of the broker's real management API (``whoami_status``), for the integration and
API-layer tests. Moved out of ``api_support``, the in-process client that phase 4 of
docs/architecture/test-architecture.md deleted."""
