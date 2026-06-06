from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from datetime import datetime, UTC
import json
import chess
from pymongo import AsyncMongoClient
from .db import async_session_maker

import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parents[3]))
from common.models.game import Game, GameStatus, GameFormat, User, RatingHistory


GAME_TIMEOUTS_KEY = "game_timeouts"


async def update_timeout_index(redis: Redis, game_id: str, turn: str, white_time: float, black_time: float, white_id: str, black_id: str):
    """Calculates the absolute timestamp when the current player will time out and updates the Redis Sorted Set.
    
    Args:
        redis (Redis): The Redis client.
        game_id (str): The unique identifier of the game.
        turn (str): The ID of the player whose turn it is.
        white_time (float): Remaining time for the white player.
        black_time (float): Remaining time for the black player.
        white_id (str): ID of the white player.
        black_id (str): ID of the black player.

    Returns:
        None: This function does not return anything.
        
    """
    now = datetime.now(UTC).timestamp()
    remaining_time = white_time if turn == white_id else black_time
    timeout_at = now + remaining_time
    await redis.zadd(GAME_TIMEOUTS_KEY, {game_id: timeout_at})


async def save_to_document_store(mongo: AsyncMongoClient, game_id: str, moves: list, final_fen: str, winner_id: str):
    """Dumps the entire game history to the document store.
    
    Args:
        mongo (AsyncMongoClient): The MongoDB client.
        game_id (str): The unique identifier of the game.
        moves (list): The list of moves made during the game.
        final_fen (str): The final FEN string of the game.
        winner_id (str): The ID of the winner, if any.

    Returns:
        str: The ID of the inserted document.
        
    """
    db = mongo["chess_db"]
    games = db["games"]

    game_doc = {
        "_id": game_id,
        "moves": moves,
        "winner_id": winner_id,
        "fen": final_fen,
    }
    result = await games.insert_one(game_doc)
    return str(result.inserted_id)


async def ensure_game_state_exists(redis: Redis, game_id: str):
    """Ensures that the game state exists in Redis, initializing it if necessary.
    
    Args:
        redis (Redis): The Redis client.
        game_id (str): The unique identifier of the game.

    Returns:
        None: This function does not return anything.
        
    """
    game_key = f"game_state_{game_id}"
    moves_key = f"game_moves_{game_id}"

    exists = await redis.exists(game_key)
    if not exists:
        async with async_session_maker() as session:
            game = await get_game_from_db(game_id, session)
            enum_format = GameFormat(game.format)

            if game.status == GameStatus.finished:
                return

            # Note: If game is in_progress but Redis state was lost,
            # we initialize a new board if it's a new or resumed game.
            await redis.hset(game_key, mapping={
                "format": game.format,
                "fen": chess.Board().fen(),
                "turn": str(game.white_id),
                "white_id": str(game.white_id),
                "black_id": str(game.black_id),
                "white_time": enum_format.total_time,
                "black_time": enum_format.total_time,
                "move_number": 0,
                "last_move_at": str(datetime.now(UTC).timestamp()),
            })
            await update_timeout_index(
                redis, 
                game_id, 
                str(game.white_id), 
                enum_format.total_time, 
                enum_format.total_time, 
                str(game.white_id), 
                str(game.black_id)
            )
            if not await redis.exists(moves_key):
                await redis.delete(moves_key)


async def get_game_from_db(game_id: str, session: AsyncSession):
    """Fetches a game record from the database.
    
    Args:
        game_id (str): The unique identifier of the game.
        session (AsyncSession): The database session.

    Returns:
        Game: The game model instance.
        
    """
    result = await session.execute(select(Game).where(Game.id == game_id))
    game = result.scalar_one_or_none()

    if game is None:
        raise ValueError(f"Game with id {game_id} not found")
    return game


async def update_elo(session: AsyncSession, game: Game, winner_id: str | None):
    """Updates ELO ratings for both players after a game finishes.
    
    Args:
        session (AsyncSession): The database session.
        game (Game): The game model instance.
        winner_id (str | None): The ID of the winner, or None for a draw.

    Returns:
        None: This function does not return anything.
        
    """
    # Fetch current ratings
    white_res = await session.execute(select(User).where(User.id == game.white_id))
    white = white_res.scalar_one()
    black_res = await session.execute(select(User).where(User.id == game.black_id))
    black = black_res.scalar_one()

    # Simple ELO calculation
    K = 32
    expected_white = 1 / (1 + 10 ** ((black.elo_rating - white.elo_rating) / 400))
    expected_black = 1 / (1 + 10 ** ((white.elo_rating - black.elo_rating) / 400))

    if winner_id == str(game.white_id):
        score_white, score_black = 1, 0
    elif winner_id == str(game.black_id):
        score_white, score_black = 0, 1
    else:
        score_white, score_black = 0.5, 0.5

    new_white_elo = round(white.elo_rating + K * (score_white - expected_white))
    new_black_elo = round(black.elo_rating + K * (score_black - expected_black))

    white.elo_rating = new_white_elo
    black.elo_rating = new_black_elo

    session.add(RatingHistory(user_id=white.id, rating=new_white_elo))
    session.add(RatingHistory(user_id=black.id, rating=new_black_elo))


async def finalize_game(redis: Redis, mongo: AsyncMongoClient, game_id: str, status: GameStatus, fen: str, winner_id: str | None = None):
    """Finalizes the game by saving the history to the document store and updating the relational database status.
    
    Args:
        redis (Redis): The Redis client.
        mongo (AsyncMongoClient): The MongoDB client.
        game_id (str): The unique identifier of the game.
        status (GameStatus): The final status of the game.
        fen (str): The final FEN string.
        winner_id (str | None): The ID of the winner, or None for a draw.

    Returns:
        None: This function does not return anything.
        
    """
    moves_key = f"game_moves_{game_id}"
    game_key = f"game_state_{game_id}"

    # 1. Fetch all moves from Redis
    moves_json = await redis.lrange(moves_key, 0, -1)
    moves = [json.loads(m) for m in moves_json]

    # 2. Save dump to Document Store
    await save_to_document_store(mongo, game_id, moves, fen, winner_id)

    # 3. Update SQL Database
    async with async_session_maker() as session:
        game_result = await session.execute(select(Game).where(Game.id == game_id))
        game = game_result.scalar_one()
        
        # Update ELO
        await update_elo(session, game, winner_id)
        
        game.status = status
        game.winner_id = winner_id
        game.ended_at = datetime.now(UTC)
        
        await session.commit()

    # 4. Cleanup Redis
    await redis.delete(game_key, moves_key)
    await redis.zrem(GAME_TIMEOUTS_KEY, game_id)

    # 5. Notify players
    winner_name = None
    if winner_id:
        winner_data = await redis.hgetall(f"user:{winner_id}")
        winner_name = winner_data.get("nickname", "Unknown")

    await redis.publish(f"game:{game_id}", json.dumps({
        "event": "game_over",
        "status": status,
        "winner_id": str(winner_id) if winner_id else None,
        "winner_name": winner_name
    }))


async def process_timeouts(redis: Redis, mongo: AsyncMongoClient):
    """Distributed worker function that finds games that have timed out and finalizes them.
    
    Args:
        redis (Redis): The Redis client.
        mongo (AsyncMongoClient): The MongoDB client.

    Returns:
        None: This function does not return anything.
        
    """
    now = datetime.now(UTC).timestamp()
    expired_games = await redis.zrangebyscore(GAME_TIMEOUTS_KEY, 0, now, start=0, num=50)
    
    for game_id in expired_games:
        if await redis.zrem(GAME_TIMEOUTS_KEY, game_id):
            state = await redis.hgetall(f"game_state_{game_id}")
            if not state:
                continue

            turn = state["turn"]
            white_id = state["white_id"]
            black_id = state["black_id"]
            winner_id = black_id if turn == white_id else white_id
            await finalize_game(redis, mongo, game_id, GameStatus.finished, state["fen"], winner_id)


async def handle_move(redis: Redis, mongo: AsyncMongoClient, game_id: str, user_id: str, data: dict):
    """Handles a player's move request.
    
    Args:
        redis (Redis): The Redis client.
        mongo (AsyncMongoClient): The MongoDB client.
        game_id (str): The unique identifier of the game.
        user_id (str): The ID of the player making the move.
        data (dict): The move data (including UCI).

    Returns:
        dict: A dictionary indicating the status of the move processing.
        
    """
    move_timestamp = datetime.now(UTC).timestamp()
    game_key = f"game_state_{game_id}"
    moves_key = f"game_moves_{game_id}"

    state = await redis.hgetall(game_key)
    if not state:
        return {"status": "error", "message": "Game state not found"}

    turn = state.get("turn")
    next_move_number = int(state.get("move_number")) + 1

    if user_id != turn:
        return {"status": "invalid", "message": "Not your turn"}

    board = chess.Board(state["fen"])
    try:
        move = chess.Move.from_uci(data["uci"])
    except ValueError:
        return {"status": "invalid", "message": "Invalid UCI move format"}

    if move not in board.legal_moves:
        return {"status": "invalid", "message": "Illegal move"}

    elapsed = float(move_timestamp) - float(state["last_move_at"])
    remaining_time = float(state["white_time"]) - elapsed if state["turn"] == state["white_id"] else float(state["black_time"]) - elapsed
    if remaining_time <= 0:
        # game over
        if state["turn"] == state["white_id"]:
            winner_id = state["black_id"]
            await finalize_game(redis, mongo, game_id, GameStatus.finished, board.fen(), winner_id)
        else:
            winner_id = state["white_id"]
            await finalize_game(redis, mongo, game_id, GameStatus.finished, board.fen(), winner_id)
        return {"status": "success"}

    remaining_time += GameFormat(state["format"]).increment
    board.push(move)
    next_turn = state["white_id"] if user_id == state["black_id"] else state["black_id"]

    move_data = {
        "move_number": next_move_number,
        "player_id": user_id,
        "uci": data["uci"],
        "fen": board.fen(),
        "timestamp": datetime.now(UTC).timestamp()
    }
    await redis.rpush(moves_key, json.dumps(move_data))

    current_state = {
        "fen": board.fen(),
        "turn": next_turn,
        "white_time": remaining_time if state["turn"] == state["white_id"] else state["white_time"],
        "black_time": remaining_time if state["turn"] == state["black_id"] else state["black_time"],
        "move_number": next_move_number,
        "last_move_at": str(move_timestamp)
    }
    await redis.hset(game_key, mapping=current_state)

    await update_timeout_index(
        redis, 
        game_id, 
        next_turn, 
        float(current_state["white_time"]), 
        float(current_state["black_time"]),
        state["white_id"],
        state["black_id"]
    )

    # Broadcast move
    await redis.publish(f"game:{game_id}", json.dumps({
        "event": "move",
        "user_id": user_id,
        "uci": data["uci"],
        "fen": board.fen(),
        "turn": next_turn,
        "white_time": current_state["white_time"],
        "black_time": current_state["black_time"],
    }))

    # Check for game over
    if board.is_game_over():
        result = board.result()
        winner_id = None
        if result == "1-0":
            winner_id = state["white_id"]
        elif result == "0-1":
            winner_id = state["black_id"]

        await finalize_game(redis, mongo, game_id, GameStatus.finished, board.fen(), winner_id)

    return {"status": "success"}


async def handle_resign(redis: Redis, mongo: AsyncMongoClient, game_id: str, user_id: str, data: dict):
    """Handles a player's resignation.
    
    Args:
        redis (Redis): The Redis client.
        mongo (AsyncMongoClient): The MongoDB client.
        game_id (str): The unique identifier of the game.
        user_id (str): The ID of the player resigning.
        data (dict): The resignation data.

    Returns:
        dict: A dictionary indicating the status of the resignation processing.
        
    """
    state = await redis.hgetall(f"game_state_{game_id}")
    if not state:
        return {"status": "error", "message": "Game not found"}

    winner_id = state["white_id"] if user_id == state["black_id"] else state["black_id"]
    await finalize_game(redis, mongo, game_id, GameStatus.finished, state["fen"], winner_id)
    return {"status": "success"}


async def handle_draw_offer(redis: Redis, mongo: AsyncMongoClient, game_id: str, user_id: str, data: dict):
    """Handles a draw offer from a player.
    
    Args:
        redis (Redis): The Redis client.
        mongo (AsyncMongoClient): The MongoDB client.
        game_id (str): The unique identifier of the game.
        user_id (str): The ID of the player offering a draw.
        data (dict): The draw offer data.

    Returns:
        dict: A dictionary indicating the status of the draw offer processing.
        
    """
    await redis.publish(f"game:{game_id}", json.dumps({
        "event": "draw_offer",
        "offered_by": user_id
    }))
    return {"status": "success"}


async def handle_draw_accept(redis: Redis, mongo: AsyncMongoClient, game_id: str, user_id: str, data: dict):
    """Handles a draw acceptance from a player.
    
    Args:
        redis (Redis): The Redis client.
        mongo (AsyncMongoClient): The MongoDB client.
        game_id (str): The unique identifier of the game.
        user_id (str): The ID of the player accepting the draw.
        data (dict): The draw acceptance data.

    Returns:
        dict: A dictionary indicating the status of the draw acceptance processing.
        
    """
    game_key = f"game_state_{game_id}"
    state = await redis.hgetall(game_key)
    if not state:
        return {"status": "error", "message": "Game state not found"}

    await finalize_game(redis, mongo, game_id, GameStatus.finished, state["fen"], winner_id=None)
    return {"status": "success"}


async def handle_draw_decline(redis: Redis, mongo: AsyncMongoClient, game_id: str, user_id: str, data: dict):
    """Handles a draw decline from a player.
    
    Args:
        redis (Redis): The Redis client.
        mongo (AsyncMongoClient): The MongoDB client.
        game_id (str): The unique identifier of the game.
        user_id (str): The ID of the player declining the draw.
        data (dict): The draw decline data.

    Returns:
        dict: A dictionary indicating the status of the draw decline processing.
        
    """
    await redis.publish(f"game:{game_id}", json.dumps({
        "event": "draw_declined",
        "declined_by": user_id
    }))
    return {"status": "success"}


EVENT_HANDLERS = {
    "move": handle_move,
    "resign": handle_resign,
    "draw_offer": handle_draw_offer,
    "draw_accept": handle_draw_accept,
    "draw_decline": handle_draw_decline,
}
