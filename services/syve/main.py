import os
import time
import psutil
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from core.agents import router as agent_router
from core.memory import memory

app = FastAPI(title="T-Rex Claw OS", version="1.0.0")
START_TIME = time.time()

app.mount("/public", StaticFiles(directory="public"), name="public")

@app.get("/")
async def root():
    return FileResponse("public/index.html")

@app.get("/api/v1/health")
async def health():
    return {"status": "healthy", "version": "1.0.0", "uptime": int(time.time() - START_TIME)}

@app.get("/api/v1/system/stats")
async def system_stats():
    uptime = int(time.time() - START_TIME)
    return {
        "cpu_percent": psutil.cpu_percent(interval=0.1),
        "cpu_count": psutil.cpu_count(),
        "memory": dict(psutil.virtual_memory()._asdict()),
        "disk": dict(psutil.disk_usage("/")._asdict()),
        "uptime_seconds": uptime,
        "uptime_formatted": f"{uptime // 86400}d {(uptime % 86400) // 3600}h {(uptime % 3600) // 60}m",
    }

@app.get("/api/v1/agents")
async def list_agents():
    return {"agents": agent_router.list_agents()}

@app.get("/api/v1/memory/stats")
async def memory_stats():
    return memory.get_stats()

@app.post("/api/v1/chat")
async def chat(payload: dict):
    prompt = payload.get("prompt", "")
    intent = payload.get("intent", "messaging")
    response = await agent_router.execute(intent, prompt)
    return {"response": response, "agent": intent}
