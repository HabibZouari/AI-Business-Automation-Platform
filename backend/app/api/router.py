from fastapi import APIRouter

from app.api.routes import agents, approvals, auth, integrations, knowledge, runs, users

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(agents.router)
api_router.include_router(runs.router)
api_router.include_router(knowledge.router)
api_router.include_router(approvals.router)
api_router.include_router(integrations.router)
