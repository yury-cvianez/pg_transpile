"""Errors safe to present to the operator."""


class MigrationError(Exception):
    """A configuration or database setup error that stops the current run."""
