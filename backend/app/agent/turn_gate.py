"""Stop, steer, and the cost cap, checked before each model call and each tool call."""

from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware.types import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.types import Command


class TurnGate(AgentMiddleware):
    """Reads flags the turn runner updates. It does not touch the database itself."""

    def __init__(
        self,
        stopped: Callable[[], bool],
        over_budget: Callable[[], bool],
        steers: Callable[[], list[str]],
    ) -> None:
        super().__init__()
        self._stopped = stopped
        self._over_budget = over_budget
        self._steers = steers

    def _end(self) -> dict[str, object] | None:
        if self._stopped():
            note = "Stopped early."
        elif self._over_budget():
            note = "Stopped early: this turn reached its cost limit."
        else:
            pending = self._steers()
            if not pending:
                return None
            return {"messages": [HumanMessage(content=text) for text in pending]}
        return {"jump_to": "end", "messages": [AIMessage(content=note)]}

    def _skip(self, request: ToolCallRequest) -> ToolMessage | None:
        if self._stopped() or self._over_budget():
            return ToolMessage(
                content="Stopped before this tool ran.",
                tool_call_id=request.tool_call["id"],
                status="error",
            )
        return None

    @hook_config(can_jump_to=["end"])
    def before_model(self, state: object, runtime: object) -> dict[str, object] | None:
        return self._end()

    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state: object, runtime: object) -> dict[str, object] | None:
        return self._end()

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command[Any]],
    ) -> ToolMessage | Command[Any]:
        skipped = self._skip(request)
        return skipped if skipped is not None else handler(request)

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        skipped = self._skip(request)
        return skipped if skipped is not None else await handler(request)
