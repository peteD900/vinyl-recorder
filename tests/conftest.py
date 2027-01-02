"""Shared fixtures for vinyl_recorder tests."""

import os

# Set test environment before any vinyl_recorder imports
os.environ.setdefault("APP_ENV", "test")
