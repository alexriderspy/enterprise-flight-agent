"""The agent: look things up, offer choices, wait for people, then act."""
import os
from dataclasses import dataclass
from datetime import datetime

import httpx
from langchain.chat_models import init_chat_model
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.runtime import Runtime
from langgraph.types import RetryPolicy, interrupt

from flight_agent.scripted import ScriptedModel
from flight_agent.settings import settings
from flight_agent.tools import do_action, offer_choices, read_json, read_tools

PROMPT = """You help airline passengers whose flight was cancelled. It is now {now}.

This passenger's bookings: {bookings}

If their flight is cancelled and they need help with it, first call search_flights for the same
route, then call offer_choices with up to three flight_ids that suit what they need.
The app shows those flights as cards and always adds a full refund. So do the same when they
want their money back, and send an empty list when no flights are left.
If their booking is not cancelled, say so. You can't change or refund it.

Before you say anything about rules or compensation, call search_rules.
Only state what a tool or the bookings above told you. If the rules don't cover it, say you
don't know. Never say something is booked or paid unless a tool result says so.
Don't announce what you are about to do. Call the tool.
Reply in two or three short, kind sentences."""


@dataclass
class Context:
    passenger: str


class State(MessagesState):
    offer: dict | None
    action: dict | None
    approved_by: str | None


def make_model():
    if settings.model == "scripted":
        return ScriptedModel()
    extra = {"base_url": settings.ollama_url} if settings.model.startswith("ollama") else {}
    return init_chat_model(settings.model, temperature=0, **extra)


async def agent(state: State, runtime: Runtime[Context]) -> dict:
    tools = {t.name: t for t in await read_tools(runtime.context.passenger)}
    bookings = read_json(await tools.pop("my_bookings").ainvoke({}))
    prompt = PROMPT.format(now=datetime.now().strftime("%a %d %b %H:%M"), bookings=bookings)
    messages = [SystemMessage(prompt), *state["messages"]]

    model = make_model().bind_tools([*tools.values(), offer_choices])
    reply = await model.ainvoke(messages)
    if reminder := unfinished(state["messages"], reply):
        reply = await model.ainvoke([*messages, reply, HumanMessage(reminder)])
    reply.tool_calls = reply.tool_calls[:1]
    return {"messages": [reply], "offer": None, "action": None, "approved_by": None}


def unfinished(messages: list, reply: AIMessage) -> str | None:
    """Small models often say what they'll do and then stop. Catch that and ask once more."""
    if reply.tool_calls:
        return None
    used = set()
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        used.add(message.name)
    if "offer_choices" in used:
        return None
    if "search_flights" in used:
        return "Now call offer_choices with those flights, so the passenger can pick."
    if not used or not reply.text:
        return "If this needs a tool, call it now. If it doesn't, give your full answer."
    return None


def after_agent(state: State) -> str:
    calls = state["messages"][-1].tool_calls
    if not calls:
        return END
    return "offer" if calls[0]["name"] == "offer_choices" else "look_up"


async def look_up(state: State, runtime: Runtime[Context]) -> dict:
    tools = await read_tools(runtime.context.passenger)
    found = await ToolNode(tools, handle_tool_errors=True).ainvoke(state)
    for message in found["messages"]:
        message.content = message.content or "Nothing found."
    return found


async def offer(state: State, runtime: Runtime[Context]) -> dict:
    """The model suggested flights. Plain Python checks every one of them."""
    args = state["messages"][-1].tool_calls[0]["args"]
    tools = {t.name: t for t in await read_tools(runtime.context.passenger)}

    mine = read_json(await tools["my_bookings"].ainvoke({}))
    booking = next((b for b in mine if b["pnr"] == args.get("pnr")), None)
    if booking is None:
        return answer(state, "Refused: this passenger has no booking with that PNR")
    if booking["status"] != "cancelled":
        return answer(state, f"Refused: this booking is {booking['status']}, not cancelled")

    route = {"origin": booking["origin"], "destination": booking["destination"]}
    real = read_json(await tools["search_flights"].ainvoke(route))
    wanted = [f for f in real if f["flight_id"] in args.get("flight_ids", [])]
    return {"offer": {"pnr": booking["pnr"], "refund": booking["paid"], "flights": wanted[:3]}}


def after_offer(state: State) -> str:
    return "choose" if state["offer"] else "agent"


def choose(state: State, config) -> dict:
    """Stop here until the passenger picks a flight, a refund, or neither."""
    offer = state["offer"]
    pick = interrupt({"kind": "choice", **offer})["pick"]
    if pick == "none":
        return answer(state, "The passenger wants none of these. Ask what would suit them.")

    if pick == "refund":
        action = {"type": "refund", "pnr": offer["pnr"]}
        cost, limit = offer["refund"], settings.refund_limit
    else:
        flight = next(f for f in offer["flights"] if f["flight_id"] == pick)
        action = {"type": "rebook", "pnr": offer["pnr"], "flight_id": pick}
        cost, limit = flight["fare"] - offer["refund"], settings.extra_fare_limit
    return {"action": action, "approved_by": "rules" if cost <= limit else None}


def after_choose(state: State) -> str:
    if state["action"] is None:
        return "agent"
    return "act" if state["approved_by"] else "approval"


def approval(state: State) -> dict:
    """Stop again, for minutes or for days, until a manager answers."""
    reply = interrupt({"kind": "approval", "action": state["action"], "offer": state["offer"]})
    if not reply["approved"]:
        return answer(state, "A manager said no to this. Nothing was changed.")
    return {"approved_by": reply["by"]}


def after_approval(state: State) -> str:
    return "act" if state["approved_by"] else "agent"


async def act(state: State, runtime: Runtime[Context], config) -> dict:
    """The only node that changes anything. Running it twice does the work once."""
    call = last_call(state)
    key = f"{config['configurable']['thread_id']}:{call['id']}"
    action = state["action"]
    result = await do_action(runtime.context.passenger, state["approved_by"], action, key)

    if settings.crash_after_payment and result["ok"] and not result["repeated"]:
        os._exit(1)

    if not result["ok"]:
        return answer(state, f"Not done: {result['problem']}. Search again and offer new choices.")
    if action["type"] == "refund":
        return answer(state, f"Refunded {result['amount']} rupees, number {result['number']}.")
    flight = next(f for f in state["offer"]["flights"] if f["flight_id"] == action["flight_id"])
    return answer(state, f"Booked on {flight['number']}, leaving {flight['departs']}.")


def last_call(state: State) -> dict:
    return next(m for m in reversed(state["messages"]) if isinstance(m, AIMessage)).tool_calls[0]


def answer(state: State, text: str) -> dict:
    """Close the model's offer_choices call with a result it can read."""
    message = ToolMessage(text, tool_call_id=last_call(state)["id"], name="offer_choices")
    return {"messages": [message], "offer": None, "action": None, "approved_by": None}


def build_graph(checkpointer=None):
    retry = RetryPolicy(max_attempts=3, retry_on=(httpx.TransportError, ExceptionGroup))
    graph = StateGraph(State, context_schema=Context)
    graph.add_node("agent", agent, retry_policy=retry)
    graph.add_node("look_up", look_up, retry_policy=retry)
    graph.add_node("offer", offer, retry_policy=retry)
    graph.add_node("choose", choose)
    graph.add_node("approval", approval)
    graph.add_node("act", act, retry_policy=retry)

    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", after_agent, ["look_up", "offer", END])
    graph.add_edge("look_up", "agent")
    graph.add_conditional_edges("offer", after_offer, ["choose", "agent"])
    graph.add_conditional_edges("choose", after_choose, ["act", "approval", "agent"])
    graph.add_conditional_edges("approval", after_approval, ["act", "agent"])
    graph.add_edge("act", "agent")
    return graph.compile(checkpointer=checkpointer)
