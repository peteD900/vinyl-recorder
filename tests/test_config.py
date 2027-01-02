"""Tests for Config environment switching and validation."""

import pytest
from vinyl_recorder.config import Config


class TestConfigEnvSwitching:
    def test_db_path_prod(self):
        original = Config.APP_ENV
        try:
            Config.APP_ENV = "prod"
            assert str(Config.db_path()).endswith("vinyl_collection.db")
        finally:
            Config.APP_ENV = original

    def test_db_path_test(self):
        original = Config.APP_ENV
        try:
            Config.APP_ENV = "test"
            assert str(Config.db_path()).endswith("vinyl_collection_test.db")
        finally:
            Config.APP_ENV = original

    def test_db_path_invalid_env(self):
        original = Config.APP_ENV
        try:
            Config.APP_ENV = "invalid"
            with pytest.raises(ValueError, match="APP_ENV must be"):
                Config.db_path()
        finally:
            Config.APP_ENV = original


class TestConfigValidation:
    def test_validate_passes_with_required_vars(self):
        original = Config.APP_ENV
        try:
            Config.APP_ENV = "test"
            Config.validate()  # Should not raise
        finally:
            Config.APP_ENV = original

    def test_validate_fails_missing_app_env(self):
        original = Config.APP_ENV
        try:
            Config.APP_ENV = None
            with pytest.raises(EnvironmentError, match="APP_ENV"):
                Config.validate()
        finally:
            Config.APP_ENV = original
