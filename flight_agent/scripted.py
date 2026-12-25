"""A stand-in for the model that always follows the same steps. It lets us test the system
with hundreds of passengers at once, without paying for or waiting on a real model."""
import json
import uuid

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult


def ask(name: str, **args) -> AIMessage:
    return AIMessage("", tool_calls=[{"name": name, "args": args, "id": uuid.uuid4().hex}])


class ScriptedModel(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self.next_step(messages))])

    def next_step(self, messages) -> AIMessage:
        last = messages[-1]
        if isinstance(last, HumanMessage) or "offer new choices" in str(last.content):
            return ask("my_bookings")
        if not isinstance(last, ToolMessage) or last.name == "offer_choices":
            return AIMessage(f"Here is where things stand: {last.content}")

        blocks = last.content if isinstance(last.content, list) else []
        rows = [json.loads(block["text"]) for block in blocks]
        if last.name == "my_bookings":
            return ask("search_flights", origin=rows[0]["origin"],
                       destination=rows[0]["destination"])
        booking = next(m for m in reversed(messages) if getattr(m, "name", "") == "my_bookings")
        pnr = json.loads(booking.content[0]["text"])["pnr"]
        return ask("offer_choices", pnr=pnr, flight_ids=[row["flight_id"] for row in rows[:3]])
