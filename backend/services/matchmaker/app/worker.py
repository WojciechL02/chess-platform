import asyncio
import json
from datetime import datetime, UTC
from uuid import uuid4
import random
from sqlalchemy.ext.asyncio import AsyncSession
from .db import async_session_maker

import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parents[3]))
from common.models.game import Game, GameFormat, GAME_FORMATS


async def matchmaking_worker(app):
    """Background worker that continuously checks for potential matches in different game formats.

    Args:
        app (FastAPI): The FastAPI application instance.

    Returns:
        None: No return value.

    """
    while True:
        for format_name in GAME_FORMATS.keys():
            queue_name = f"mm_{format_name}_queue"
            players = await app.state.redis.zrange(queue_name, 0, -1, withscores=True)
            match = await find_match(app, players)
            if match:
                white_id, black_id = match
                game_id = str(uuid4())
                await app.state.redis.zrem(queue_name, white_id, black_id)

                async with async_session_maker() as session:
                    await create_game_in_database(game_id, format_name, white_id, black_id, session)

                white_data = await app.state.redis.hgetall(f"user:{white_id}")
                black_data = await app.state.redis.hgetall(f"user:{black_id}")

                event = {
                    "event": "match_found",
                    "game_id": game_id,
                    "players": {
                        "white": white_id,
                        "black": black_id,
                        "white_nickname": white_data.get("nickname", "Unknown"),
                        "black_nickname": black_data.get("nickname", "Unknown"),
                    }
                }
                await app.state.redis.publish("matches", json.dumps(event))
        await asyncio.sleep(1)


async def find_match(app, players):
    """Finds a suitable match between players in the queue based on ELO and waiting time.

    Args:
        app (FastAPI): The FastAPI application instance.
        players (list): A list of players and their ELO ratings.

    Returns:
        Optional[tuple[str, str]]: A tuple containing the white and black player IDs if a match is found, None otherwise.

    """
    for i, (player_id, player_elo) in enumerate(players):
        player_data = await app.state.redis.hgetall(f"user:{player_id}")
        joined_at = float(player_data.get("joined_at", 0))

        for j, (opponent_id, opponent_elo) in enumerate(players[i + 1:], start=i + 1):
            if opponent_id == player_id:
                continue

            # Rule 1: elo within +-100
            # Rule 2: waiting time > 180s
            elo_diff = abs(float(opponent_elo) - float(player_elo))
            wait_time = datetime.now(UTC).timestamp() - joined_at
            if elo_diff <= 100 or wait_time > 180:
                if random.choice([True, False]):
                    white_id, black_id = player_id, opponent_id
                else:
                    white_id, black_id = opponent_id, player_id
                return white_id, black_id
    return None


async def create_game_in_database(game_id: str, format_name: str, white_id: str, black_id: str, session: AsyncSession):
    """Creates a new game record in the database.

    Args:
        game_id (str): The unique ID of the game.
        format_name (str): The game format (e.g., "blitz").
        white_id (str): The ID of the player playing white.
        black_id (str): The ID of the player playing black.
        session (AsyncSession): The database session.

    Returns:
        None: No return value.

    """
    new_game = Game(
        id=game_id,
        format=GameFormat(format_name),
        white_id=white_id,
        black_id=black_id,
        created_at=datetime.now(UTC),
    )
    session.add(new_game)
    await session.commit()
