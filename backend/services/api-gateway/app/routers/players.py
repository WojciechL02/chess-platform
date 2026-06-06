from fastapi import APIRouter, HTTPException, Depends, Request, Response
from .proxy import proxy_request
from dotenv import load_dotenv
import os


load_dotenv()
USERS_SERVICE_URL = os.getenv("USERS_SERVICE_URL")

router = APIRouter(prefix="/players", tags=["players"])


@router.get("/leaderboard")
async def register(request: Request):
    """Proxy the leaderboard request to the users service.

    Args:
        request (Request): The incoming HTTP request.

    Returns:
        Response: The response from the users service.

    """
    return await proxy_request(request, USERS_SERVICE_URL, request.url.path)

@router.get("/history")
async def history(request: Request):
    """Proxy the history request to the users service.

    Args:
        request (Request): The incoming HTTP request.

    Returns:
        Response: The response from the users service.

    """
    return await proxy_request(request, USERS_SERVICE_URL, request.url.path)

@router.get("/rating-history")
async def rating_history(request: Request):
    """Proxy the rating history request to the users service.

    Args:
        request (Request): The incoming HTTP request.

    Returns:
        Response: The response from the users service.

    """
    return await proxy_request(request, USERS_SERVICE_URL, request.url.path)

@router.get("/win-ratios")
async def win_ratios(request: Request):
    """Proxy the win ratios request to the users service.

    Args:
        request (Request): The incoming HTTP request.

    Returns:
        Response: The response from the users service.

    """
    return await proxy_request(request, USERS_SERVICE_URL, request.url.path)
