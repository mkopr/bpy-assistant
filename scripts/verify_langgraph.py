from __future__ import annotations

from typing import TypedDict

import langchain_mcp_adapters  # noqa: F401
import langchain_ollama  # noqa: F401
from langgraph.graph import END, START, StateGraph


class State(TypedDict):
    input: str
    output: str


def echo_node(state: State) -> dict[str, str]:
    return {"output": state["input"]}


def main() -> None:
    builder: StateGraph = StateGraph(State)
    builder.add_node("echo", echo_node)
    builder.add_edge(START, "echo")
    builder.add_edge("echo", END)
    graph = builder.compile()

    result = graph.invoke({"input": "hello from US-37"})
    assert result["output"] == "hello from US-37", (
        f"unexpected output: {result['output']}"
    )
    print(f"LangGraph environment verified. Echo graph output: {result['output']}")


if __name__ == "__main__":
    main()
