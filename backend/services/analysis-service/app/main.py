from contextlib import asynccontextmanager
from datetime import datetime, UTC
from fastapi import FastAPI, HTTPException

from .storage_utils import init_mongo, close_mongo
from .analysis import init_engine, close_engine, analyze_game, summarize


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan context manager for the FastAPI application.
    
    Args:
        app (FastAPI): The FastAPI application instance.

    Returns:
        AsyncIterator: The async iterator for the context manager.
        
    """
    await init_mongo(app)
    await init_engine(app)
    yield
    await close_engine(app)
    await close_mongo(app)


app = FastAPI(title="Analysis Service", lifespan=lifespan)


@app.get("/analysis/{game_id}")
async def get_analysis(game_id: str, force: bool = False):
    """Return cached analysis for a finished game, computing it if absent.
    
    Args:
        game_id (str): The unique identifier of the game.
        force (bool): Whether to force recomputation of analysis. Defaults to False.

    Returns:
        dict: The analyzed game payload.
        
    """
    db = app.state.mongo["chess_db"]
    cache = db["analyses"]
    games = db["games"]

    if not force:
        cached = await cache.find_one({"_id": game_id})
        if cached:
            cached.pop("_id", None)
            return cached

    game_doc = await games.find_one({"_id": game_id})
    if game_doc is None:
        raise HTTPException(status_code=404, detail="Game not found")

    moves = game_doc.get("moves", [])
    if not moves:
        raise HTTPException(status_code=400, detail="Game has no recorded moves")

    analyzed = await analyze_game(app.state.engine, app.state.engine_lock, moves)

    payload = {
        "game_id": game_id,
        "winner_id": game_doc.get("winner_id"),
        "final_fen": game_doc.get("fen"),
        "move_count": len(analyzed),
        "summary": summarize(analyzed),
        "moves": analyzed,
        "analyzed_at": datetime.now(UTC).isoformat(),
    }

    await cache.replace_one({"_id": game_id}, {"_id": game_id, **payload}, upsert=True)
    return payload


@app.get("/health")
async def health():
    """Health check endpoint.
    
    Returns:
        dict: A dictionary indicating the status of the service.
        
    """
    return {"status": "ok"}
