import os
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy import pool
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import DeclarativeBase
import uuid
from dotenv import load_dotenv


load_dotenv()
DATABASE_URL = os.getenv("DATABASE_URL")
Base: DeclarativeBase = declarative_base()


engine = create_async_engine(
    DATABASE_URL,
    poolclass=pool.NullPool,
    future=True,
    connect_args={
        "prepared_statement_name_func": lambda:  f"__asyncpg_{uuid.uuid4()}__",
        "statement_cache_size": 0,
        "prepared_statement_cache_size": 0,
    },
)
async_session_maker =  async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False
)


async def create_db_and_tables():
    """Create the database tables based on the metadata.
    
    Returns:
        None: This function does not return anything.
        
    """
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_async_session():
    """Dependency for getting an asynchronous database session.
    
    Returns:
        AsyncIterator[AsyncSession]: An asynchronous iterator yielding database sessions.
        
    """
    async with async_session_maker() as session:
        yield session
