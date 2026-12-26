"""Errors that the assistant reads and repeats to the user."""

from __future__ import annotations


class UserError(Exception):
    """The message says what happened and what to do next, for someone who is not technical."""
