import os
from dotenv import load_dotenv
from pyprojroot import here
import logging

# Load environment variables
load_dotenv()

# For relative paths
LOCAL_WD = here()


class Config:
    # ENV
    APP_ENV = os.getenv("APP_ENV")

    # SQLITE DB FILES
    DB_PATH_PROD = LOCAL_WD / "data/vinyl_collection.db"
    DB_PATH_TEST = LOCAL_WD / "data/vinyl_collection_test.db"

    # AUTH
    ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "vinyl2026")
    SECRET_KEY = os.getenv("SECRET_KEY", "vinyl-secret-salt-key-2026")

    @classmethod
    def validate(cls):
        """Check that required environment variables are set."""
        required = {
            "APP_ENV": cls.APP_ENV,
        }
        missing = [name for name, value in required.items() if not value]
        if missing:
            raise EnvironmentError(
                f"Missing required environment variables: {', '.join(missing)}"
            )

    @classmethod
    def db_path(cls):
        if cls.APP_ENV == "prod":
            return cls.DB_PATH_PROD
        if cls.APP_ENV == "test":
            return cls.DB_PATH_TEST
        raise ValueError(f"APP_ENV must be 'prod' or 'test', got: {cls.APP_ENV!r}")


def get_logger(name: str = __name__) -> logging.Logger:
    """
    Configures and returns a logger with a consistent format.

    Args:
        name (str): The logger name (typically __name__)

    Returns:
        logging.Logger: Configured logger instance
    """
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    return logging.getLogger(name)


if __name__ == "__main__":
    print(Config.APP_ENV)
