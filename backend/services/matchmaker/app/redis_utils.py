import redis.asyncio as redis
from dotenv import load_dotenv
import os


load_dotenv()
REDIS_URL = os.environ.get("REDIS_URL")


async def init_redis(app):
    """Initializes the Redis connection and stores it in the app state.

    Args:
        app (FastAPI): The FastAPI application instance.

    Returns:
        None: No return value.

    """
    app.state.redis = redis.from_url(REDIS_URL, decode_responses=True)


async def close_redis(app):
    """Closes the Redis connection.

    Args:
        app (FastAPI): The FastAPI application instance.

    Returns:
        None: No return value.

    """
    await app.state.redis.close()
