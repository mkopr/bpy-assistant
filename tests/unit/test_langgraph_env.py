"""Unit tests verifying that Phase 4 LangGraph dependencies are installed correctly."""

from __future__ import annotations

from typing import TypedDict


def test_langgraph_imports() -> None:
    from langgraph.graph import END, START, StateGraph

    assert StateGraph is not None
    assert START is not None
    assert END is not None


def test_langchain_mcp_adapters_imports() -> None:
    import langchain_mcp_adapters

    assert langchain_mcp_adapters is not None


def test_langchain_ollama_imports() -> None:
    from langchain_ollama import ChatOllama

    assert ChatOllama is not None


def test_minimal_graph_compiles() -> None:
    from langgraph.graph import END, START, StateGraph

    class State(TypedDict):
        input: str
        output: str

    def echo_node(state: State) -> dict[str, str]:
        return {"output": state["input"]}

    builder: StateGraph = StateGraph(State)
    builder.add_node("echo", echo_node)
    builder.add_edge(START, "echo")
    builder.add_edge("echo", END)
    graph = builder.compile()

    assert graph is not None


def test_minimal_graph_echoes_input() -> None:
    from langgraph.graph import END, START, StateGraph

    class State(TypedDict):
        input: str
        output: str

    def echo_node(state: State) -> dict[str, str]:
        return {"output": state["input"]}

    builder: StateGraph = StateGraph(State)
    builder.add_node("echo", echo_node)
    builder.add_edge(START, "echo")
    builder.add_edge("echo", END)
    graph = builder.compile()

    result = graph.invoke({"input": "hello"})
    assert result["output"] == "hello"


def test_minimal_graph_echoes_empty_string() -> None:
    from langgraph.graph import END, START, StateGraph

    class State(TypedDict):
        input: str
        output: str

    def echo_node(state: State) -> dict[str, str]:
        return {"output": state["input"]}

    builder: StateGraph = StateGraph(State)
    builder.add_node("echo", echo_node)
    builder.add_edge(START, "echo")
    builder.add_edge("echo", END)
    graph = builder.compile()

    result = graph.invoke({"input": ""})
    assert result["output"] == ""
