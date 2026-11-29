"""HTTP clients for the fleet API test suite.

Use the anonymous client fixture for public endpoints and the role fixtures for
authenticated scenarios. Add new endpoints to the matching domain class. Domain
methods return the original response so tests can assert status, headers and body.
"""
