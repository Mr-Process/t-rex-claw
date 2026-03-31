import os
import httpx

OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")

class MultiAgentRouter:
    """Routes requests to specialized AI agents powered by local Ollama models."""

    AGENTS = {
        "messaging": {"model": "qwen2.5:7b", "description": "Natural language conversations"},
        "code": {"model": "deepseek-coder-v2", "description": "Code generation and analysis"},
        "research": {"model": "llama3:8b", "description": "Research and knowledge tasks"},
        "task": {"model": "mistral-nemo", "description": "Task planning and execution"},
    }

    def route(self, intent: str) -> dict:
        """Select the best agent for a given intent."""
        intent_lower = intent.lower()
        if any(w in intent_lower for w in ["code", "program", "debug", "function"]):
            return self.AGENTS["code"]
        elif any(w in intent_lower for w in ["research", "search", "find", "learn"]):
            return self.AGENTS["research"]
        elif any(w in intent_lower for w in ["plan", "task", "schedule", "organize"]):
            return self.AGENTS["task"]
        return self.AGENTS["messaging"]

    async def execute(self, agent_key: str, prompt: str) -> str:
        """Execute a prompt using the specified agent model."""
        agent = self.AGENTS.get(agent_key, self.AGENTS["messaging"])
        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.post(
                f"{OLLAMA_HOST}/api/generate",
                json={"model": agent["model"], "prompt": prompt, "stream": False},
            )
            return response.json().get("response", "No response")

    def list_agents(self) -> list:
        """Return all available agents."""
        return [
            {"name": k, "model": v["model"], "description": v["description"]}
            for k, v in self.AGENTS.items()
        ]

router = MultiAgentRouter()
